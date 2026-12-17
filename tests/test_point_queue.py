"""Offline selection admission and cancellation through the public API."""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

import httpx

from backend import explore_routes as routes
from backend.agents.zhihu_search import _FALLBACK_INSPIRATIONS
from backend.explore_web import create_app


API = "/api/explore/"


class PointCapacityTests(unittest.TestCase):
    def test_point_capacity_bounds_and_defaults(self):
        for running, waiting, expected in [("40", "160", (40, 160)), ("bad", "161", (24, 32)),
                                           ("41", "0", (24, 32)), ("2", "5", (2, 5))]:
            with patch.dict(os.environ, POINTATLAS_POINT_CONCURRENCY=running,
                            POINTATLAS_POINT_BACKLOG=waiting, clear=True):
                sessions = routes.Sessions()
                self.addCleanup(sessions.close)
                queue = sessions.point_queue
                self.assertEqual((queue.limit, queue.backlog), expected)
                self.assertEqual(queue.timeout, 7)


def card(key, version=1, selection=1):
    return dict(version=version, selection=selection, request_id=key, x=.5, y=.5,
                inspiration=_FALLBACK_INSPIRATIONS[version - 1]["title"], interaction="direct")


class PointQueueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.sessions = self.app.state.sessions
        self.queue = self.sessions.point_queue = routes.PointQueue(limit=1, backlog=2)
        self.tokens = [self.sessions.create() for _ in range(4)]
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://local"))
        self.requests = []
        self.calls = []
        self.release = asyncio.Event()

        async def resolve(session, point, *args):
            self.calls.append(point.request_id)
            if point.request_id == "held":
                await self.release.wait()
            return {"status": "ok", "selection": point.selection, "version": point.version}

        self.enterContext(patch.object(routes, "resolve", side_effect=resolve))

    async def asyncTearDown(self):
        self.release.set()
        self.sessions.close()
        await asyncio.wait_for(asyncio.gather(*self.requests, return_exceptions=True), 3)
        self.assertEqual(self.queue.running, 0)
        self.assertFalse(self.queue.waiting)

    def session(self, i):
        return self.sessions.entries[self.tokens[i]]

    def post(self, i, body, path="point"):
        return self.client.post(API + path, headers={"Authorization": "Bearer " + self.tokens[i]}, json=body)

    def start(self, *args):
        task = asyncio.create_task(self.post(*args))
        self.requests.append(task)
        return task

    async def until(self, ready):
        async with asyncio.timeout(2):
            while not ready():
                await asyncio.sleep(.001)

    async def hold(self):
        held = self.start(0, card("held"))
        await self.until(lambda: "held" in self.calls)
        return held

    async def test_fifo_retries_share_one_slot_and_full_rejection_preserves_session(self):
        prior = card("prior")
        self.assertEqual((await self.post(3, prior)).status_code, 200)
        await self.hold()
        first = self.start(1, card("first"), "point/stream")
        await self.until(lambda: self.session(1).waiting_point)
        duplicate = self.start(1, card("first"))
        await self.until(lambda: self.session(1).waiting_point.readers == 2)
        second = self.start(2, card("second"))
        await self.until(lambda: len(self.queue.waiting) == 2)
        rejected = await self.post(3, card("new", 2), "point/stream")
        self.assertEqual(rejected.status_code, 429)
        self.assertGreater(int(rejected.headers["retry-after"]), 0)
        self.assertEqual(self.session(3).inspiration.title, prior["inspiration"])
        self.assertEqual((await self.post(3, prior)).status_code, 200)
        self.assertEqual(self.calls, ["prior", "held"])
        self.release.set()
        stream, retry, last = await asyncio.wait_for(asyncio.gather(first, duplicate, second), 3)
        self.assertEqual(self.calls, ["prior", "held", "first", "second"])
        self.assertIn("event: result", stream.text)
        self.assertEqual(stream.headers["X-PointAtlas-Trace"], retry.headers["X-PointAtlas-Trace"])
        self.assertEqual(last.status_code, 200)

    async def test_queued_run_keeps_deadline_from_first_admission(self):
        await self.hold()
        queued = self.start(1, card("waiting"))
        await self.until(lambda: self.session(1).waiting_point)
        deadline = self.session(1).waiting_point.point_deadline
        self.release.set()
        self.assertEqual((await queued).status_code, 200)
        self.assertEqual(self.session(1).run.deadline, deadline)

    async def test_timeout_is_http_429_before_sse_and_keeps_old_operation(self):
        prior = card("prior")
        await self.post(1, prior)
        await self.hold()
        self.queue.timeout = .03
        for path in ("point", "point/stream"):
            response = await self.post(1, card("later", 2), path)
            self.assertEqual(response.status_code, 429)
            self.assertIn("retry-after", response.headers)
            self.assertEqual(self.session(1).operation.request_id, "prior")
            self.assertFalse(self.queue.waiting)
        self.assertEqual(self.calls, ["prior", "held"])

    async def test_newer_selection_stop_release_and_stale_request(self):
        held = await self.hold()
        old = self.start(1, card("old"))
        await self.until(lambda: self.session(1).waiting_point)
        new = self.start(1, card("new", selection=2))
        self.assertEqual((await old).status_code, 409)
        self.assertEqual((await self.post(1, card("late"))).status_code, 409)
        self.assertEqual((await self.post(1, {"version": 1, "selection": 3}, "stop")).status_code, 200)
        self.assertEqual((await new).status_code, 409)
        dropped = self.start(2, card("released"))
        await self.until(lambda: self.session(2).waiting_point)
        self.sessions.release(self.tokens[2])
        self.assertEqual((await dropped).status_code, 409)
        self.assertFalse(self.queue.waiting)
        next_one = self.start(3, card("next"))
        await self.until(lambda: self.session(3).waiting_point)
        self.assertEqual((await self.post(0, {"version": 1, "selection": 2}, "stop")).status_code, 200)
        self.assertEqual((await held).status_code, 409)
        self.assertEqual((await next_one).status_code, 200)
        self.assertEqual(self.calls, ["held", "next"])

    async def test_stop_from_old_card_does_not_cancel_the_new_waiting_card(self):
        await self.post(1, card("prior"))
        await self.hold()
        queued = self.start(1, card("new", version=2), "point/stream")
        await self.until(lambda: self.session(1).waiting_point)
        for version, selection in ((1, 3), (2, 1)):
            result = await self.post(1, {"version": version, "selection": selection}, "stop")
            self.assertEqual(result.status_code, 409)
            self.assertFalse(queued.done())
        self.assertEqual((await self.post(1, {"version": 2, "selection": 2}, "stop")).status_code, 200)
        self.assertEqual((await queued).status_code, 409)
        self.assertEqual(self.session(1).operation.request_id, "prior")
        self.assertFalse(self.queue.waiting)
        self.assertEqual(self.calls, ["prior", "held"])

    async def test_reset_drops_queued_selection_before_it_can_restore_memory(self):
        await self.hold()
        waiting = self.start(1, card("obsolete"))
        await self.until(lambda: self.session(1).waiting_point)
        self.assertEqual((await self.post(1, {"reset": True}, "memory")).status_code, 200)
        self.assertEqual((await waiting).status_code, 409)
        self.assertFalse(self.queue.waiting)
        self.assertEqual(self.calls, ["held"])

    async def test_cancelled_worker_keeps_slot_until_provider_cleanup_completes(self):
        cleanup = asyncio.Event()
        original = routes.resolve

        async def resolve(session, point, *args):
            if point.request_id == "held":
                self.calls.append("held")
                try:
                    await asyncio.Future()
                finally:
                    cleanup.set()
                    await self.release.wait()
            return await original(session, point, *args)

        with patch.object(routes, "resolve", side_effect=resolve):
            held = await self.hold()
            waiting = self.start(1, card("waiting"))
            await self.until(lambda: self.session(1).waiting_point)
            self.sessions.release(self.tokens[0])
            await asyncio.wait_for(cleanup.wait(), 2)
            self.assertEqual((await held).status_code, 409)
            self.assertEqual(self.queue.running, 1)
            self.assertEqual(self.calls, ["held"])
            self.release.set()
            self.assertEqual((await waiting).status_code, 200)
            self.assertEqual(self.calls, ["held", "waiting"])

    async def test_disconnect_while_waiting_frees_slot_before_response_headers(self):
        await self.hold()
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": json.dumps(card("gone")).encode()})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "method": "POST", "path": API + "point/stream", "query_string": b"",
                 "headers": [(b"content-type", b"application/json"),
                             (b"authorization", ("Bearer " + self.tokens[1]).encode())]}
        task = asyncio.create_task(self.app(scope, incoming.get, outgoing.put))
        self.requests.append(task)
        await self.until(lambda: self.session(1).waiting_point)
        self.assertTrue(outgoing.empty())
        incoming.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        self.assertFalse(self.queue.waiting)
        self.assertIsNone(self.session(1).waiting_point)
        self.assertEqual(self.calls, ["held"])
