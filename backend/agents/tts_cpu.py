"""CPU 语音合成：sherpa-onnx VITS（piper int8），不占显存。

为什么要有它：CosyVoice2 要 4.5 GB 显存，和 ComfyUI 抢同一张卡；而短句
（过渡语、触摸描述、QA 回答）根本不需要那么重的模型。换到 CPU 后：
  - 合成期间完全不碰显存，视频在生成时也能同时配音；
  - 音频延迟低一个数量级（见下），不用排队等 GPU 租约。

实测（Ryzen 7950X / 32 GB RAM，int8，22050 Hz，`tools/bench_latency.py`）：
    模型加载 1.38 s，常驻内存约 120 MB
    6 字 0.38 s / 22 字 1.08 s / 44 字 2.00 s，RTF ≈ 0.21
    （同机 CosyVoice2：4.75 s / 12.88 s / 30.25 s，慢 10~15 倍）

环境变量：
    TTS_CPU_MODEL_DIR  指定模型目录（默认 models/tts/vits-piper-zh_CN-xiao_ya-medium-int8）
    TTS_CPU_THREADS    onnxruntime 线程数，默认 4（再多无收益）
    TTS_CPU_SPEED      语速，默认 1.0
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from backend.config import MODELS_DIR

ROOT = MODELS_DIR.parent
DEFAULT_DIR = MODELS_DIR / "tts" / "vits-piper-zh_CN-xiao_ya-medium-int8"
# C07：英文旁白优先本机 Piper English（约 56 ms/两句），MeloTTS 作兜底。
EN_DIR = MODELS_DIR / "tts" / "vits-melo-tts-zh_en"
EN_PIPER_DIR = MODELS_DIR / "tts" / "vits-piper-en_US-lessac-medium"
THREADS = int(os.getenv("TTS_CPU_THREADS", "4"))
SPEED = float(os.getenv("TTS_CPU_SPEED", "1.0"))

# 分角色配音：每个音色 = 一个独立的 piper 模型目录。sherpa-onnx 的 VITS
# 是按目录加载权重的，`sid` 只在单模型多说话人时才有效——本项目的 piper
# 模型都是单说话人，所以"换音色"必须换模型实例，不能只改 sid。
# 两个模型各约 120 MB 内存、0 显存；按需加载，首次用某个音色才付 1.2 s。
VOICE_MODELS = {
    "xiao_ya": "vits-piper-zh_CN-xiao_ya-medium-int8",
    "chaowen": "vits-piper-zh_CN-chaowen-medium-int8",
}
DEFAULT_VOICE = "xiao_ya"
# 允许运维覆盖某个音色的目录（换更高音质的权重不用改代码）：
#   TTS_CPU_VOICE_DIRS="chaowen=D:/tts/chaowen,foo=models/tts/foo"
VOICE_DIRS_ENV = "TTS_CPU_VOICE_DIRS"

# ------------------------------------------------------------------ Kokoro
# 音质升级路径（2026-11-17）：piper 的中文只有单人单模型、社区口碑一般；
# Kokoro（82M 参数，中英双语）自然度显著更高，且 **一个模型自带多个说话人**
# （voices.bin，换音色=换 sid），与 piper 的"每音色一个模型实例"完全不同。
#
# 启用条件（两者都要满足，缺一自动回落 vits，绝不因为升级把声音搞没）：
#   1. `TTS_CPU_ENGINE=kokoro`
#   2. 权重齐全：TTS_CPU_KOKORO_DIR（默认 models/tts/kokoro-multi-lang-v1_1）
#      下有 model.int8.onnx + voices.bin + tokens.txt
#
# 音色映射沿用 xiao_ya / chaowen 两个 id（调用方无感知）：
#   TTS_CPU_KOKORO_SPEAKERS="xiao_ya=zf_225,chaowen=zm_039"  # sid 按下载的
#   voices 文档校准；不配就用内置默认。
KOKORO_DIR_ENV = "TTS_CPU_KOKORO_DIR"
# fp32 完整权重（310 MB，音质好；int8 量化有可闻电流音，2026-11-17 用户实测反馈）
# 目录名沿用 sherpa 发布名；下载缺失时回落 int8 小包。
KOKORO_DIR = MODELS_DIR / "tts" / "kokoro-multi-lang-v1_1"
KOKORO_INT8_DIR = MODELS_DIR / "tts" / "kokoro-int8-multi-lang-v1_1"
KOKORO_ENGINE_ENV = "TTS_CPU_ENGINE"
KOKORO_SPEAKERS_ENV = "TTS_CPU_KOKORO_SPEAKERS"
# sid 内置默认：2026-11-17 本机实测校准（F0 分性别）
KOKORO_SPEAKERS = {"xiao_ya": 20, "chaowen": 1}

_model = None
_en_model = None
_kokoro_model = None
_voice_models: dict[str, object] = {}
_lock = threading.Lock()
_synth_lock = threading.Lock()


def normalize_voice(voice: str = "") -> str:
    """音色 id 归一化：只留字母数字下划线，未知值按默认音色处理。"""
    vid = re.sub(r"[^0-9A-Za-z_\-]", "", str(voice or "")).strip()
    return vid or DEFAULT_VOICE


def _voice_dir_overrides() -> dict[str, str]:
    raw = os.getenv(VOICE_DIRS_ENV, "")
    out: dict[str, str] = {}
    for item in raw.split(","):
        key, _, val = item.partition("=")
        key, val = key.strip(), val.strip()
        if key and val:
            out[key] = val
    return out


def voice_model_dir(voice: str = "") -> Path:
    """音色 → 模型目录。未知音色回退默认目录（宁可音色不对，不要没声音）。"""
    vid = normalize_voice(voice)
    if vid == DEFAULT_VOICE:
        return model_dir()
    override = _voice_dir_overrides().get(vid)
    if override:
        p = Path(override)
        return p if p.is_absolute() else ROOT / p
    name = VOICE_MODELS.get(vid)
    if name:
        return MODELS_DIR / "tts" / name
    return model_dir()


def model_dir(language: str = "") -> Path:
    if str(language).lower().startswith("en"):
        p = Path(os.getenv("TTS_CPU_EN_MODEL_DIR", str(EN_DIR)))
    else:
        p = Path(os.getenv("TTS_CPU_MODEL_DIR", str(DEFAULT_DIR)))
    return p if p.is_absolute() else ROOT / p


def _find_onnx(d: Path) -> Path | None:
    if not d.is_dir():
        return None
    # 优先 int8：体积小、CPU 上更快
    return min((p for p in d.glob("*.onnx") if p.is_file()),
               key=lambda p: ("int8" not in p.name, p.name), default=None)


def piper_en_dir() -> Path:
    p = Path(os.getenv("TTS_CPU_EN_PIPER_DIR", str(EN_PIPER_DIR)))
    return p if p.is_absolute() else ROOT / p


def piper_en_available() -> bool:
    d = piper_en_dir()
    return bool(_find_onnx(d) and (d / "tokens.txt").is_file())


def _vits_available(d: Path) -> bool:
    return bool(_find_onnx(d) and (d / "tokens.txt").is_file()
                and (d / "lexicon.txt").is_file())


def available(language: str = "") -> bool:
    """权重齐不齐（不看是否已加载）。英文优先 Piper；中文kokoro 优先于 vits。"""
    if str(language).lower().startswith("en") and piper_en_available():
        return True
    if engine() == "kokoro":
        return kokoro_available()
    return _vits_available(model_dir(language))


def kokoro_dir() -> Path:
    p = os.getenv(KOKORO_DIR_ENV, "")
    if p:
        p = Path(p)
        return p if p.is_absolute() else ROOT / p
    # 默认：优先 fp32 完整权重（音质显著好于 int8——int8 量化有可闻的
    # 电流底噪，实测确认），fp32 缺失时回落 int8 小包。
    for d in (KOKORO_DIR, KOKORO_INT8_DIR):
        if _find_onnx(d):
            return d
    return KOKORO_DIR


def kokoro_available() -> bool:
    d = kokoro_dir()
    return bool(_find_onnx(d)
                and (d / "voices.bin").is_file()
                and (d / "tokens.txt").is_file())


def engine() -> str:
    """当前生效的中文合成引擎：`kokoro` 或 `vits`（默认）。

    kokoro 需要显式开关 + 权重齐全；任何一项不满足都回落 vits——
    升级是锦上添花，**绝不能把声音搞没**。
    """
    if (os.getenv(KOKORO_ENGINE_ENV, "").strip().lower() == "kokoro"
            and kokoro_available()):
        return "kokoro"
    return "vits"


def _kokoro_speaker(voice: str = "") -> int:
    """音色 id → kokoro 的 sid。名字沿用 xiao_ya / chaowen，调用方无感知。"""
    vid = normalize_voice(voice)
    for item in os.getenv(KOKORO_SPEAKERS_ENV, "").split(","):
        k, _, v = item.partition("=")
        if k.strip() == vid:
            try:
                return int(v.strip())
            except ValueError:
                break
    return int(KOKORO_SPEAKERS.get(vid, 0))


def _kokoro_load():
    global _kokoro_model
    if _kokoro_model is not None:
        return _kokoro_model
    import sherpa_onnx
    d = kokoro_dir()
    with _lock:
        if _kokoro_model is None:
            print(f"[TTS-CPU] 加载 Kokoro（{d.name}，{engine()} 引擎）...")
            # lexicon 优先级：合并版（zh+en）> 中文版（本机实测校准用它）
            # > 英文版。中文为主的绘本内容用 lexicon-zh，英文词靠 espeak 前端。
            lex = next((d / n for n in ("lexicon-zh-en.txt", "lexicon-zh.txt",
                                        "lexicon-us-en.txt")
                        if (d / n).is_file()), None)
            rules = ",".join(str(p) for p in sorted(d.glob("*.fst")))
            cfg = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(_find_onnx(d)),
                        voices=str(d / "voices.bin"),
                        tokens=str(d / "tokens.txt"),
                        lexicon=str(lex) if lex else "",
                        dict_dir=str(d / "dict") if (d / "dict").is_dir() else "",
                        data_dir=str(d / "espeak-ng-data")
                        if (d / "espeak-ng-data").is_dir() else "",
                    ),
                    num_threads=THREADS, provider="cpu",
                ),
                rule_fsts=rules,
            )
            _kokoro_model = sherpa_onnx.OfflineTts(cfg)
    return _kokoro_model


def _kokoro_synth(text: str, output_path, voice: str = "",
                  speed: float | None = None) -> str:
    """Kokoro 合成路径：一个模型多说话人，换音色 = 换 sid。"""
    import numpy as np
    import soundfile as sf
    tts = _kokoro_load()
    with _synth_lock:
        audio = tts.generate(text, sid=_kokoro_speaker(voice),
                             speed=SPEED if speed is None else float(speed))
    samples = np.asarray(audio.samples, dtype="float32")
    out = Path(output_path)
    tmp = out.with_name(f".{out.name}.{threading.get_ident()}.tmp.wav")
    try:
        sf.write(str(tmp), samples, int(audio.sample_rate))
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return str(output_path)


def loaded() -> bool:
    return _model is not None


def voice_available(voice: str = "") -> bool:
    """某个音色的权重齐不齐（只看文件，不加载模型）。

    kokoro 引擎下所有音色共用一套权重，权重在则全部可用；
    vits 引擎下才是"每音色一个目录"。
    """
    if engine() == "kokoro":
        return kokoro_available()
    return _vits_available(voice_model_dir(voice))


def voices() -> list[str]:
    """当前磁盘上真正可用的音色清单（默认音色排第一）。"""
    ok = [v for v in VOICE_MODELS if voice_available(v)]
    if DEFAULT_VOICE in ok:
        ok.remove(DEFAULT_VOICE)
        ok.insert(0, DEFAULT_VOICE)
    return ok


def _build(d: Path | None = None):
    import sherpa_onnx
    d = Path(d or model_dir())
    onnx = _find_onnx(d)
    rules = [str(d / f) for f in ("date.fst", "number.fst", "phone.fst")
             if (d / f).exists()]
    cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(onnx),
                lexicon=str(d / "lexicon.txt"),
                tokens=str(d / "tokens.txt"),
            ),
            num_threads=THREADS,
            provider="cpu",
        ),
        rule_fsts=",".join(rules),
        max_num_sentences=1,
    )
    return sherpa_onnx.OfflineTts(cfg)


def load(language: str = "", voice: str = ""):
    """加载模型（约 1.2 s）。线程安全，可重复调用。

    默认音色沿用原单例 `_model`（`loaded()` / `unload()` 语义不变）；
    其它音色按 id 缓存在 `_voice_models`，互不覆盖。
    """
    global _model, _en_model
    en = str(language).lower().startswith("en")
    if en:
        if _en_model is not None:
            return _en_model
        with _lock:
            if _en_model is None:
                if piper_en_available():
                    from piper import PiperVoice
                    onnx = _find_onnx(piper_en_dir())
                    print(f"[TTS-CPU] 加载英文 Piper {onnx.name} ...")
                    _en_model = PiperVoice.load(str(onnx))
                elif available("en"):
                    print(f"[TTS-CPU] 加载英文 {model_dir('en').name} ...")
                    _en_model = _build(model_dir("en"))
                else:
                    raise RuntimeError(
                        f"英文 CPU TTS 权重缺失：{piper_en_dir()} / {model_dir('en')}")
        return _en_model
    vid = normalize_voice(voice)
    if vid == DEFAULT_VOICE:
        if _model is not None:
            return _model
        if not available():
            raise RuntimeError(f"CPU TTS 权重缺失：{model_dir()}")
        with _lock:
            if _model is None:
                print(f"[TTS-CPU] 加载 {model_dir().name} ...")
                _model = _build()
        return _model
    cached = _voice_models.get(vid)
    if cached is not None:
        return cached
    d = voice_model_dir(vid)
    if not voice_available(vid):
        raise RuntimeError(f"CPU TTS 音色权重缺失：{vid}（{d}）")
    with _lock:
        cached = _voice_models.get(vid)
        if cached is None:
            print(f"[TTS-CPU] 加载音色 {vid}（{d.name}）...")
            cached = _build(d)
            _voice_models[vid] = cached
    return cached


def unload() -> bool:
    global _model, _en_model, _kokoro_model
    if _model is None and _en_model is None and not _voice_models \
            and _kokoro_model is None:
        return False
    with _lock:
        _model = None
        _en_model = None
        _kokoro_model = None
        _voice_models.clear()
    import gc
    gc.collect()
    return True


def synthesize_to_file(text: str, output_path, speed: float | None = None,
                       language: str = "", voice: str = "",
                       prefer: str = "") -> str:
    """CPU 合成并写成 wav，返回路径。

    language=en 用 MeloTTS/Piper 英文模型（音色固定，voice 被忽略）；
    中文按 voice 选模型实例，未知音色回退默认；
    `TTS_CPU_ENGINE=kokoro` 且权重齐时走 Kokoro（音质升级，sid 选音色）。

    prefer="vits"：本次强制走 piper（暖存路由的实时通道——Kokoro 只在
    后台预合成用，不能让孩子等）。暖存关闭时调用方不传这个参数，
    调用形状与加入本参数前完全一致（测试替身按旧签名固定参数）。
    """
    import numpy as np
    import soundfile as sf
    # Kokoro 分支：中文专用（英文仍走 piper，质量已足够且 kokoro 英文还需
    # espeak 前端，暂不切）。任何异常都回落 vits——合成失败不能没有声音。
    if (engine() == "kokoro" and prefer != "vits"
            and not str(language).lower().startswith("en")):
        try:
            return _kokoro_synth(text, output_path, voice=voice, speed=speed)
        except Exception as exc:                # noqa: BLE001
            print(f"[TTS-CPU] Kokoro 合成失败，回落 vits：{exc}")
    tts = load(language, voice)
    rate = 22050
    # sherpa OfflineTts 用 generate()，PiperVoice 用 synthesize()。
    # 先认 generate，避免任意 Mock/包装对象因动态属性被误判成 Piper。
    if not hasattr(tts, "generate") and hasattr(tts, "synthesize"):  # Piper
        from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=1.0 / max(0.5, float(
            SPEED if speed is None else speed)))
        with _synth_lock:
            chunks = list(tts.synthesize(text, syn_config=cfg))
        samples = np.concatenate(
            [np.asarray(c.audio_float_array, dtype="float32") for c in chunks]
        ) if chunks else np.zeros(0, dtype="float32")
        if chunks:
            rate = int(chunks[0].sample_rate)
    else:
        audio = tts.generate(text, sid=0,
                             speed=SPEED if speed is None else speed)
        samples = np.asarray(audio.samples, dtype="float32")
        rate = int(audio.sample_rate)
    # 同一页重复翻页时，asyncio 取消不了已在跑的 to_thread，旧合成仍可能在写；
    # 两条流直接写同一个 wav 会交叉损坏。写独立 tmp 再原子替换。
    out = Path(output_path)
    tmp = out.with_name(f".{out.name}.{threading.get_ident()}.tmp.wav")
    try:
        sf.write(str(tmp), samples, rate)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return str(output_path)


def info() -> dict:
    d = model_dir()
    onnx = _find_onnx(d)
    return {
        "available": available(),
        "loaded": loaded(),
        "engine": engine(),
        "kokoro_available": kokoro_available(),
        "kokoro_dir": str(kokoro_dir()),
        "dir": str(d),
        "model": onnx.name if onnx else None,
        "size_mb": round(onnx.stat().st_size / 1024 / 1024, 1) if onnx else 0,
        "threads": THREADS,
        "sample_rate": 22050,
        "default_voice": DEFAULT_VOICE,
        "voices": voices(),
        "voice_dirs": {v: str(voice_model_dir(v)) for v in VOICE_MODELS},
        "english_available": available("en"),
        "english_dir": str(model_dir("en")),
        "english_piper_available": piper_en_available(),
        "english_piper_dir": str(piper_en_dir()),
        "english_engine": ("piper" if piper_en_available() else "melo"),
    }
