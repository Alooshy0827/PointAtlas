"""CPU 语音识别：sherpa-onnx SenseVoice（ONNX int8）。

为什么要有它：FunASR 走 torch + CUDA，平时占 1.5 GB 显存，视频生成期间还会
被资源租约挡住（问答只能回"稍等一下"）。换成 ONNX CPU 推理后：
  - 不占显存，视频渲染时也能听清孩子在问什么；
  - 模型与 FunASR 用的是同一个 SenseVoiceSmall，识别质量不变；
  - 冷启动只加载 240 MB，实测 1 s 内进内存。

环境变量：
    ASR_CPU_MODEL_DIR  默认 models/asr/sense-voice-onnx
    ASR_CPU_THREADS    onnxruntime 线程数，默认 4
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from backend.config import MODELS_DIR

ROOT = MODELS_DIR.parent
DEFAULT_DIR = MODELS_DIR / "asr" / "sense-voice-onnx"
THREADS = int(os.getenv("ASR_CPU_THREADS", "4"))
TAG_RE = re.compile(r"<\|[^|]*\|>")

_model = None
_lang_loaded: str | None = None
_lock = threading.Lock()
_SUPPORTED = ("auto", "zh", "en", "ja", "ko", "yue")


def _language(want: str | None = None) -> str:
    """C07：SenseVoice 支持 auto/zh/en/ja/ko/yue；非法值回 auto。"""
    lang = (want or os.getenv("ASR_LANGUAGE", "auto")).strip().lower()
    return lang if lang in _SUPPORTED else "auto"


def model_dir() -> Path:
    p = Path(os.getenv("ASR_CPU_MODEL_DIR", str(DEFAULT_DIR)))
    return p if p.is_absolute() else ROOT / p


def _find_onnx(d: Path) -> Path | None:
    if not d.is_dir():
        return None
    cands = sorted(d.glob("*.onnx"), key=lambda p: ("int8" not in p.name, p.name))
    return cands[0] if cands else None


def available() -> bool:
    d = model_dir()
    return bool(_find_onnx(d) and (d / "tokens.txt").exists())


def loaded() -> bool:
    return _model is not None


def _build(language: str = "auto"):
    import sherpa_onnx
    d = model_dir()
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(_find_onnx(d)),
        tokens=str(d / "tokens.txt"),
        num_threads=THREADS,
        use_itn=True,
        language=language,
        debug=False,
    )


def load(language: str | None = None):
    """加载识别器（约 1 s）。语言变化时重建；线程安全。"""
    global _model, _lang_loaded
    lang = _language(language)
    if _model is not None and _lang_loaded == lang:
        return _model
    if not available():
        raise RuntimeError(f"CPU ASR 权重缺失：{model_dir()}")
    with _lock:
        if _model is None or _lang_loaded != lang:
            print(f"[ASR-CPU] 加载 {model_dir().name}（language={lang}）...")
            _model = _build(lang)
            _lang_loaded = lang
    return _model


def unload() -> bool:
    global _model
    if _model is None:
        return False
    with _lock:
        _model = None
    import gc
    gc.collect()
    return True


def _ffmpeg_read_16k(path):
    """libsndfile 读不了的容器（浏览器 MediaRecorder 的 webm/opus、mp3、m4a）
    先用 ffmpeg 转 16k 单声道 wav 再读。否则 CPU ASR 一遇到 webm 就抛错，
    被迫回退 GPU FunASR——视频渲染期间抢显存，正是 CPU ASR 要避免的事。
    """
    import subprocess
    import tempfile

    import imageio_ffmpeg
    import soundfile as sf

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory(prefix="asr_") as td:
        wav = Path(td) / "asr.wav"
        subprocess.run(
            [ffmpeg, "-y", "-i", str(path), "-ac", "1", "-ar", "16000",
             "-f", "wav", str(wav)],
            check=True, capture_output=True, timeout=60)
        return sf.read(str(wav), dtype="float32")


def _read_16k(path) -> "object":
    import numpy as np
    import soundfile as sf
    try:
        audio, sr = sf.read(str(path), dtype="float32")
    except Exception:
        audio, sr = _ffmpeg_read_16k(path)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if audio.size == 0:
        # 空录音（按住说话但没出声 / 空 wav）：没有采样点可重采样，
        # 交给上层按“没听清”处理，别在 np.interp 里抛 ValueError。
        return np.ascontiguousarray(audio, dtype=np.float32)
    if sr != 16000:                     # 线性重采样足够应付 16k/22k/44.1k 输入
        n = int(round(len(audio) * 16000 / sr))
        audio = np.interp(
            np.linspace(0, len(audio) - 1, n, dtype=np.float64),
            np.arange(len(audio)), audio).astype(np.float32)
    return np.ascontiguousarray(audio, dtype=np.float32)


def transcribe(audio_path, language: str | None = None) -> list[dict]:
    """识别音频，返回 [{"text","start","end"}]（SenseVoice ONNX 不给时间戳）。"""
    import numpy as np
    model = load(language)
    samples = _read_16k(audio_path)
    if samples.size == 0:
        return []
    stream = model.create_stream()
    stream.accept_waveform(16000, samples)
    model.decode_stream(stream)
    text = TAG_RE.sub("", stream.result.text).strip()
    if not text:
        return []
    return [{"text": text, "start": 0.0,
             "end": float(len(samples) / 16000.0)}]


def transcribe_text(audio_path, language: str | None = None) -> str:
    return "".join(s["text"] for s in transcribe(audio_path, language))


def info() -> dict:
    d = model_dir()
    onnx = _find_onnx(d)
    return {
        "available": available(),
        "loaded": loaded(),
        "dir": str(d),
        "model": onnx.name if onnx else None,
        "size_mb": round(onnx.stat().st_size / 1024 / 1024, 1) if onnx else 0,
        "threads": THREADS,
        "language": _language(),
    }
