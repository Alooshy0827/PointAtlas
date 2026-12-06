"""云端模型费用账本与并发限流。

本地模型不计入账本。这里为可选的
DeepSeek Flash / 豆包文生图 / Seedance 预留统一护栏：

- 费用先 `reserve()` 再调用，成功后 `commit()`，失败 `release()`；
- 账本落 JSON，进程重启后仍知道已花多少；
- 并发默认 3，硬上限 20；
- 不做真实 HTTP 调用，只做预算/并发；适配器在 providers.py。

env:
    ARK_BUDGET_CNY=500
    ARK_CONCURRENCY=3
    ARK_BUDGET_PATH=data/api_budget.json
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "data" / "api_budget.json"
BUDGET_CNY = float(os.getenv("ARK_BUDGET_CNY", "500"))
CONCURRENCY = min(20, max(1, int(os.getenv("ARK_CONCURRENCY", "3"))))


class BudgetExceeded(RuntimeError):
    pass


class BudgetLedger:
    def __init__(self, path: str | Path | None = None,
                 budget_cny: float | None = None):
        self.path = Path(path or os.getenv("ARK_BUDGET_PATH",
                                           str(DEFAULT_PATH)))
        self.budget = float(budget_cny if budget_cny is not None
                            else BUDGET_CNY)
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    def snapshot(self) -> dict:
        with self._lock:
            data = self._read()
            spent = float(data.get("spent_cny") or 0)
            reserved = float(data.get("reserved_cny") or 0)
            return {"budget_cny": self.budget, "spent_cny": round(spent, 4),
                    "reserved_cny": round(reserved, 4),
                    "remaining_cny": round(self.budget - spent - reserved, 4),
                    "calls": int(data.get("calls") or 0)}

    def reserve(self, cost_cny: float, note: str = "") -> str:
        cost = max(0.0, float(cost_cny))
        with self._lock:
            data = self._read()
            spent = float(data.get("spent_cny") or 0)
            reserved = float(data.get("reserved_cny") or 0)
            if spent + reserved + cost > self.budget + 1e-9:
                raise BudgetExceeded(
                    f"预算不足：已花 {spent:.2f} + 预留 {reserved:.2f} + "
                    f"本次 {cost:.2f} > {self.budget:.2f} 元")
            rid = f"r{int(time.time()*1000)}_{len(str(data.get('calls') or 0))}"
            data["reserved_cny"] = round(reserved + cost, 6)
            data.setdefault("reservations", []).append({
                "id": rid, "cost_cny": cost, "note": str(note)[:160],
                "ts": time.time()})
            self._write(data)
            return rid

    def commit(self, reservation_id: str, actual_cny: float | None = None):
        with self._lock:
            data = self._read()
            items = data.get("reservations") or []
            item = next((x for x in items if x.get("id") == reservation_id),
                        None)
            if item is None:
                return
            cost = float(item.get("cost_cny") or 0)
            actual = cost if actual_cny is None else max(0.0, float(actual_cny))
            data["reserved_cny"] = round(max(
                0.0, float(data.get("reserved_cny") or 0) - cost), 6)
            data["spent_cny"] = round(
                float(data.get("spent_cny") or 0) + actual, 6)
            data["calls"] = int(data.get("calls") or 0) + 1
            data["reservations"] = [x for x in items
                                    if x.get("id") != reservation_id]
            self._write(data)

    def release(self, reservation_id: str):
        with self._lock:
            data = self._read()
            items = data.get("reservations") or []
            item = next((x for x in items if x.get("id") == reservation_id),
                        None)
            if item is None:
                return
            data["reserved_cny"] = round(max(
                0.0, float(data.get("reserved_cny") or 0)
                - float(item.get("cost_cny") or 0)), 6)
            data["reservations"] = [x for x in items
                                    if x.get("id") != reservation_id]
            self._write(data)


class ProviderLimiter:
    """同步/异步两套信号量，避免线程与协程混用时死锁。"""

    def __init__(self, concurrency: int | None = None):
        import asyncio
        self.limit = min(20, max(1, int(concurrency or CONCURRENCY)))
        self._sync = threading.Semaphore(self.limit)
        self._async = asyncio.Semaphore(self.limit)

    @contextmanager
    def slot(self):
        self._sync.acquire()
        try:
            yield
        finally:
            self._sync.release()

    @asynccontextmanager
    async def async_slot(self):
        await self._async.acquire()
        try:
            yield
        finally:
            self._async.release()


LEDGER = BudgetLedger()
LIMITER = ProviderLimiter()

# 粗略单价（人民币/次），仅用于预扣；真实账单以官方为准。
COST_TABLE = {
    "chat": float(os.getenv("ARK_COST_CHAT", "0.002")),
    "image": float(os.getenv("ARK_COST_IMAGE", "0.20")),
    "video_5s": float(os.getenv("ARK_COST_VIDEO", "0.80")),
}


def estimate(kind: str, units: int = 1) -> float:
    return round(float(COST_TABLE.get(kind, 0.0)) * max(1, int(units)), 4)
