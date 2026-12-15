"""固定话术语音包：构建期由 Kokoro 预生成，运行时只查表播放。

与 `tts_warm` 的区别：
  - warm：运行时后台合成，命中才加速；首次播放仍要合成，重启后 `data/` 才算数；
  - pack：构建期生成、随源码分发；`speech.speak_to_file` 查到时**完全不碰 TTS**。

开关（默认开，缺失时自动回落，不改变旧链路）：
  - `POINTATLAS_VOICE_PACK=0` 关闭；
  - `POINTATLAS_VOICE_PACK_DIR` 指定目录（默认 `assets/voice/fixed`）。

契约：命中后必须把文件复制到调用方传入的 `output_path`，因为老调用方
（`scheduler.say` 等）只认自己的路径、不理会返回值。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

from backend.config import ROOT

ENV_ON = "POINTATLAS_VOICE_PACK"
ENV_DIR = "POINTATLAS_VOICE_PACK_DIR"
DEFAULT_DIR = ROOT / "assets" / "voice" / "fixed"
DEFAULT_VOICE = "xiao_ya"

_lock = threading.Lock()
_cache_path: Path | None = None
_cache_mtime: float = -1.0
_cache_entries: dict[str, dict] = {}
_cache_speeds: tuple[float, ...] = (0.8, 1.0, 1.2)
_cache_voices: tuple[str, ...] = (DEFAULT_VOICE,)


def enabled() -> bool:
    return os.getenv("POINTATLAS_VOICE_PACK", "1").strip().lower() not in (
        "0", "false", "off", "no", "")


def canonical_voice(voice: str = "") -> str:
    return (str(voice or "").strip() or DEFAULT_VOICE)


def pack_dir() -> Path:
    p = Path(os.getenv("POINTATLAS_VOICE_PACK_DIR", "") or DEFAULT_DIR)
    return p if p.is_absolute() else ROOT / p


def key(text: str, voice: str = "", speed: float | None = None) -> str:
    from backend.agents import tts_cpu
    sp = tts_cpu.SPEED if speed is None else float(speed)
    raw = f"{str(text or '').strip()}\n{canonical_voice(voice)}\n{sp:.3f}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _load() -> dict[str, dict]:
    """按 manifest 的 mtime 缓存；构建后不需要重启服务。"""
    global _cache_path, _cache_mtime, _cache_entries, _cache_speeds, _cache_voices
    path = pack_dir() / "manifest.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        with _lock:
            _cache_path, _cache_mtime, _cache_entries = path, -1.0, {}
            _cache_speeds = (0.8, 1.0, 1.2)
            _cache_voices = (DEFAULT_VOICE,)
        return {}
    if path == _cache_path and mtime == _cache_mtime:
        return _cache_entries
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = dict(data.get("entries") or {})
        speeds = tuple(float(x) for x in (data.get("speeds") or ()))
        if not speeds:
            speeds = (0.8, 1.0, 1.2)
        voices = tuple(str(x) for x in (data.get("voices") or ()) if x)
        if not voices:
            voices = (canonical_voice(data.get("voice") or ""),)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        entries = {}
        speeds = (0.8, 1.0, 1.2)
        voices = (DEFAULT_VOICE,)
    with _lock:
        _cache_path, _cache_mtime, _cache_entries = path, mtime, entries
        _cache_speeds = tuple(sorted(set(speeds)))
        _cache_voices = tuple(dict.fromkeys(voices))
    return entries


def lookup(text: str, voice: str = "", speed: float | None = None) -> Path | None:
    """命中返回 wav 绝对路径；未启用/缺 manifest/缺文件返回 None。"""
    if not enabled():
        return None
    s = str(text or "").strip()
    if not s:
        return None
    entries = _load()
    entry = entries.get(key(s, voice, speed))
    if not entry:
        # 孩子说“快一点/慢一点”后语速是连续值（如 0.9），而语音包只预生成
        # 离散档位。命中不了精确档时取最近一档，避免固定句又退回实时合成。
        from backend.agents import tts_cpu
        requested = tts_cpu.SPEED if speed is None else float(speed)
        for cand in sorted(_cache_speeds, key=lambda x: abs(x - requested)):
            entry = entries.get(key(s, voice, cand))
            if entry:
                break
    if not entry:
        return None
    p = pack_dir() / str(entry.get("file") or "")
    try:
        if p.is_file() and p.stat().st_size > 1000:
            return p
    except OSError:
        return None
    return None


def copy_to(text: str, output_path, voice: str = "",
            speed: float | None = None) -> str | None:
    """命中后原子复制到 output_path；返回路径。失败/未命中返回 None。"""
    src = lookup(text, voice=voice, speed=speed)
    if src is None:
        return None
    out = Path(output_path)
    try:
        if out.resolve() == src.resolve():
            return str(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.name}.pack.tmp")
        shutil.copyfile(src, tmp)
        os.replace(tmp, out)
        return str(out)
    except OSError:
        return None


def missing(texts, voice: str = "", speeds=(1.0,)) -> list[str]:
    """覆盖检查：返回在指定音色/语速下缺包的文本（供测试/预检）。"""
    if not enabled():
        return []
    out: list[str] = []
    for t in texts or []:
        for s in speeds:
            if lookup(t, voice=voice, speed=float(s)) is None:
                out.append(f"{float(s):.1f}｜{t}")
    return out


def voices() -> tuple[str, ...]:
    """manifest 里已预生成的音色；缺 manifest 时退回默认音色。"""
    _load()
    return _cache_voices


def missing_all(texts, speeds=(1.0,)) -> list[str]:
    """覆盖检查：manifest 中每个音色都要有，供角色扩包后的预检。"""
    if not enabled():
        return []
    out: list[str] = []
    for v in voices():
        for t in texts or []:
            for s in speeds:
                if lookup(t, voice=v, speed=float(s)) is None:
                    out.append(f"{v}｜{float(s):.1f}｜{t}")
    return out


def stats() -> dict:
    entries = _load()
    return {
        "enabled": enabled(),
        "dir": str(pack_dir()),
        "entries": len(entries),
        "voices": list(voices()),
        "speeds": list(_cache_speeds),
        "manifest": str(pack_dir() / "manifest.json"),
    }
