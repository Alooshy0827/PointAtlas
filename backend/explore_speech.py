"""Custom speech providers for the standalone exploration web app."""
from array import array
from io import BytesIO
import json
import os
import re
import sys
from urllib.parse import urlsplit
import wave

from anyio import fail_after
import httpx

BAILIAN_MODEL = "qwen-audio-3.1-tts-flash"
SAMPLE_RATE = 24000
MAX_SYNTHESIS_JSON = 64 * 1024
WAV_HEADER_BYTES = 44
SPEECH_SEGMENT_THRESHOLD = 72
OSS_HOST = re.compile(r"[a-z0-9-]+\.oss-[a-z0-9-]+\.aliyuncs\.com")
_SENTENCE_END = re.compile(r"""[。！？!?]+[”’」』）》】"']*|[\r\n]+""")


def _sentences(text):
    start = 0
    for end in _SENTENCE_END.finditer(text):
        if text[start:end.end()].strip():
            yield text[start:end.end()]
            start = end.end()
    if start < len(text):
        yield text[start:]


def split_speech_segments(text: str, guide: str = "", *, threshold: int = SPEECH_SEGMENT_THRESHOLD) -> list[str]:
    """Split long speech scripts ONLY at complete sentence boundaries to cut TTFA while preserving prosody."""
    body = (text or "").strip()
    nudge = (guide or "").strip()
    combined = f"{body} {nudge}".strip() if (body and nudge) else (body or nudge)
    if not combined:
        return []
    if len(combined) <= threshold:
        return [combined]

    body_sents = list(_sentences(body))
    if not body_sents:
        return [combined]

    # Segment 0: first 1-2 complete sentences (~28-68 chars) for rapid time-to-first-audio.
    first_parts: list[str] = []
    first_len = 0
    idx = 0
    while idx < len(body_sents):
        sent = body_sents[idx]
        if first_parts and first_len >= 28 and first_len + len(sent) > 68:
            break
        first_parts.append(sent)
        first_len += len(sent)
        idx += 1
        if first_len >= 32:
            break
    seg0 = "".join(first_parts).strip()
    rest_sents = body_sents[idx:]
    rest_body = "".join(rest_sents).strip()

    if not rest_body and not nudge:
        return [seg0]

    # Keep total segments compact (2-3) to preserve smooth continuous intonation.
    if rest_body and nudge:
        if len(rest_body) + len(nudge) + 1 <= 125:
            return [seg0, f"{rest_body} {nudge}"]
        return [seg0, rest_body, nudge]
    if rest_body:
        if len(rest_body) <= 130 or len(rest_sents) < 2:
            return [seg0, rest_body]
        half = len(rest_body) // 2
        mid_parts: list[str] = []
        mid_len = 0
        split_at = 0
        for i, sent in enumerate(rest_sents):
            mid_parts.append(sent)
            mid_len += len(sent)
            split_at = i + 1
            if mid_len >= half and split_at < len(rest_sents):
                break
        tail = "".join(rest_sents[split_at:]).strip()
        return [seg0, "".join(mid_parts).strip(), tail] if tail else [seg0, rest_body]
    return [seg0, nudge]


