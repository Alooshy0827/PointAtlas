"""TTS 暖存与三级路由（2026-11-17）。

用户拍板的策略：
  1. **固定声音**（等待语、CROWD 提问、拟声词播报句等可预知文本）
     → 页就绪后后台用 Kokoro 预合成进暖存，播放时直接命中，零合成延迟；
  2. **快速响应的多样内容**（指物/问答的临时回答）→ piper 先出声，
     不让孩子等 Kokoro（实测 RTF 0.72 vs piper 0.21，慢 3.4 倍）；
  3. **高质量需求或空闲时间** → 后台低优先级线程把刚念过的文本用 Kokoro
     重合成，覆盖刚播出的文件并写入暖存——下次同样的文本直接命中。

启用条件（两者都满足才生效，缺一休眠）：
  1. `TTS_CPU_ENGINE=kokoro`（与音质引擎同一个总闸：没有 Kokoro 就没有暖存）
  2. `POINTATLAS_TTS_WARM` 不为 0（默认开）

休眠时本模块**零副作用**：不开线程、不写文件、不改变任何调用形状——
测试环境没设 kokoro 引擎，行为与加入本模块前逐字节一致。

设计要点：
  - 暖存键 = sha1(文本 + 音色 + 语速)，目录 `data/tts_warm/`（不上云）；
  - 升级任务把合成结果**原子覆盖**到刚播出的文件上（os.replace），
    页缓存里存的 audio_path 不用改，下一次播放自动变成 Kokoro 音质；
  - 实时合成（piper）与暖存合成（Kokoro）用**不同的锁**：暖存任务
    永远不阻塞实时首声。只有用户把实时引擎也设成 kokoro 时才共用锁
    （同一个模型对象必须互斥）；
  - 空闲感知：实时合成刚发生后 1.2 s 内不开新任务，避免抢 CPU；
  - 失败记忆：Kokoro 任务失败过的文本不再重试（防止权重损坏时每条
    回答都触发一次注定失败的合成）。
"""

from __future__ import annotations

import hashlib
import os
import queue
import threading
import time
from pathlib import Path

from backend.config import DATA_DIR

WARM_ENV = "POINTATLAS_TTS_WARM"
DIR_ENV = "TTS_WARM_DIR"
MAX_MB_ENV = "TTS_WARM_MAX_MB"
MAX_CHARS_ENV = "TTS_WARM_MAX_CHARS"
LIVE_ENGINE_ENV = "POINTATLAS_TTS_LIVE_ENGINE"

DEFAULT_DIR = DATA_DIR / "tts_warm"
DEFAULT_MAX_MB = 150
DEFAULT_MAX_CHARS = 300
# 实时合成刚结束后多少秒内不开暖存任务（让出 CPU 给可能的下一条实时请求）
IDLE_GAP_S = 1.2

_queue: "queue.Queue[dict]" = queue.Queue()
_worker: threading.Thread | None = None
_klock = threading.Lock()          # 暖存 Kokoro 专用锁（与实时 piper 互不阻塞）
_queued: set[str] = set()          # 已排队未完成的 key
_failed: set[str] = set()          # 合成失败过的 key（本进程内不再重试）
_busy = False
_last_live = 0.0                   # 最近一次实时合成的时刻（单调钟）


def _flag(name: str, default: str = "1") -> bool:
    return os.getenv(name, default).strip().lower() not in (
        "0", "false", "off", "no", "")


def enabled() -> bool:
    """暖存是否生效：总闸在 kokoro 引擎上，另有独立开关可单独关。"""
    if not _flag(WARM_ENV):
        return False
    from backend.agents import tts_cpu
    return tts_cpu.engine() == "kokoro"


def live_prefer() -> str:
    """实时合成用哪个引擎。默认 vits（piper）保证首声延迟；
    彩排/演示等不在乎延迟的场景可设 POINTATLAS_TTS_LIVE_ENGINE=kokoro。"""
    return os.getenv(LIVE_ENGINE_ENV, "vits").strip().lower() or "vits"


def warm_dir() -> Path:
    p = Path(os.getenv(DIR_ENV, str(DEFAULT_DIR)))
    return p if p.is_absolute() else DATA_DIR / p


