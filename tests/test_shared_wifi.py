"""Single-IP venue regressions. Neither search, vision nor voice uses a live provider."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend import explore_routes as routes
from backend.agents.zhihu_search import _FALLBACK_INSPIRATIONS
from backend.explore_http import RequestBudget
from backend.explore_web import create_app

API = "/api/explore/"


class SharedNetworkLimits(unittest.TestCase):
    def test_personal_and_shared_limits_are_independent_and_expire(self):
        now = [100.]
        sessions = routes.Sessions(clock=lambda: now[0])
        self.addCleanup(sessions.close)
        budget = RequestBudget(clock=lambda: now[0])
        request = SimpleNamespace(method="POST", url=SimpleNamespace(path=API + "point"),
                                  client=SimpleNamespace(host="192.0.2.1"), headers={})

        def attempt(token):
            request.headers = {"authorization": "Bearer " + token}
            return budget.retry_after(request, sessions)

        first = sessions.create()
        for _ in range(60):
            self.assertEqual(attempt(first), 0)
        now[0] += 5
        request.url.path += "/stream"
        self.assertEqual(attempt(first), 55)
        self.assertEqual(sessions.entries[first].touched, 100.)
        sessions.release(first)
        # Switching session or endpoint cannot replenish the aggregate window.
        for _ in range(3):
            token = sessions.create()
            for _ in range(60):
                self.assertEqual(attempt(token), 0)
        fresh = sessions.create()
        self.assertEqual(attempt(fresh), 55)
        self.assertFalse(sessions.entries[fresh].request_windows["point"])
        request.client.host = "192.0.2.2"
        self.assertEqual(attempt(fresh), 0)
        request.client.host = "192.0.2.1"
        now[0] += 55
        self.assertEqual(attempt(fresh), 0)
        self.assertNotIn(fresh, repr(budget.windows))

    def test_invalid_credentials_do_not_create_private_buckets_or_consume_live_quota(self):
        sessions = routes.Sessions()
        self.addCleanup(sessions.close)
        budget = RequestBudget()
        request = SimpleNamespace(method="POST", url=SimpleNamespace(path=API + "image"),
                                  client=SimpleNamespace(host="192.0.2.1"), headers={})
        for i in range(61):
            request.headers = {"authorization": f"Bearer expired-{i}"}
            wait = budget.retry_after(request, sessions)
        self.assertGreater(wait, 0)
        self.assertEqual(len(budget.windows), 1)
        request.headers = {"authorization": "Bearer " + sessions.create()}
        self.assertEqual(budget.retry_after(request, sessions), 0)


class SharedWifiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.sessions = self.app.state.sessions
        self.addCleanup(self.sessions.close)
        transport = httpx.ASGITransport(app=self.app, client=("192.0.2.10", 4096))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=transport, base_url="http://venue"))

    async def visitors(self, count):
        responses = await asyncio.gather(*(self.client.post(API + "session") for _ in range(count)))
        self.assertTrue(all(r.status_code == 200 for r in responses))
        tokens = [r.json()["token"] for r in responses]
        self.assertEqual(len(set(tokens)), count)
        return [{"Authorization": "Bearer " + token} for token in tokens]

    async def test_fifty_returning_visitors_and_twenty_simultaneous_explorers(self):
        visitors = await self.visitors(50)
        active = peak = 0

        async def answer(session, point, previous, prior, run):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            try:
                await asyncio.sleep(.025)
                return {"status": "ok", "version": point.version, "selection": point.selection}
            finally:
                active -= 1

        with patch.object(routes, "resolve", side_effect=answer) as upstream:
            for n in range(1, 5):
                point = dict(version=n, selection=n, x=.5, y=.5, interaction="direct",
                             request_id=f"card-{n}", inspiration=_FALLBACK_INSPIRATIONS[0]["title"])
                results = await asyncio.gather(*(self.client.post(
                    API + "point/stream", json=point, headers=h) for h in visitors[:20]))
                self.assertTrue(all(r.status_code == 200 and "event: result" in r.text for r in results))
            self.assertEqual(upstream.await_count, 80)
            self.assertGreater(peak, 1)
        self.assertEqual(len(self.sessions.entries), 50)
        for h in visitors:
            self.assertEqual((await self.client.delete(API + "session", headers=h)).status_code, 204)
        self.assertFalse(self.sessions.entries)

    async def test_twenty_visitors_wait_for_voice_slots_without_increasing_provider_concurrency(self):
        visitors = await self.visitors(20)
        for h in visitors:
            session = self.sessions.lookup(h["Authorization"])
            session.version = session.selection = 1
            finished = asyncio.Event()
            finished.set()
            session.run = SimpleNamespace(terminal=finished, cancel=lambda: None,
                                          result=AsyncMock(return_value={"status": "ok", "text": "小树叶。"}))

        active = peak = 0

        async def provider(*args):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(.02)
                return b"audio" if len(args) == 1 else {"text": "你好"}
            finally:
                active -= 1

        with patch.object(routes, "remote_asr_enabled", return_value=True), \
                patch.object(routes, "transcribe_bailian_asr", side_effect=provider), \
                patch.object(routes, "remote_speech_enabled", return_value=True), \
                patch.object(routes, "speech_provider", return_value="loopback"), \
                patch.object(routes, "fetch_remote_speech", side_effect=provider):
            for path, params in (("asr", {"files": {"audio": ("q.wav", b"audio", "audio/wav")}}),
                                 ("speech", {"json": {"version": 1, "selection": 1}})):
                peak = 0
                results = await asyncio.gather(*(self.client.post(API + path, headers=h, **params)
                                                 for h in visitors))
                self.assertTrue(all(r.status_code == 200 for r in results), path)
                self.assertEqual(peak, 4)

    async def test_stop_cancels_a_queued_voice_request_before_provider_call(self):
        h, = await self.visitors(1)
        session = self.sessions.lookup(h["Authorization"])
        session.version = 1
        gate = self.app.state.remote_asr = asyncio.Semaphore(0)
        with patch.object(routes, "remote_asr_enabled", return_value=True), \
                patch.object(routes, "transcribe_bailian_asr") as provider:
            req = asyncio.create_task(self.client.post(API + "asr", headers=h,
                                       files={"audio": ("q.wav", b"audio", "audio/wav")}))
            try:
                async with asyncio.timeout(3):
                    while session.asr_task is None:
                        await asyncio.sleep(.005)
                stopped = await self.client.post(API + "stop", headers=h, json={"version": 1, "selection": 1})
                self.assertEqual(stopped.status_code, 200)
                self.assertEqual((await asyncio.wait_for(req, 2)).status_code, 409)
                self.assertIsNone(session.asr_task)
                provider.assert_not_awaited()
                self.assertTrue(gate.locked())
            finally:
                gate.release()
                await asyncio.gather(req, return_exceptions=True)
