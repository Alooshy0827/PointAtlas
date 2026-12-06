"""Bailian Qwen ASR (qwen3-asr-flash) client for children's voice questions."""
from __future__ import annotations

import base64
import json
import os
import re

from anyio import fail_after
import httpx

from backend.explore_speech import read_limited

BAILIAN_ASR_MODEL = "qwen3-asr-flash"
MAX_ASR_BYTES = 1_536_000  # 1.5 MB (~45s of 16kHz mono 16-bit WAV)
MAX_ASR_RESPONSE_JSON = 64 * 1024
MAX_TRANSCRIPT_CHARS = 200


class AsrUnavailable(RuntimeError):
    """The ASR provider could not return a complete transcription."""


def _bailian_api_key() -> str:
    return (
        os.getenv("POINTATLAS_BAILIAN_ASR_API_KEY", "").strip()
        or os.getenv("POINTATLAS_BAILIAN_TTS_API_KEY", "").strip()
    )


def _bailian_workspace() -> str:
    return (
        os.getenv("POINTATLAS_BAILIAN_ASR_WORKSPACE", "").strip()
        or os.getenv("POINTATLAS_BAILIAN_TTS_WORKSPACE", "").strip()
    )


def remote_asr_enabled() -> bool:
    flag = os.getenv("POINTATLAS_REMOTE_ASR", "").strip().lower()
    if flag in {"0", "false", "off", "no"}:
        return False
    return bool(_bailian_api_key())


def _validate_wave(data: bytes) -> None:
    end = int.from_bytes(data[4:8], "little") + 8
    pos = 12
    has_format = has_audio = False
    while pos + 8 <= end <= len(data):
        chunk = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        pos += 8 + size
        if pos > end:
            raise ValueError("truncated WAV chunk")
        if chunk == b"fmt " and size >= 16:
            has_format = True
        elif chunk == b"data" and size and has_format:
            has_audio = True
        if pos < end:
            pos += size % 2
    if not (has_audio and pos == end):
        raise ValueError("truncated or empty WAV")


def detect_audio_mime(data: bytes, declared: str = "") -> str:
    """Validate audio header magic bytes and return a safe MIME type."""
    if not data or len(data) < 12 or len(data) > MAX_ASR_BYTES:
        raise ValueError("audio size out of bounds")
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        _validate_wave(data)
        return "audio/wav"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"fLaC":
        return "audio/flac"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    if data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    raise ValueError("unsupported audio format")


def _extract_transcript(payload: dict) -> dict:
    output = payload.get("output") if isinstance(payload, dict) else None
    choices = output.get("choices") if isinstance(output, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ValueError("Bailian ASR returned no choices")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise ValueError("invalid Bailian ASR choice")
    if choice.get("finish_reason", "stop") != "stop":
        raise ValueError("incomplete ASR response")
    message = choice.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), (str, list)):
        raise ValueError("invalid Bailian ASR message")
    content = message.get("content")
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
    text = re.sub(r"[\r\n\t]+", " ", "".join(parts)).strip()[:MAX_TRANSCRIPT_CHARS]
    emotion = ""
    language = "zh"
    annotations = message.get("annotations")
    if isinstance(annotations, list):
        for note in annotations:
            if isinstance(note, dict) and note.get("type") == "audio_info":
                if isinstance(note.get("emotion"), str):
                    emotion = note["emotion"].strip().lower()[:32]
                if isinstance(note.get("language"), str):
                    language = note["language"].strip().lower()[:32] or "zh"
                break
    return {"text": text, "emotion": emotion, "language": language}


async def transcribe_bailian_asr(audio_bytes: bytes, declared_mime: str = "") -> dict:
    """Transcribe child speech via Alibaba Cloud Bailian qwen3-asr-flash."""
    key = _bailian_api_key()
    workspace = _bailian_workspace()
    model = os.getenv("POINTATLAS_BAILIAN_ASR_MODEL", "").strip() or BAILIAN_ASR_MODEL
    if not key or not key.isascii() or any(char.isspace() for char in key):
        raise AsrUnavailable("invalid ASR configuration")
    mime = detect_audio_mime(audio_bytes, declared_mime)
    host = "dashscope.aliyuncs.com"
    if workspace:
        if not re.fullmatch(r"[a-z0-9-]{1,63}", workspace):
            raise AsrUnavailable("invalid ASR configuration")
        host = f"{workspace}.cn-beijing.maas.aliyuncs.com"

    encoded = base64.b64encode(audio_bytes).decode("ascii")
    data_uri = f"data:{mime};base64,{encoded}"
    body = {
        "model": model,
        "input": {"messages": [{"role": "user", "content": [{"audio": data_uri}]}]},
        "parameters": {"asr_options": {"language": "zh", "enable_itn": True}},
    }
    endpoint = f"https://{host}/api/v1/services/aigc/multimodal-generation/generation"
    with fail_after(20):
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=3), trust_env=False) as client:
            async with client.stream(
                "POST", endpoint, json=body, headers={"Authorization": f"Bearer {key}"}
            ) as response:
                response.raise_for_status()
                try:
                    result = json.loads(await read_limited(response, MAX_ASR_RESPONSE_JSON))
                    if isinstance(result, dict) and result.get("code"):
                        raise ValueError("ASR provider returned an error")
                    return _extract_transcript(result)
                except ValueError:
                    raise AsrUnavailable("invalid ASR response") from None
