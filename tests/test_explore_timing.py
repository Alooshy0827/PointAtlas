"""Local inference admission, cancellation and per-selection measurements."""
import asyncio
import unittest
from unittest.mock import AsyncMock

from backend.explore_timing import PointTiming, local_inference, timed


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_local_model_work_occupies_slot(self):
        slot = asyncio.Semaphore(1)
        wait_started, release_first, first_search, second_inferred = (asyncio.Event() for _ in range(4))

        async def progress(event, data):
            if data["stage"] == "vision_queue":
                wait_started.set()

        first = PointTiming(slot, AsyncMock())
        second = PointTiming(slot, AsyncMock(side_effect=progress))

        async def visit(trace):
            with trace.activate():
                async with local_inference():
                    if trace is first:
                        await release_first.wait()
                    else:
                        second_inferred.set()
                if trace is first:
                    with timed("search"):
                        first_search.set()
                        await second_inferred.wait()

        async with asyncio.timeout(3):
            a = asyncio.create_task(visit(first))
            b = asyncio.create_task(visit(second))
            await wait_started.wait()
            self.assertFalse(second_inferred.is_set())
            release_first.set()
            await first_search.wait()
            await asyncio.gather(a, b)
        self.assertEqual([call.args[1]["stage"] for call in second.progress.await_args_list],
                         ["vision_queue", "vision"])
        self.assertEqual(set(first.stages), {"local_wait", "local_inference", "search"})
        self.assertEqual(set(second.stages), {"local_wait", "local_inference"})
        self.assertNotEqual(first.trace, second.trace)

    async def test_cancelling_a_waiter_does_not_consume_an_inference(self):
        slot, waiting = asyncio.Semaphore(1), asyncio.Event()

        async def progress(event, data):
            waiting.set()

        trace = PointTiming(slot, progress)

        async def visit():
            with trace.activate():
                async with local_inference():
                    self.fail("cancelled request reached the model")

        async with asyncio.timeout(3):
            async with slot:
                task = asyncio.create_task(visit())
                await waiting.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(slot.locked())
            async with slot:
                self.assertEqual(set(trace.stages), {"local_wait"})
