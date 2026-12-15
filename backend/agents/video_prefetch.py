"""视频预生成队列：让"翻到那一页时视频已经好了"，而不是翻到才开始算。

为什么需要单独的队列
--------------------
单页生成实测 266~418 s（81 帧 / 6 步蒸馏 LoRA），而孩子一页停留通常 20~60 s。
同步等生成 = 每次都转圈五分钟，阅读节奏直接断掉。唯一能把等待藏起来的办法是
**提前算**：页被识别/被读到时就排进队列，后台串行渲染，用户翻过去时直接命中缓存。

为什么是串行
------------
16 GB 显存只够一个 14B 任务（`gpu_lease` 本来就是排他语义）。并发提交只会互相
挤到 OOM，所以队列强制串行，用优先级保证"用户正在看的页"先算。

三个设计约束
------------
1. **队列有界**（默认 4）：翻得快时不能无限堆积，超出就丢最远的预取任务；
2. **不抢前台**：状态查询只读文件，不做任何 GPU 操作；
3. **自动预取不重试失败页**：`video_qa` 判不合格会落盘 `_motion_qa.json`，
   主动预取直接跳过，避免反复烧卡；用户显式 POST 才允许在预算内再试一次
   （R06）。`verification_required` 只排补检任务，不重新渲染（R07）。
"""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

# 优先级：数字越小越先跑
PRIORITY_FOREGROUND = 0      # 用户正要看这一页
PRIORITY_AHEAD = 1           # 预取下一页
PRIORITY_BEHIND = 2          # 更后面的页

MAX_QUEUE = 4


def enabled() -> bool:
    """默认关闭主动预取；只有用户显式点播才生成视频。

    基本阅读交互优先。确需恢复旧的自动预取时，可显式设置
    ``POINTATLAS_VIDEO_PREFETCH=1``（兼容旧名 ``VIDEO_PREFETCH``）。
    新名称优先，避免交接脚本以为关闭、实际仍抢 GPU。
    """
    import os
    raw = os.getenv("POINTATLAS_VIDEO_PREFETCH")
    if raw is None:
        raw = os.getenv("VIDEO_PREFETCH", "0")
    return raw.strip().lower() not in ("0", "false", "off", "no")

# 稳定终态原因：只有这些（或预算耗尽）才允许落到 unsupported；
# 其余失败一律 failed/retryable，避免一次临时故障永久停用该页（R06）。
_TERMINAL_REASONS = {"unsafe", "unsafe_prompt", "image_too_small",
                     "static_page", "budget_exhausted"}

_lock = threading.Lock()
# (priority, seq, page_id, kind)；kind = generate / verify
_queue: list[tuple[int, int, str, str]] = []
_running: str | None = None
_running_kind = ""
_done: dict[str, str] = {}                  # page_id -> "ready"/"unsupported"/"failed"
_done_reason: dict[str, str] = {}           # page_id -> reason_code
_epoch: dict[str, int] = {}                 # page_id -> 任务身份代次（regen 作废旧任务）
_worker: threading.Thread | None = None
_stop = threading.Event()
_seq = 0


def _has_video(page_id: str) -> bool:
    from backend.config import OUTPUT_DIR
    from backend.scheduler import _video_playable
    p = OUTPUT_DIR / f"{page_id}_video.mp4"
    return p.exists() and _video_playable(p)


def status(page_id: str) -> str:
    """只读状态，绝不触发 GPU。统一走 media_state 的单一判定。"""
    from backend import media_state
    return media_state.video_state(page_id)["state"]


def activity(page_id: str) -> str | None:
    """当前是否有该页的排队/运行任务（给 media_state 用）。

    补检任务运行中报 verifying，渲染任务报 running——状态必须对应真实工作。
    """
    with _lock:
        if _running == page_id:
            return "verifying" if _running_kind == "verify" else "running"
        if any(pid == page_id for _, _, pid, _ in _queue):
            return "queued"
    return None


def done_state(page_id: str) -> str | None:
    with _lock:
        return _done.get(page_id)


def done_reason(page_id: str) -> str:
    with _lock:
        return _done_reason.get(page_id, "")


def forget(page_id: str) -> None:
    """作废该页的内存终态（regen / 内容版本变化时用，F03）。

    同时推进任务身份代次：已在运行的旧 worker 完成时只清理自己的 running，
    不得再写入新版本的 `_done` 终态。
    """
    with _lock:
        _epoch[page_id] = _epoch.get(page_id, 0) + 1
        _done.pop(page_id, None)
        _done_reason.pop(page_id, None)
        _queue[:] = [t for t in _queue if t[2] != page_id]


def submit(page_id: str, priority: int = PRIORITY_AHEAD,
           allow_retry: bool = False) -> str:
    """把一个页面排进队列。已在队列/已就绪则原样返回当前状态。

    allow_retry：只有用户显式 POST 才为 True。失败页的自动预取不会因此
    反复烧 GPU；verification_required 只排补检，不重新渲染。
    """
    st = status(page_id)
    if st in ("ready", "unsupported", "running", "queued", "verifying"):
        return st
    # failed 只在显式请求时重试；自动预取保持失败状态，等用户点按钮（R06）。
    if st == "failed" and not allow_retry:
        return "failed"
    kind = "generate"
    if st == "verification_required":
        # 只有“来源已确认属于当前 revision、只缺质检/发布凭证”才补检；
        # 来源未知或旧版本必须重新生成，不能给旧片贴当前标签（B01）。
        from backend import media_state
        snap = media_state.video_state(page_id)
        if snap.get("reason_code") == "verification_required":
            kind = "verify"

    global _seq
    with _lock:
        # 去重必须在锁内：预取与 POST 同时到达时只能产生一个同页任务。
        if _running == page_id:
            return "verifying" if _running_kind == "verify" else "running"
        if any(pid == page_id for _, _, pid, _ in _queue):
            return "queued"
        if len(_queue) >= MAX_QUEUE:
            # 丢优先级最低、且入队最晚的那一个（预取任务可以牺牲）
            _queue.sort(key=lambda t: (t[0], t[1]))
            victim = _queue.pop()
            print(f"[prefetch] 队列已满，丢弃 {victim[2]}")
        _seq += 1
        _queue.append((priority, _seq, page_id, kind))
        _queue.sort(key=lambda t: (t[0], t[1]))
    _ensure_worker()
    return "queued"


