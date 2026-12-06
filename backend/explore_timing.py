"""Per-selection measurements and admission to the single local inference slot."""
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
import json
import logging
import secrets
from time import perf_counter


LOG = logging.getLogger("uvicorn.error.pointatlas.timing")
_current = ContextVar("explore_timing", default=None)


class PointTiming:
    def __init__(self, local_slot, progress):
        self.trace = secrets.token_hex(8)
        self.local_slot = local_slot
        self.progress = progress
        self.started = perf_counter()
        self.milestones = {}
        self.stages = {}

    def mark(self, event):
        if event in ("recognized", "matched") and event not in self.milestones:
            self.milestones[event] = round((perf_counter() - self.started) * 1000, 1)

    def report(self, task, interrupted):
        status = "cancelled"
        if not interrupted and not task.cancelled():
            status = "error" if task.exception() else task.result()["status"]
        # Only server-generated IDs, bounded service statuses and numbers are logged.
        report = {"trace": self.trace, "status": status,
                  "elapsed_ms": round((perf_counter() - self.started) * 1000, 1),
                  "first_ms": self.milestones,
                  "stages": {name: {"calls": count, "ms": round(seconds * 1000, 1)}
                             for name, (count, seconds) in self.stages.items()}}
        LOG.info("point_timing %s", json.dumps(report, separators=(",", ":")))

    @contextmanager
    def activate(self):
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)


@contextmanager
def timed(stage):
    current = _current.get()
    if current is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        calls, seconds = current.stages.get(stage, (0, 0.0))
        current.stages[stage] = (calls + 1, seconds + perf_counter() - started)


@asynccontextmanager
async def local_inference():
    current = _current.get()
    if current is None:
        yield
        return
    waiting = current.local_slot.locked()
    if waiting:
        await current.progress("stage", {"stage": "vision_queue"})
    with timed("local_wait"):
        await current.local_slot.acquire()
    try:
        if waiting:
            await current.progress("stage", {"stage": "vision"})
        with timed("local_inference"):
            yield
    finally:
        current.local_slot.release()
