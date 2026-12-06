"""投影端实时状态：一个进程内的小黑板，供网页端跟随。

为什么需要：
  `frontend/index.html` 原本是独立摄像头 Demo：它自己 POST /api/page、自己
  拿 page_id，和投影端各识别各的，页面/状态自然对不上。这里只保存投影端
  **已经确定**的当前状态（状态名、page_id、页内容），网页端只读跟随，不再
  重复识别。

边界：
  - 只存运行期状态，不落盘；进程重启即消失；
  - 不存儿童语音/问题原文；
  - 内容限长，避免一页异常数据把调试台撑爆；
  - 超过 `STALE_S` 没更新就标记 stale，网页端自动退回本地识别。
"""
from __future__ import annotations

import json
import threading
import time

STALE_S = 8.0
_MAX_CONTENT = 160_000

_lock = threading.Lock()
_seq = 0
_state: dict = {}


def _clean_content(value) -> dict:
    if not isinstance(value, dict):
        return {}
    try:
        raw = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return {}
    if len(raw) > _MAX_CONTENT:
        return {}
    return value


def publish(payload: dict) -> dict:
    """投影端调用：写当前状态。返回写入后的快照（失败不抛）。"""
    global _seq, _state
    if not isinstance(payload, dict):
        return snapshot()
    state = str(payload.get("state") or "")[:32]
    page_id = str(payload.get("page_id") or "")[:80]
    book_id = str(payload.get("book_id") or "")[:80]
    title = str(payload.get("title") or "")[:160]
    content = _clean_content(payload.get("content"))
    now = time.time()
    with _lock:
        _seq += 1
        _state = {
            "seq": _seq,
            "state": state,
            "page_id": page_id,
            "book_id": book_id,
            "title": title,
            "content": content,
            "updated_at": now,
            "updated_iso": time.strftime("%Y-%m-%dT%H:%M:%S",
                                         time.localtime(now)),
        }
        return dict(_state)


def snapshot() -> dict:
    """网页端调用：返回当前黑板 + 是否过期。"""
    with _lock:
        cur = dict(_state) if _state else None
    if not cur:
        return {"ok": True, "seq": 0, "stale": True, "age_s": None,
                "live": None}
    age = max(0.0, time.time() - float(cur.get("updated_at") or 0))
    return {
        "ok": True,
        "seq": cur.get("seq", 0),
        "stale": age > STALE_S,
        "age_s": round(age, 1),
        "live": cur,
    }


def clear() -> None:
    global _state
    with _lock:
        _state = {}


def stats() -> dict:
    with _lock:
        return {"seq": _seq, "has_state": bool(_state),
                "page_id": (_state or {}).get("page_id", "")}