def _ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker and _worker.is_alive():
            return
        _stop.clear()
        _worker = threading.Thread(target=_loop, name="video-prefetch",
                                   daemon=True)
        _worker.start()


def _loop() -> None:
    global _running, _running_kind, _worker
    while not _stop.is_set():
        with _lock:
            if not _queue:
                _running = None
                _running_kind = ""
                # F10：在锁内置空 worker 身份再退出。否则 submit 可能落在
                # “队列已空”与“线程真正结束”之间：_ensure_worker 看到旧线程
                # 仍 is_alive，不拉新线程，任务永远没人消费。
                _worker = None
                return
            _, _, page_id, kind = _queue.pop(0)
            _running = page_id
            _running_kind = kind
            run_epoch = _epoch.get(page_id, 0)
        t0 = time.time()
        reason_code = ""
        try:
            # 延迟导入：本模块被 scheduler 导入，顶层互相 import 会成环
            from backend.agents.retrieval import ContentCache
            content = ContentCache().get(page_id)
            if content is None:
                # 页面档案暂时缺失（识别中/降级）：是可恢复失败，不能记成
                # unsupported，否则一次时序问题会让这页永久不再生成（R06）。
                with _lock:
                    if _epoch.get(page_id, 0) == run_epoch:
                        _done[page_id] = "failed"
                        _done_reason[page_id] = "page_cache_missing"
                    _running = None
                    _running_kind = ""
                continue
            from backend.scheduler import Scheduler, _PAGE_VIDEO_INFLIGHT
            sched = Scheduler()
            if kind == "verify":
                # F04：补检必须只跑 QA，不能走完整生成（会白烧 GPU、扣预算）。
                # 与按需生成共用同页互斥。
                if page_id in _PAGE_VIDEO_INFLIGHT:
                    res = {"reason_code": "in_progress", "retryable": True}
                else:
                    _PAGE_VIDEO_INFLIGHT.add(page_id)
                    try:
                        res = asyncio.run(
                            sched._verify_existing_video(page_id, content))
                    finally:
                        _PAGE_VIDEO_INFLIGHT.discard(page_id)
            else:
                res = asyncio.run(sched.page_video(page_id))
            reason_code = str(res.get("reason_code") or "")
            # 先释放自身的 activity，再查 media_state；否则状态查询会把
            # “本 worker 还在跑”当成 running/verifying，成功也会被记成失败。
            with _lock:
                _running = None
                _running_kind = ""
            # 不按“有 video_path 就算 ready”推断：统一看 media_state。
            from backend import media_state
            st = media_state.video_state(page_id)["state"]
            if st == "ready":
                state = "ready"
            elif st == "failed":
                state = "failed"
            elif st == "unsupported":
                state = "unsupported"
                reason_code = reason_code or "budget_exhausted"
            elif reason_code in _TERMINAL_REASONS and not res.get("retryable"):
                # 不可恢复的降级（安全拦截/源图太小/预算耗尽）才算终态。
                state = "unsupported"
            else:
                # 缺文件、生成异常、检查未完成等：留给显式 POST 再试。
                state = "failed"
                reason_code = reason_code or "generation_failed"
            print(f"[prefetch] {page_id} -> {state} "
                  f"{time.time()-t0:.0f}s {res.get('reason') or ''}")
        except Exception as exc:                     # noqa: BLE001
            state = "failed"
            reason_code = "generation_error"
            print(f"[prefetch] {page_id} 失败（{time.time()-t0:.0f}s）：{exc}")
        with _lock:
            # 旧代次任务（regen 前启动）只释放执行槽，不得写新版本的终态。
            if _epoch.get(page_id, 0) == run_epoch:
                _done[page_id] = state
                _done_reason[page_id] = reason_code
            _running = None
            _running_kind = ""


def pending() -> list[str]:
    with _lock:
        return [pid for _, _, pid, _ in _queue] + (
            [_running] if _running else [])


def prefetch_after(page_id: str, ahead: int = 1) -> list[str]:
    """把同一本书的后续若干页排进队列（按 page_index 递增）。

    只在"当前页真正就绪或已排队"之后调用，避免一次翻页扇出一堆任务把 GPU 占死。
    """
    from backend.agents.retrieval import ContentCache

    cache = ContentCache()
    cur = cache.get(page_id)
    if cur is None or not getattr(cur, "book_id", ""):
        return []
    book = cur.book_id
    idx = int(getattr(cur, "page_index", 0) or 0)

    siblings = []
    for p in Path(cache.cache_dir).glob("*.json"):
        try:
            import json
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict):      # 缓存目录里混着非页面档案的 json
            continue
        if d.get("book_id") != book:
            continue
        try:
            idx_i = int(d.get("page_index", -1))
        except (TypeError, ValueError):
            continue
        if idx_i > idx and d.get("page_id"):
            siblings.append((idx_i, d["page_id"]))
    siblings.sort()
    out = []
    for _, pid in siblings[:ahead]:
        if pid:
            submit(pid, PRIORITY_AHEAD)
            out.append(pid)
    return out


def shutdown() -> None:
    _stop.set()