def _trim_pcm_silence(pcm: bytes, *, trim_leading: bool = False, trim_trailing: bool = False) -> bytes:
    """Normalize TTS head/tail silence on segment joints to a natural Mandarin sentence pause (~300ms)."""
    if not (trim_leading or trim_trailing) or not pcm or len(pcm) % 2:
        return pcm
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    n = len(samples)
    amp_threshold = 220
    start = 0
    end = n
    head_padding = tail_padding = 0
    if trim_leading:
        first_voice = next((i for i, sample in enumerate(samples) if abs(sample) >= amp_threshold), None)
        if first_voice is None:
            return pcm
        head = int(SAMPLE_RATE * 0.080)
        start, head_padding = max(0, first_voice - head), max(0, head - first_voice)
    if trim_trailing:
        last_voice = next((i for i in range(n - 1, start - 1, -1) if abs(samples[i]) >= amp_threshold), None)
        if last_voice is None:
            return pcm
        tail = int(SAMPLE_RATE * 0.220)
        end, tail_padding = min(n, last_voice + 1 + tail), max(0, last_voice + 1 + tail - n)
    trimmed = samples[start:end]
    fade = min(int(SAMPLE_RATE * 0.006), len(trimmed) // 4)
    if fade > 1:
        if trim_leading and start > 0:
            for i in range(fade):
                trimmed[i] = int(trimmed[i] * i / fade)
        if trim_trailing and end < n:
            for i in range(fade):
                pos = len(trimmed) - 1 - i
                trimmed[pos] = int(trimmed[pos] * i / fade)
    if head_padding:
        trimmed = array("h", [0]) * head_padding + trimmed
    if tail_padding:
        trimmed.extend(array("h", [0]) * tail_padding)
    if sys.byteorder != "little":
        trimmed.byteswap()
    return trimmed.tobytes()


def speech_provider():
    return os.getenv("POINTATLAS_TTS_PROVIDER", "").strip().lower() or "loopback"


async def read_limited(response, byte_limit):
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > byte_limit:
            raise ValueError("speech response exceeds its size limit")
        data.extend(chunk)
    return bytes(data)


def bailian_download_url(url):
    if not isinstance(url, str):
        raise ValueError("missing Bailian audio URL")
    address = urlsplit(url)
    if (address.scheme not in {"http", "https"} or address.username is not None
            or address.port not in {None, 443} or not OSS_HOST.fullmatch(address.hostname or "")):
        raise ValueError("invalid Bailian audio URL")
    # Bailian may return an HTTP OSS URL. Its host and signed query hold for HTTPS.
    return address._replace(scheme="https").geturl()


async def fetch_bailian_speech(text, max_wav_bytes, *, trim_leading: bool = False, trim_trailing: bool = False):
    key = os.getenv("POINTATLAS_BAILIAN_TTS_API_KEY", "").strip()
    voice = os.getenv("POINTATLAS_BAILIAN_TTS_VOICE", "").strip()
    workspace = os.getenv("POINTATLAS_BAILIAN_TTS_WORKSPACE", "").strip()
    if not key or not voice or not key.isascii() or any(char.isspace() for char in key):
        raise ValueError("Bailian TTS key and voice are required")
    host = "dashscope.aliyuncs.com"
    if workspace:
        if not re.fullmatch(r"[a-z0-9-]{1,63}", workspace):
            raise ValueError("invalid Bailian workspace")
        host = f"{workspace}.cn-beijing.maas.aliyuncs.com"

    request = {"model": BAILIAN_MODEL, "input": {
        "text": text, "voice": voice, "format": "pcm", "sample_rate": SAMPLE_RATE,
        "language_hints": ["zh"],
    }}
    endpoint = f"https://{host}/api/v1/services/audio/tts/SpeechSynthesizer"
    with fail_after(25):
        async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=3), trust_env=False) as client:
            async with client.stream("POST", endpoint, json=request,
                                     headers={"Authorization": f"Bearer {key}"}) as response:
                response.raise_for_status()
                result = json.loads(await read_limited(response, MAX_SYNTHESIS_JSON))
            output = result.get("output") if isinstance(result, dict) else None
            if not isinstance(output, dict) or result.get("code") or output.get("finish_reason") != "stop":
                raise ValueError("Bailian synthesis incomplete")
            audio = output.get("audio")
            download_url = bailian_download_url(audio.get("url") if isinstance(audio, dict) else None)
            async with client.stream("GET", download_url) as response:
                response.raise_for_status()
                pcm = await read_limited(response, max_wav_bytes - WAV_HEADER_BYTES)

    if not pcm or len(pcm) % 2 or pcm.startswith(b"RIFF"):
        raise ValueError("invalid Bailian PCM")
    if trim_leading or trim_trailing:
        pcm = _trim_pcm_silence(pcm, trim_leading=trim_leading, trim_trailing=trim_trailing)
    if len(pcm) + WAV_HEADER_BYTES > max_wav_bytes:
        raise ValueError("Bailian WAV exceeds its size limit")
    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(pcm)
    return output.getvalue()
