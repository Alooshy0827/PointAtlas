"""Bound provider work per web worker, independently of the HTTP request budget."""
import asyncio
from contextlib import asynccontextmanager
import os
import time

from fastapi import HTTPException


def voice_concurrency(name: str) -> int:
    try:
        value = int(os.getenv(name, "4"))
    except ValueError:
        return 4
    return value if 1 <= value <= 16 else 4


class SpeechSlots:
    """A first clip gets a head start over prefetches, never unlimited priority."""

    def __init__(self, capacity: int, *, max_waiting=64, timeout=20, clock=time.monotonic):
        self.capacity = capacity
        self.max_waiting = max_waiting
        self.timeout = timeout
        self.clock = clock
        self.active = 0
        self.waiting: dict[asyncio.Future, float] = {}

    def locked(self):
        return self.active >= self.capacity

    def _release(self):
        while self.waiting:
            # The queue is small and bounded. Dict order preserves FIFO on ties.
            ticket = min(self.waiting, key=self.waiting.get)
            del self.waiting[ticket]
            if not ticket.cancelled():
                ticket.set_result(None)
                return
        self.active -= 1

    async def _acquire(self, continuation: bool):
        if not self.locked():
            self.active += 1
            return
        if len(self.waiting) >= self.max_waiting:
            raise TimeoutError
        ticket = asyncio.get_running_loop().create_future()
        # Automatic playback waits six seconds for the first clip. A continuation
        # outranks any new arrival once it has waited five seconds.
        self.waiting[ticket] = self.clock() + (5 if continuation else 0)
        try:
            async with asyncio.timeout(self.timeout):
                await ticket
        except BaseException:
            self.waiting.pop(ticket, None)
            if ticket.done() and not ticket.cancelled():
                # Cancellation raced with the hand-off, before this task resumed.
                self._release()
            raise

    @asynccontextmanager
    async def slot(self, *, continuation=False):
        try:
            await self._acquire(continuation)
        except TimeoutError:
            raise HTTPException(429, "朗读正在忙，稍等一下再试吧。", headers={"Retry-After": "2"}) from None
        try:
            yield
        finally:
            self._release()
