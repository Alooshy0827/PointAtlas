"""语音合成 / 识别引擎的「该走哪个」路由（调度层只认这一个入口）。

TTS 规则：
    GUIDE_V2（默认开）：CPU 全程——只要 CPU 权重在，auto 不论长短都走 CPU
        （sherpa-onnx int8，整段故事 ~4 s，不占显存）。实测 GPU CosyVoice2
        即便 fp16 也 18.6 s/段、vLLM 不可用，长文走 GPU 会拖垮每页等待。
    回滚 POINTATLAS_GUIDE_V2=0：恢复旧规则——短句（<= TTS_CPU_MAX_CHARS，默认
        120）走 CPU，超长段走 GPU（CosyVoice2，4.5 GB 显存，慢 10~15 倍）。
    显式 TTS_ENGINE=cpu|gpu 始终优先；GPU 忙 / CPU 合成失败 → 退回另一引擎，
        宁可音色差一点也不要没声音。

ASR 规则：
    默认就吃 CPU（sherpa-onnx SenseVoice ONNX，模型与 FunASR 同一个，
    但不用 CUDA、也不跟 ComfyUI 抢卡）→ 视频渲染期间照样能听孩子说话
    CPU 权重缺失 / 失败才回 GPU FunASR。

环境变量：
    TTS_ENGINE        auto | cpu | gpu，默认 auto
    TTS_CPU_MAX_CHARS auto 模式下走 CPU 的字数上限，默认 120（覆盖整页正文；
                      实测 CosyVoice 比 CPU 慢 10~15 倍，只有配音质时才值得等）
    ASR_ENGINE        auto | cpu | gpu，默认 auto（auto = 有 CPU 权重就用 CPU）
"""

from __future__ import annotations

import math
import os
import re
import threading
from pathlib import Path

# 语速总闸（孩子"慢一点/快一点"调节）：所有 TTS 都经 speak_to_file，
# 在这里统一生效。sherpa speed 越大越快；有界防止过快/过慢听不清。
# GPU CosyVoice 不暴露语速参数，长文走 GPU 时语速不变（CPU 短句才生效）。
_SPEED_LOCK = threading.Lock()
_SPEED = float(os.getenv("TTS_SPEED", "1.0"))
SPEED_MIN = 0.6
SPEED_MAX = 1.6


def get_speed() -> float:
    return _SPEED


# ---------------------------------------------------------------- 角色情绪
# sherpa-onnx 的 VITS 权重不支持音高控制，所以"情绪"只能靠**语速 + 停顿**表达。
# 这是硬件/模型限制，不是偷懒：调 pitch 会拿到变调的怪声，反而破坏角色感。
# 取值克制（0.88–1.12）：孩子听的是故事，不是表演；幅度再大就听不清字了。
_EMOTION_SPEED: dict[str, float] = {
    "开心": 1.10, "高兴": 1.10, "兴奋": 1.12, "激动": 1.12, "快乐": 1.08,
    "惊讶": 1.08, "好奇": 1.04, "生气": 1.06,
    "难过": 0.88, "伤心": 0.88, "悲伤": 0.88,
    "害怕": 0.90, "紧张": 0.92, "疲惫": 0.92,
    "平静": 1.00, "安静": 0.96,
}


def emotion_speed(emotion: str) -> float:
    """页/角色的情绪 → 语速倍率。认不出就返回 1.0（保持原速）。

    只用于**角色台词**，旁白不改：旁白忽快忽慢会让整本书听起来很怪。
    """
    s = str(emotion or "").strip()
    if not s:
        return 1.0
    for word, rate in _EMOTION_SPEED.items():
        if word in s:
            return rate
    return 1.0


def emotion_rules() -> dict[str, float]:
    """情绪语速表（文档/测试用）。"""
    return dict(_EMOTION_SPEED)


def set_speed(speed: float) -> float:
    global _SPEED
    # nan/inf 会让 sherpa 的语速参数变成 NaN，合成直接静音或抛错；
    # 这是 /api/voice/speed 的入参边界，统一收敛回正常语速。
    try:
        v = float(speed)
    except (TypeError, ValueError):
        v = 1.0
    if not math.isfinite(v):
        v = 1.0
    with _SPEED_LOCK:
        _SPEED = max(SPEED_MIN, min(SPEED_MAX, v))
    return _SPEED


def cpu_max_chars() -> int:
    return int(os.getenv("TTS_CPU_MAX_CHARS", "120"))