def _max_chars() -> int:
    try:
        return max(20, int(os.getenv(MAX_CHARS_ENV, str(DEFAULT_MAX_CHARS))))
    except ValueError:
        return DEFAULT_MAX_CHARS


def _max_mb() -> int:
    try:
        return max(5, int(os.getenv(MAX_MB_ENV, str(DEFAULT_MAX_MB))))
    except ValueError:
        return DEFAULT_MAX_MB


def key(text: str, voice: str = "", speed: float | None = None) -> str:
    from backend.agents import tts_cpu
    sp = tts_cpu.SPEED if speed is None else float(speed)
    raw = f"{str(text or '').strip()}\n{voice or ''}\n{sp:.3f}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def path_for(k: str) -> Path:
    return warm_dir() / f"{k}.wav"


def lookup(text: str, voice: str = "", speed: float | None = None) -> str | None:
    """暖存命中返回路径；未启用/未命中返回 None。"""
    if not enabled():
        return None
    p = path_for(key(text, voice, speed))
    try:
        return str(p) if p.is_file() and p.stat().st_size > 1000 else None
    except OSError:
        return None


def mark_live() -> None:
    """实时合成开始时调用：让暖存任务退避，把 CPU 先让给首声。"""
    global _last_live
    _last_live = time.monotonic()


def _ensure_worker() -> None:
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    with _klock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_worker_loop, name="tts-warm",
                                       daemon=True)
            _worker.start()


def submit_fixed(texts, voice: str = "", speed: float | None = None) -> int:
    """把一组固定话术排进暖存队列（预合成）。返回新排队的条数。

    已在暖存里 / 已排队 / 曾失败 / 超长的文本都会跳过；重复调用安全。
    """
    if not enabled():
        return 0
    n = 0
    for t in texts or []:
        s = str(t or "").strip()
        if not s or len(s) > _max_chars():
            continue
        k = key(s, voice, speed)
        if k in _queued or k in _failed or path_for(k).is_file():
            continue
        _queued.add(k)
        _queue.put({"key": k, "text": s, "voice": voice or "",
                    "speed": speed, "targets": []})
        n += 1
    if n:
        _ensure_worker()
    return n


def note(text: str, output_path=None, voice: str = "",
         speed: float | None = None) -> bool:
    """实时合成刚播出一段文本后调用：空闲时用 Kokoro 升级它。

    `output_path` 是刚播出的 wav——升级完成后会被**原子覆盖**，下一次
    播放同样的内容（页缓存命中）直接就是高质量版本。暖存里已有时立即
    覆盖（不用等合成）。
    """
    if not enabled():
        return False
    s = str(text or "").strip()
    if not s or len(s) > _max_chars():
        return False
    k = key(s, voice, speed)
    if k in _failed:
        return False
    p = path_for(k)
    if p.is_file():
        return _apply_targets(p, [output_path] if output_path else []) >= 1
    if k in _queued:
        return True                      # 排队中，不重复排
    _queued.add(k)
    _queue.put({"key": k, "text": s, "voice": voice or "", "speed": speed,
                "targets": [str(output_path)] if output_path else []})
    _ensure_worker()
    return True


def warm_page(content) -> int:
    """页就绪后预热本页的固定话术（CROWD 五问 + 拟声词播报句）。

    缓存命中同样要暖——孩子拿到页的路径多数命中缓存。句式必须与
    scheduler 的 touch/co_read 生成逻辑逐字一致，否则暖存永远命中不了。
    拟声词分支：第一次指到才有"叫声"，这里按"会叫"预生成（孩子第一次
    指正是最常见的情形；重复指到的命中不了也只是回落 piper，无损）。
    """
    if not enabled() or content is None:
        return 0
    texts: list[str] = []
    try:
        crowd = getattr(content, "crowd", None)
        if not crowd:
            from backend.agents import co_read
            crowd = co_read.crowd_list(content)
        for item in crowd or []:
            t = str((item or {}).get("text") or "").strip()
            if t:
                texts.append(t)
    except Exception as exc:             # noqa: BLE001
        print(f"[TTS-warm] crowd 预热跳过：{exc}")
    try:
        from backend.agents import object_sfx
        for obj in getattr(content, "objects", None) or []:
            name = str((obj or {}).get("name") or "").strip()
            desc = str((obj or {}).get("description") or "").strip()
            if not (name and desc):
                continue
            base = f"这是{name}。{desc}".strip()
            word = object_sfx.onomatopoeia(name)
            texts.append(f"{word}！{base}" if word else base)
    except Exception as exc:             # noqa: BLE001
        print(f"[TTS-warm] sfx 预热跳过：{exc}")
    return submit_fixed(texts)


