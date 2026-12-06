"""Custom speech providers for the standalone exploration web app."""
from io import BytesIO
import json
import os
import re
from urllib.parse import urlsplit
import wave

from anyio import fail_after
import httpx

BAILIAN_MODEL = "qwen-audio-3.1-tts-flash"
SAMPLE_RATE = 24000
MAX_SYNTHESIS_JSON = 64 * 1024
WAV_HEADER_BYTES = 44
OSS_HOST = re.compile(r"[a-z0-9-]+\.oss-[a-z0-9-]+\.aliyuncs\.com")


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


async def fetch_bailian_speech(text, max_wav_bytes):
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
    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(pcm)
    return output.getvalue()
