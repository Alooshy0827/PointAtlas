"""Offline regressions for a single worker serving a room of browsers."""
import asyncio
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from backend import explore_routes as routes
from backend.agents import point_vision
from backend.explore_http import RequestBudget
from backend.explore_timing import local_inference
from backend.explore_web import RequestLimits, create_app


class CapacityTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, clear=True))
        self.now = 1000
        self.pool = routes.Sessions(clock=lambda: self.now)
        self.addCleanup(self.pool.close)

    def test_settings_and_invalid_values(self):
        for value, expected in (
            ("3", (3, 3, 3, 3, 3, 3)),
            ("bad", (128, 7, 24, 6, 3, 6)),
            ("0", (128, 7, 24, 6, 3, 6)),
            ("257", (128, 7, 24, 6, 3, 6)),
        ):
            settings = {"POINTATLAS_" + k: value for k in (
                "SESSION_LIMIT", "POINT_WAIT_SECONDS", "UPLOAD_SLOTS", "UPLOAD_WAIT_SECONDS",
                "DECODERS", "POINT_IP_FACTOR")}
            with self.subTest(value=value), patch.dict(os.environ, settings):
                app = create_app()
                pool = app.state.sessions
                limits = RequestLimits(app)
                self.assertEqual((pool.limit, pool.point_queue.timeout, limits.uploads._value,
                                  limits.upload_wait, app.state.decoders._value,
                                  RequestBudget().point_ip_factor), expected)

    def assert_full(self):
        with self.assertRaises(HTTPException) as caught:
            self.pool.create()
        self.assertEqual(caught.exception.status_code, 429)
        self.assertIn("Retry-After", caught.exception.headers)

    def test_full_room_protects_recent_users_then_recycles_least_recently_used(self):
        tokens = [self.pool.create() for _ in range(128)]
        self.now += 119
        self.assert_full()
        self.pool.lookup("Bearer " + tokens[0])
        self.now += 1
        victim = self.pool.entries[tokens[37]]
        victim.touched -= 1
        self.pool.lookup("Bearer " + tokens[37], touch=False)
        replacement = self.pool.create()
        self.assertTrue(victim.closed)
        self.assertEqual(set(self.pool.entries), set(tokens) - {tokens[37]} | {replacement})
        with self.assertRaises(HTTPException) as caught:
            self.pool.lookup("Bearer " + tokens[37])
        self.assertEqual(caught.exception.status_code, 401)

    async def test_inflight_and_detached_work_protected_per_session(self):
        self.pool.limit = 3
        a, b, c = [self.pool.entries[self.pool.create()] for _ in range(3)]
        release = asyncio.Event()
        task = asyncio.create_task(release.wait())
        a.track(task)
        self.now += 150
        try:
            with b.hold():
                self.pool.create()
                self.assertTrue(c.closed)
                self.assert_full()
                self.assertFalse(a.closed or b.closed)
            self.pool.create()
            self.assertTrue(b.closed)
            self.assertFalse(a.closed)
        finally:
            release.set()
            await task
        self.pool.create()
        self.assertTrue(a.closed)

    async def test_waiting_upload_pins_session_and_cancellation_unpins_it(self):
        self.pool.limit = 1
        token = self.pool.create()
        session = self.pool.entries[token]
        app = create_app()
        app.state.sessions = self.pool
        limits = RequestLimits(app)
        limits.uploads = asyncio.Semaphore(0)
        scope = {"type": "http", "app": app, "method": "POST", "path": "/api/explore/image",
                 "headers": [(b"authorization", b"Bearer " + token.encode())]}
        task = asyncio.create_task(limits(scope, AsyncMock(), AsyncMock()))
        try:
            await asyncio.sleep(0)
            self.assertEqual(session.active_requests, 1)
            self.now += 125
            self.assert_full()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(session.active_requests, 0)
        self.pool.create()
        self.assertTrue(session.closed)

    async def test_scene_previews_do_not_jump_ahead_of_foreground_work(self):
        sessions = [self.pool.entries[self.pool.create()] for _ in range(12)]
        frames = [routes.Frame(b"photo", 30, 30, bytes([i])) for i in range(len(sessions))]
        calls = []
        first_started, finish_first = asyncio.Event(), asyncio.Event()

        async def scene(frame):
            async with local_inference():
                calls.append(frame.digest)
                first_started.set()
                await finish_first.wait()
                frame.native_cache.scene_ready = True

        with patch.object(point_vision, "available", return_value=True), \
                patch.object(routes, "analyze_frame_scene", side_effect=scene):
            for session, frame in zip(sessions, frames):
                session.switch_subject(1, frame)
            try:
                await asyncio.wait_for(first_started.wait(), 1)
                await asyncio.sleep(0)
                self.assertEqual(sum(not s.scene_task.done() for s in sessions), 1)
            finally:
                finish_first.set()
                await asyncio.gather(*(s.scene_task for s in sessions))
            target = sessions[-1]
            run = AsyncMock()
            for _ in range(2):
                async with target.detail_turn(target.frame, run):
                    self.assertTrue(target.frame.native_cache.scene_ready)
            self.assertEqual(calls, [frames[0].digest, frames[-1].digest])
            self.assertFalse(target.local_flows.locked())

    async def test_queued_detail_cancels_cleanly_and_cloud_does_not_wait(self):
        session = self.pool.entries[self.pool.create()]
        frame = routes.Frame(b"photo", 30, 30, b"x")
        run = AsyncMock()
        queued = asyncio.Event()

        async def stage(event, data):
            if data["stage"] == "vision_queue":
                queued.set()

        async def read():
            async with session.detail_turn(frame, run):
                return frame

        run.progress.side_effect = stage
        with patch.object(point_vision, "available", return_value=True), \
                patch.object(routes, "analyze_frame_scene", new_callable=AsyncMock) as warm:
            async with session.local_flows, session.local_flows:
                session.switch_subject(1, frame)
                await session.scene_task
                task = asyncio.create_task(read())
                await asyncio.wait_for(queued.wait(), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                warm.assert_not_called()
                with patch.object(point_vision, "point_name_provider", return_value="qwen"):
                    session.switch_subject(2, frame)
                self.assertIs(await asyncio.wait_for(read(), 1), frame)
            async with asyncio.timeout(1):
                async with session.local_flows, session.local_flows:
                    self.assertTrue(session.local_flows.locked())
