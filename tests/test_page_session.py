"""Page refresh races with production request limits and no external services."""
import asyncio
import unittest
from collections import deque

import httpx

from backend.explore_routes import Sessions
from backend.explore_web import create_app


def page(n):
    return f"{n:064x}"


class PageSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0
        app = create_app()
        self.pool = app.state.sessions = Sessions(clock=lambda: self.now)
        self.addCleanup(self.pool.close)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/explore/"))

    async def begin(self, n, previous=None):
        body = {"page_key": page(n)}
        if previous is not None:
            body["resume_key"] = page(previous)
        return await self.client.post("session", json=body)

    async def leave(self, **body):
        res = await self.client.post("session/release", json=body)
        self.assertEqual(res.status_code, 204)

    async def claim(self, token):
        response = await self.client.get("memory", headers={"Authorization": "Bearer " + token})
        self.assertEqual(response.status_code, 200)
        return self.pool.entries[token]

    async def test_disconnect_before_body_does_not_dispatch_or_raise_server_error(self):
        app = create_app()
        self.addCleanup(app.state.sessions.close)
        status = []

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])

        await app(dict(type="http", http_version="1.1", method="POST", path="/api/explore/session",
                       query_string=b"", headers=[], client=("127.0.0.1", 9),
                       server=("127.0.0.1", 1), scheme="http"), receive, send)
        self.assertEqual(status, [499])
        self.assertFalse(app.state.sessions.entries)

    async def test_interrupted_open_release_does_not_need_bearer(self):
        self.pool.limit = 1
        for i in range(6):
            created = await self.begin(i)
            self.assertEqual(created.status_code, 200)
            await self.leave(page_key=page(i))
            self.assertFalse(self.pool.entries)
            self.assertFalse(self.pool.reloads)
        current = (await self.begin(7)).json()["token"]
        await self.claim(current)
        await self.leave(token=created.json()["token"])
        await self.leave(page_key=page(7))
        self.assertEqual(list(self.pool.entries), [current])

    async def test_interrupted_open_can_supersede_a_lost_beacon_at_capacity(self):
        self.pool.limit = 1
        first = (await self.begin(1)).json()["token"]
        second = (await self.begin(2, 1)).json()
        self.assertNotEqual(first, second["token"])
        self.assertFalse(second["resumed"])  # No prior authenticated quota to carry.
        await self.leave(page_key=page(1))
        await self.leave(token=first)
        self.assertEqual(list(self.pool.entries), [second["token"]])
        self.assertFalse(self.pool.reloads)

    async def test_lost_beacon_short_deadline_only_for_unclaimed_pages(self):
        self.pool.limit = 3
        legacy = (await self.client.post("session")).json()["token"]
        active = (await self.begin(1)).json()["token"]
        await self.claim(active)
        missing = (await self.begin(2)).json()["token"]
        self.now = 29
        self.assertEqual((await self.begin(3)).status_code, 429)
        self.now = 30
        self.assertEqual((await self.begin(4)).status_code, 200)
        self.assertNotIn(missing, self.pool.entries)
        self.now = 1199
        self.pool.expire()
        self.assertEqual(set(self.pool.entries), {active, legacy})
        self.now = 1200
        self.pool.expire()
        self.assertFalse(self.pool.entries)

    async def test_reload_retires_old_generation_once_even_before_beacon_at_capacity(self):
        self.pool.limit = 2
        other = (await self.begin(1)).json()["token"]
        old = (await self.begin(2)).json()["token"]
        prior = await self.claim(old)
        prior.detail = {"label": "猫咪"}
        prior.version = 42
        prior.memory.record_turn(detail="猫咪", text="猫咪在晒太阳。")
        prior.request_windows["point"] = deque([1.0])
        task = asyncio.create_task(asyncio.sleep(60))
        prior.topic_tasks["topic"] = task
        res = (await self.begin(3, 2)).json()
        new = res["token"]
        self.assertTrue(res["resumed"])
        self.assertNotEqual(new, old)
        self.assertTrue(prior.closed)
        self.assertTrue(task.cancelled())
        self.assertEqual((await self.client.get("memory", headers={"Authorization": "Bearer "+old})).status_code, 401)
        await self.leave(token=old)
        await self.leave(page_key=page(2))
        self.assertEqual(set(self.pool.entries), {new, other})
        current = await self.claim(new)
        self.assertEqual(current.version, 0)
        self.assertIsNone(current.detail)
        self.assertFalse(current.memory.photo_turns)
        self.assertEqual(list(current.request_windows["point"]), [1.0])
        self.assertFalse(self.pool.entries[other].request_windows)
        await self.leave(token=other)
        self.assertFalse((await self.begin(4, 2)).json()["resumed"])

    async def test_duplicate_or_expired_page_proof_cannot_replace_another_tab(self):
        first = (await self.begin(1)).json()["token"]
        other = (await self.begin(2)).json()["token"]
        await self.claim(first)
        self.assertEqual((await self.begin(2, 1)).status_code, 409)
        self.assertEqual(set(self.pool.entries), {first, other})
        await self.leave(token=first)
        self.assertTrue(self.pool.reloads)
        self.now = 60
        self.assertFalse((await self.begin(3, 1)).json()["resumed"])
        self.assertFalse(self.pool.reloads)
        for key in ("", "bad", page(1) + "a"):
            denied = await self.client.post("session/release", json={"page_key": key})
            self.assertEqual(denied.status_code, 422)

    async def test_fifty_tabs_two_waves_of_lost_responses_can_recover(self):
        async def wave(start):
            return await asyncio.gather(*(self.begin(start+i) for i in range(50)))
        first = await wave(0)
        self.assertTrue(all(r.status_code == 200 for r in first))
        await asyncio.gather(*(self.leave(page_key=page(i)) for i in range(50)))
        self.assertFalse(self.pool.entries)
        self.assertTrue(all(r.status_code == 200 for r in await wave(50)))
        self.assertEqual(len(self.pool.entries), 50)
        self.assertFalse(self.pool.workers)

    async def test_handoff_is_bounded_and_does_not_bypass_shared_budget(self):
        self.pool.limit = 2
        for i in range(240):
            token = (await self.begin(i)).json()["token"]
            await self.claim(token)
            await self.leave(token=token)
        self.assertLessEqual(len(self.pool.reloads), 4)
        self.assertFalse(self.pool.entries)
        self.assertEqual((await self.begin(241, 239)).status_code, 429)