def _kokoro_synth(text: str, out_path: Path, voice: str = "",
                  speed: float | None = None) -> None:
    """暖存专用的 Kokoro 合成。与实时链路共用模型对象，但锁的选择保证
    暖存任务不阻塞实时 piper（实时引擎也是 kokoro 时才共用 _synth_lock）。"""
    import numpy as np
    import soundfile as sf
    from backend.agents import tts_cpu
    tts = tts_cpu._kokoro_load()
    shared = live_prefer() == "kokoro"
    lock = tts_cpu._synth_lock if shared else _klock
    with lock:
        audio = tts.generate(text, sid=tts_cpu._kokoro_speaker(voice),
                             speed=tts_cpu.SPEED if speed is None else float(speed))
    samples = np.asarray(audio.samples, dtype="float32")
    out = Path(out_path)
    tmp = out.with_name(f".{out.name}.{threading.get_ident()}.tmp.wav")
    try:
        sf.write(str(tmp), samples, int(audio.sample_rate))
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def _apply_targets(warm_path: Path, targets) -> int:
    """把暖存文件原子覆盖到目标路径上。返回成功数。"""
    import shutil
    ok = 0
    for tgt in targets or []:
        if not tgt:
            continue
        try:
            t = Path(tgt)
            tmp = t.with_name(f".{t.name}.upg.tmp")
            shutil.copyfile(warm_path, tmp)
            os.replace(tmp, t)
            ok += 1
        except Exception as exc:         # noqa: BLE001
            print(f"[TTS-warm] 覆盖 {Path(tgt).name} 失败：{exc}")
    return ok


def _prune() -> None:
    """暖存超上限时按最旧先删（合成时间是财富，但磁盘不是无限的）。"""
    try:
        d = warm_dir()
        files = [p for p in d.glob("*.wav") if p.is_file()] if d.is_dir() else []
        total = sum(p.stat().st_size for p in files)
        cap = _max_mb() * 1024 * 1024
        if total <= cap:
            return
        for p in sorted(files, key=lambda x: x.stat().st_mtime):
            if total <= cap:
                break
            total -= p.stat().st_size
            p.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[TTS-warm] 清理失败：{exc}")


def _worker_loop() -> None:
    global _busy
    while True:
        job = _queue.get()
        if job is None:
            return
        _busy = True
        try:
            _run_job(job)
        except Exception as exc:         # noqa: BLE001
            _failed.add(job["key"])
            print(f"[TTS-warm] 任务失败（不再重试）：{exc}")
        finally:
            _busy = False
            _queued.discard(job["key"])
            _queue.task_done()


def _run_job(job: dict) -> None:
    # 空闲退避：实时合成刚发生时先让路
    while time.monotonic() - _last_live < IDLE_GAP_S:
        time.sleep(0.15)
    p = path_for(job["key"])
    p.parent.mkdir(parents=True, exist_ok=True)
    _kokoro_synth(job["text"], p, voice=job["voice"], speed=job["speed"])
    _apply_targets(p, job.get("targets"))
    _prune()


def flush(timeout: float = 30.0) -> bool:
    """等待队列清空（测试与退出时用）。超时返回 False。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _queue.empty() and not _busy:
            return True
        time.sleep(0.05)
    return False


def stats() -> dict:
    n = 0
    total = 0
    try:
        d = warm_dir()
        if d.is_dir():
            for p in d.glob("*.wav"):
                if p.is_file():
                    n += 1
                    total += p.stat().st_size
    except OSError:
        pass
    return {
        "enabled": enabled(),
        "live_engine": live_prefer(),
        "dir": str(warm_dir()),
        "files": n,
        "mb": round(total / 1024 / 1024, 1),
        "queued": _queue.qsize(),
        "failed": len(_failed),
        "max_mb": _max_mb(),
    }
