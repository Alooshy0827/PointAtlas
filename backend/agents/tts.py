"""TTS 语音合成 - CosyVoice 2 (0.5B)
零样本声音克隆，中文效果顶级，Apache 2.0。
"""
import os
import re
import sys
import threading
from pathlib import Path

_THIRD_PARTY = Path(__file__).resolve().parent.parent.parent / "third_party" / "CosyVoice"
if str(_THIRD_PARTY) not in sys.path:
    sys.path.insert(0, str(_THIRD_PARTY))

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from backend.config import MODELS_DIR

# Patch torchaudio.load 用 soundfile 实现（torchcodec DLL 缺失）
import torchaudio
import soundfile as _sf
import torch as _torch


def _patched_load(path, **kwargs):
    if isinstance(path, _torch.Tensor):
        return path, kwargs.get("sample_rate", 24000)
    audio, sr = _sf.read(str(path), dtype="float32")
    if audio.ndim == 1:
        audio = audio[None, :]
    return _torch.from_numpy(audio), sr


torchaudio.load = _patched_load

MODEL_DIR = str(MODELS_DIR / "CosyVoice2-0.5B")
REF_WAV = str(MODELS_DIR / "CosyVoice2-0.5B" / "asset" / "ref.wav")
VOICE_DIR = Path(MODEL_DIR) / "asset" / "voices"
# 参考音频的逐字文稿——必须与 ref.wav 真实内容一致，否则 zero-shot 的
# prompt 文本 token 和 prompt 语音 token 对不上，合成会变成乱吼乱叫。
# 优先读同目录的 ref.txt（换参考音频时一起换），没有就用下面这句。
REF_TXT = str(MODELS_DIR / "CosyVoice2-0.5B" / "asset" / "ref.txt")
PROMPT_TEXT = "你好，小朋友，我是你的绘本朗读伙伴。今天我们一起来读一本有趣的故事书好吗？"
SAMPLE_RATE = 24000


def prompt_text() -> str:
    p = Path(REF_TXT)
    if p.exists():
        text = p.read_text(encoding="utf-8").strip()
        if text:
            return text
    return PROMPT_TEXT


def voice_profile(voice: str = "default") -> tuple[Path, str]:
    """按音色名取参考音频与逐字文稿；未知音色回退默认 ref。

    音色库在 models/CosyVoice2-0.5B/asset/voices/：
      <id>.wav（4–10 s 干净人声）+ <id>.txt（与音频逐字一致）
      voices.json 记录显示名、语言、性别、来源与许可。
    """
    vid = re.sub(r"[^0-9A-Za-z_\-]", "", str(voice or "")).strip()
    if vid and vid != "default":
        wav = VOICE_DIR / f"{vid}.wav"
        txt = VOICE_DIR / f"{vid}.txt"
        if wav.is_file() and txt.is_file():
            return wav, txt.read_text(encoding="utf-8").strip()
    return Path(REF_WAV), prompt_text()

_model = None


def _lazy_load():
    global _model
    if _model is not None:
        return _model
    from cosyvoice.cli.cosyvoice import CosyVoice2
    print(f"[TTS] 加载 CosyVoice 2 ({MODEL_DIR}) ...")
    _model = CosyVoice2(MODEL_DIR)
    return _model


def unload() -> bool:
    """卸载模型，把 4.5 GB 显存/内存让给 ComfyUI（backend/resource.py 调用）。"""
    global _model
    if _model is None:
        return False
    _model = None
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    return True


def synthesize(text: str, voice: str = "default") -> tuple:
    """合成语音，返回 (audio_array, sample_rate)。
    使用 zero-shot 模式，参考音频为 asset/ref.wav。
    """
    import numpy as np
    import soundfile as sf
    import torch
    model = _lazy_load()
    ref_wav, prompt_text_ = voice_profile(voice)
    audio_np, sr = sf.read(str(ref_wav), dtype="float32")
    prompt_wav = torch.from_numpy(audio_np).unsqueeze(0)
    audio_chunks = []
    for chunk in model.inference_zero_shot(text, prompt_text_, prompt_wav):
        audio_chunks.append(chunk["tts_speech"].cpu().numpy())
    audio = np.concatenate(audio_chunks, axis=1).squeeze()
    return audio, SAMPLE_RATE


def synthesize_to_file(text: str, output_path, voice: str = "default") -> str:
    import soundfile as sf
    audio, sr = synthesize(text, voice)
    # 与 CPU 引擎同因：取消不掉的旧合成线程可能还在写同一路径，
    # 写独立 tmp 再原子替换，避免两条流交叉写坏 wav。
    out = Path(output_path)
    tmp = out.with_name(f".{out.name}.{threading.get_ident()}.tmp.wav")
    try:
        sf.write(str(tmp), audio, sr)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return str(output_path)