_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;…])|(?<=\.)\s+|\n+")
_BREAKS = "，,、,;；:： "


def _split_long(seg: str, max_chars: int) -> list[str]:
    out = []
    while len(seg) > max_chars:
        cut = max(seg.rfind(ch, max(1, max_chars // 2), max_chars)
                  for ch in _BREAKS)
        if cut <= 0:
            cut = max_chars
        out.append(seg[:cut].strip())
        seg = seg[cut:].strip()
    if seg:
        out.append(seg)
    return [s for s in out if s]


def split_sentences(text: str, max_chars: int | None = None) -> list[str]:
    """分句（流式 TTS 用）：先按句末标点切，超长再按逗号/空格切。"""
    max_chars = int(max_chars or os.getenv("TTS_STREAM_MAX_CHARS", "42"))
    raw = _SENT_SPLIT.split((text or "").strip())
    parts: list[str] = []
    for seg in raw:
        seg = seg.strip()
        if seg:
            parts.extend(_split_long(seg, max_chars))
    merged: list[str] = []
    for p in parts:
        # 3 字以内的碎片（"好。"）单独合成不划算，并进相邻句。
        if merged and (len(p) <= 3 or len(merged[-1]) <= 3) \
                and len(merged[-1]) + len(p) <= max_chars:
            merged[-1] = merged[-1] + p
        else:
            merged.append(p)
    if not merged and (text or "").strip():
        merged = [text.strip()]
    return merged


def _pick(text: str, engine: str | None, language: str = "") -> str:
    from backend.agents import tts_cpu
    from backend.config import GUIDE_V2

    want = (engine or os.getenv("TTS_ENGINE", "auto")).strip().lower()
    if want in ("cpu", "gpu"):
        return want
    # C07：英文优先走本机 MeloTTS（中文 piper 读英文不可用）。
    if str(language).lower().startswith("en") and tts_cpu.available("en"):
        return "cpu"
    if tts_cpu.available():
        # GUIDE_V2：CPU 全程。实测 GPU CosyVoice2 即便 fp16 也 18.6s/段、
        # vLLM 加速不可用，长故事甩给 GPU 会让孩子每页多等十几秒；故 auto
        # 不再按字数分流。回滚=0 时恢复旧的「<=120 字走 CPU，否则 GPU」。
        if GUIDE_V2 or len(text) <= cpu_max_chars():
            return "cpu"
    return "gpu"


def speak_to_file(text: str, output_path, engine: str | None = None,
                  speed: float | None = None,
                  language: str = "",
                  voice: str | None = None) -> tuple[str, str]:
    """合成到文件，返回 (路径, 实际用的引擎)。

    speed=None 时用全局语速总闸（get_speed）；显式传值则覆盖本次合成。
    language="en" 时用 MeloTTS 中英模型；未指定按字符自动判定。
    voice 是分角色配音的音色 id（CPU：xiao_ya/chaowen；GPU：voices.json 的
    音色名）。None/空 = 各引擎默认音色，行为与加入本参数前完全一致。
    """
    from backend.agents import tts_cpu

    if not language:
        cjk = len(re.findall(r"[\u3400-\u9fff]", text or ""))
        latin = len(re.findall(r"[A-Za-z]", text or ""))
        language = "en" if latin > cjk * 2 and latin > 8 else "zh"
    rate = get_speed() if speed is None else float(speed)
    # 固定话术语音包（2026-11-18）：构建期 Kokoro 预生成，运行时直读。
    # 放在引擎路由之前：不管 auto 选 CPU/GPU、还是显式 TTS_ENGINE=gpu，
    # 固定句都不该再热合成；命中也就不加载任何 TTS 模型。
    if not str(language).lower().startswith("en"):
        from backend.agents import voice_pack
        hit_pack = voice_pack.copy_to(
            text, output_path, voice=voice or "", speed=rate)
        if hit_pack:
            return hit_pack, "pack"
    choice = _pick(text, engine, language)
    if choice == "cpu":
        # 三级路由（2026-11-17）：实时回答 piper 先出声，Kokoro 只在后台
        # 暖存里用（fixed 预合成 + 空闲升级）。暖存休眠（没开 kokoro 引擎）
        # 时以下全部短路，调用形状与加入前逐字节一致。
        from backend.agents import tts_warm
        warm_on = tts_warm.enabled() and not str(language).lower().startswith("en")
        if warm_on:
            tts_warm.mark_live()
            hit = tts_warm.lookup(text, voice=voice or "", speed=rate)
            if hit:
                # 契约：调用方拿到的路径必须有文件。老调用方（_speak_answer、
                # 分段合成）不理会返回值、只认自己传入的 output_path——所以
                # 命中时把暖存文件**复制到 output_path**，而不是直接回暖存路径。
                try:
                    import shutil
                    out = Path(output_path)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    tmp = out.with_name(f".{out.name}.wrm.tmp")
                    shutil.copyfile(hit, tmp)
                    os.replace(tmp, out)
                    return str(out), "warm"
                except OSError as exc:
                    print(f"[TTS] 暖存复制失败（{exc}），用暖存原路径")
                    return hit, "warm"
        try:
            # voice 为空时保持原有调用形状：不传 voice 关键字。测试替身/外部
            # 包装常按旧签名固定参数，多传一个关键字就会 TypeError 并误落到 GPU
            #（已在 test_speech 实测复现）。开关关闭必须与旧链路逐字节一致。
            if language == "en":
                return tts_cpu.synthesize_to_file(
                    text, output_path, speed=rate, language="en"), "cpu"
            prefer = ("vits" if tts_warm.live_prefer() != "kokoro"
                      else "") if warm_on else ""
            if prefer:
                # 实时通道强制 piper；Kokoro 升级交给后台（tts_warm.note）
                if voice:
                    out = tts_cpu.synthesize_to_file(
                        text, output_path, speed=rate, voice=voice,
                        prefer=prefer)
                else:
                    out = tts_cpu.synthesize_to_file(
                        text, output_path, speed=rate, prefer=prefer)
                tts_warm.note(text, out, voice=voice or "", speed=rate)
                return out, "cpu"
            if voice:
                return tts_cpu.synthesize_to_file(
                    text, output_path, speed=rate, voice=voice), "cpu"
            return tts_cpu.synthesize_to_file(
                text, output_path, speed=rate), "cpu"
        except Exception as exc:
            print(f"[TTS] CPU 引擎失败（{exc}），改用 GPU")
            choice = "gpu"

    from backend import resource
    try:
        with resource.gpu_lease("torch"):
            from backend.agents import tts
            if voice:
                return tts.synthesize_to_file(
                    text, output_path, voice=voice), "gpu"
            return tts.synthesize_to_file(text, output_path), "gpu"
    except Exception as exc:
        ok = (tts_cpu.available("en") if language == "en"
              else tts_cpu.available())
        if not ok:
            raise
        print(f"[TTS] GPU 不可用（{exc}），回退 CPU")
        if language == "en":
            return tts_cpu.synthesize_to_file(
                text, output_path, speed=rate, language="en"), "cpu"
        if voice:
            return tts_cpu.synthesize_to_file(
                text, output_path, speed=rate, voice=voice), "cpu"
        return tts_cpu.synthesize_to_file(
            text, output_path, speed=rate), "cpu"


def _pick_asr(engine: str | None) -> str:
    from backend.agents import asr_cpu

    want = (engine or os.getenv("ASR_ENGINE", "auto")).strip().lower()
    if want in ("cpu", "gpu"):
        return want
    return "cpu" if asr_cpu.available() else "gpu"


def transcribe_text(audio_path, engine: str | None = None,
                    language: str | None = None) -> tuple[str, str]:
    """识别一段音频，返回 (文本, 实际用的引擎)。language 默认配置 auto。"""
    from backend.agents import asr_cpu

    if _pick_asr(engine) == "cpu":
        try:
            if language:
                return asr_cpu.transcribe_text(audio_path, language), "cpu"
            return asr_cpu.transcribe_text(audio_path), "cpu"
        except Exception as exc:
            print(f"[ASR] CPU 引擎失败（{exc}），改用 GPU")

    from backend import resource
    with resource.gpu_lease("torch"):
        from backend.agents import asr
        return asr.transcribe_text(audio_path), "gpu"


def info() -> dict:
    from backend.agents import asr_cpu, tts_cpu

    return {
        "tts_engine": os.getenv("TTS_ENGINE", "auto"),
        "tts_cpu_max_chars": cpu_max_chars(),
        "tts_cpu": tts_cpu.info(),
        "asr_engine": os.getenv("ASR_ENGINE", "auto"),
        "asr_cpu": asr_cpu.info(),
    }
