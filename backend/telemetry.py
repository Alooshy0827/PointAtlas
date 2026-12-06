"""C08：延迟事件记录（开发侧可核验，不冒充官方“用户听到”口径）。

每条事件一行 JSONL，字段只含技术信息：事件名、阶段耗时、语言、turn_id、
成功/失败原因；不写儿童 ASR 原文、不写音频内容。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from backend.config import OUTPUT_DIR

_LOCK = threading.Lock()
_DIR = OUTPUT_DIR / "telemetry"


def _path(session_id: str) -> Path:
    safe = "".join(ch for ch in str(session_id or "default")
                   if ch.isalnum() or ch in "_-")[:48] or "default"
    return _DIR / f"{safe}.jsonl"


def record(session_id: str, event: str, **fields) -> None:
    try:
        _DIR.mkdir(parents=True, exist_ok=True)
        row = {"t": time.time(), "event": event, **fields}
        with _LOCK, open(_path(session_id), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[telemetry] 写入失败（不阻断）：{exc}")


def stats(session_id: str) -> dict:
    rows = []
    try:
        with open(_path(session_id), "r", encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return {"session_id": session_id, "events": 0, "first_audio_ms": {},
                "note": "没有事件记录"}
    first = [int(r["latency_ms"]) for r in rows
             if r.get("event") == "client_audio_first_sample"
             and isinstance(r.get("latency_ms"), (int, float))]
    first.sort()

    def pct(p):
        if not first:
            return None
        return first[min(len(first) - 1, int(len(first) * p))]

    return {"session_id": session_id, "events": len(rows),
            "first_audio_samples": len(first),
            "first_audio_p50_ms": pct(0.5),
            "first_audio_p95_ms": pct(0.95),
            "first_audio_le_2s": sum(1 for x in first if x <= 2000),
            "note": "client_audio_first_sample 为浏览器 playing 事件，"
                    "官方口径以用户实际听到为准，需回环录音核验"}
