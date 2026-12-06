"""离线构建固定话术语音包（Kokoro），产物随源码分发。

为什么需要它：
  运行时 `tts_warm` 只在“页就绪后”预热 CROWD/拟声词，固定提示语仍然
  首次播放时实时合成；而默认 `.env` 没开 Kokoro 时连暖存都不生效。
  这个工具把**可预知的固定句**在构建期一次性合成成 WAV，运行时只查表、
  直接播放，不再走 TTS。

用法：
  python tools/build_voice_pack.py --dry-run
  python tools/build_voice_pack.py
  python tools/build_voice_pack.py --voice xiao_ya,chaowen --speeds 0.8,1.0,1.2
  python tools/build_voice_pack.py --force

产物：
  assets/voice/fixed/<key>.wav
  assets/voice/fixed/manifest.json

约定：
  - key = sha1(text + "\n" + canonical_voice + "\n" + speed)[:20]
  - canonical_voice：空音色按 xiao_ya 计（与 tts_cpu 默认 sid 20 一致）
  - 文本必须逐字稳定；改文案后必须重跑，否则运行时查不到会回落实时 TTS
  - 只生成中文固定句；故事/问答等页相关内容不在这里预生成
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 只影响构建进程；运行时仍按 .env 决定实时引擎。
os.environ.setdefault("TTS_CPU_ENGINE", "kokoro")

DEFAULT_OUT = ROOT / "assets" / "voice" / "fixed"
DEFAULT_VOICE = "xiao_ya"
# 2026-11-18 用户拍板“按角色扩包”：固定句同时预生成旁白音色与角色音色。
DEFAULT_VOICES = "xiao_ya,chaowen"
DEFAULT_SPEEDS = "0.8,1.0,1.2"
# 构建期额外补的固定句：不属于 PROMPT_POOLS，但同样不该实时合成。
# 这些散落在 app/main.py 的 _voice_hint(...) 里，都是固定文案；
# 改文案后必须重跑本工具，否则 preflight 的 voicepack 步骤会报缺。
EXTRA_TEXTS = (
    "我看看哦。",
    "这一页我们先看看画面，好吗？",
    "我这会儿有点走神，你再说一次好吗",
    "刚才的故事我都记着呢，翻一页我就接着讲",
    "我还没准备好听你说话，先一起看看书里的画吧",
    "家长模式中，先让家长说“退出家长模式”",
    "我这会儿有点迷糊，先听我讲这一页吧",
    "我在呢，想听哪一页？",
    "家长说先安静一会儿",
    "我在这儿陪着你呢",
    "我刚才的故事都记在小本子上啦",
    "已经是第一页啦",
    "已经是最后一页啦",
    "家长模式：内容问答已限制",
    "已退出家长模式，可以继续提问了",
    "家长：已静音",
    "家长：声音已打开",
    "家长：开始重新标定，请把手移出光路",
    "家长确认，正在退出",
)
# 这些常量是“匹配词/前缀”，不是要对孩子说的话，不能进语音包。
EXCLUDE_NAMES = {"VOICE_PARENT_PREFIXES", "VOICE_WAKE_WORDS"}


def canonical_voice(voice: str) -> str:
    return (str(voice or "").strip() or DEFAULT_VOICE)


def pack_key(text: str, voice: str = "", speed: float = 1.0) -> str:
    raw = f"{str(text or '').strip()}\n{canonical_voice(voice)}\n{float(speed):.3f}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def collect_texts() -> list[str]:
    """收集所有可预知的固定句：PROMPT_POOLS + VOICE_* 常量 + 显式补充。"""
    from app import config as C

    texts: list[str] = []
    for pool in getattr(C, "PROMPT_POOLS", {}).values():
        texts.extend(str(x or "").strip() for x in pool)
    for name in dir(C):
        if not name.startswith("VOICE_") or name in EXCLUDE_NAMES:
            continue
        val = getattr(C, name)
        if isinstance(val, str):
            texts.append(val.strip())
        elif isinstance(val, (list, tuple)):
            texts.extend(str(x or "").strip() for x in val)
    texts.extend(EXTRA_TEXTS)
    # 去重但保持顺序，方便日志核对
    uniq: list[str] = []
    seen: set[str] = set()
    for t in texts:
        if t and t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def estimate(texts: list[str], speeds: list[float],
             voices: int = 1) -> tuple[float, float]:
    """粗估总音频秒数与 WAV 体积（24 kHz、单声道、16-bit）。"""
    chars = sum(len(t) for t in texts)
    # Kokoro 中文实测约 4.7 字/秒（2026-11-18 探针：25 字 5.26 s）
    seconds = chars / 4.7 * len(speeds) * max(1, int(voices))
    mb = seconds * 24000 * 2 / 1024 / 1024
    return seconds, mb


def load_manifest(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def speech_text(text: str) -> str:
    """TTS 专用清洗：只去掉不发音的字符，manifest/key 仍保留原句。"""
    return (str(text or "").replace("“", "").replace("”", "")
            .replace("Max", "麦克斯").replace("/", "、"))


def build(texts: list[str], speeds: list[float], voices: list[str], out_dir: Path,
          force: bool = False) -> dict:
    from backend.agents import tts_cpu

    if tts_cpu.engine() != "kokoro":
        raise RuntimeError(
            "Kokoro 未生效：检查 models/tts/kokoro-multi-lang-v1_1 是否存在，"
            "或 TTS_CPU_ENGINE 是否被外部环境覆盖")
    voices = [canonical_voice(v) for v in voices if str(v).strip()]
    if not voices:
        voices = [DEFAULT_VOICE]
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    old = load_manifest(manifest_path)
    entries = dict(old.get("entries") or {})
    total = len(texts) * len(speeds) * len(voices)
    done = 0
    t0 = time.time()
    for voice in voices:
        for text in texts:
            for speed in speeds:
                key = pack_key(text, voice, speed)
                target = out_dir / f"{key}.wav"
                if target.is_file() and not force:
                    done += 1
                    continue
                tmp = out_dir / f".{key}.{os.getpid()}.tmp.wav"
                try:
                    tts_cpu.synthesize_to_file(
                        speech_text(text), tmp, speed=float(speed), voice=voice)
                    os.replace(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
                try:
                    import soundfile as sf
                    info = sf.info(str(target))
                    dur = float(info.duration)
                except Exception:                       # noqa: BLE001
                    dur = 0.0
                entries[key] = {
                    "text": text,
                    "voice": canonical_voice(voice),
                    "speed": round(float(speed), 3),
                    "file": target.name,
                    "chars": len(text),
                    "dur_s": round(dur, 3),
                    "bytes": target.stat().st_size,
                }
                done += 1
                if done % 10 == 0 or done == total:
                    print(f"[voice-pack] {done}/{total}  "
                          f"{time.time() - t0:.1f}s  {voice}  {text[:18]}")
    manifest = {
        "version": 1,
        "model": "kokoro-multi-lang-v1_1",
        "voice": voices[0],
        "voices": voices,
        "speeds": [round(float(s), 3) for s in speeds],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # 只保留本次构建范围内的键，旧文案/旧语速的条目不再混进清单。
        "entries": {k: v for k, v in entries.items()
                    if k in {pack_key(t, vi, sp) for t in texts
                             for vi in voices for sp in speeds}},
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="构建固定话术 Kokoro 语音包")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--voice", default=DEFAULT_VOICES,
                   help="逗号分隔音色；默认 xiao_ya,chaowen")
    p.add_argument("--speeds", default=DEFAULT_SPEEDS)
    p.add_argument("--force", action="store_true", help="覆盖已存在的 wav")
    p.add_argument("--dry-run", action="store_true", help="只列清单与估算")
    args = p.parse_args(argv)

    speeds = [float(x) for x in str(args.speeds).split(",") if x.strip()]
    if not speeds:
        print("--speeds 不能为空", file=sys.stderr)
        return 2
    voices = [canonical_voice(v) for v in str(args.voice).split(",") if v.strip()]
    if not voices:
        print("--voice 不能为空", file=sys.stderr)
        return 2
    texts = collect_texts()
    seconds, mb = estimate(texts, speeds, voices=len(voices))
    print(f"固定句 {len(texts)} 条，音色 {voices}，语速 {speeds}，"
          f"预计音频 {seconds:.0f}s / {mb:.1f} MB")
    if args.dry_run:
        for i, t in enumerate(texts, 1):
            print(f"{i:02d}. {t}")
        return 0

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    try:
        manifest = build(texts, speeds, voices, out_dir, force=args.force)
    except Exception as exc:                     # noqa: BLE001
        print(f"[voice-pack] 失败：{exc}", file=sys.stderr)
        return 1
    print(f"[voice-pack] 完成：{len(manifest.get('entries') or {})} 条 -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
