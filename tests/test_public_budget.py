"""Public abuse controls exercised against the in-process app, never real providers."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend import explore_routes as routes
from backend.agents import planets, zhihu_search
from backend.explore_http import WorkBudget, client_network
from backend.explore_web import create_app

API = "/api/explore/"
CARD = zhihu_search._FALLBACK_INSPIRATIONS[0]["title"]


class PublicBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.store = self.app.state.sessions
        self.addCleanup(self.store.close)
        self.client = await self.device("192.0.2.1")

    async def device(self, ip):
        transport = httpx.ASGITransport(app=self.app, client=(ip, 4222))
        return await self.enterAsyncContext(httpx.AsyncClient(transport=transport, base_url="http://local"))

    async def login(self, client=None):
        response = await (client or self.client).post(API + "session")
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    async def test_network_cap_does_not_consume_all_slots_and_release_restores_capacity(self):
        with self.subTest("browser cross-site"):
            rejected = await self.client.post(API + "session", headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(rejected.status_code, 403)
            self.assertFalse(self.store.entries)
        same_network = await self.device("::ffff:192.0.2.1")
        other = await self.device("192.0.2.2")
        current = [await self.login() for _ in range(24)]
        blocked = await same_network.post(API + "session", headers={"X-Forwarded-For": "192.0.2.3"})
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)
        await self.login(other)
        self.assertEqual((await self.client.delete(API + "session", headers=current[0])).status_code, 204)
        await self.login(same_network)
        self.assertEqual(len(self.store.entries), 25)
        def network(ip):
            return client_network(SimpleNamespace(client=SimpleNamespace(host=ip)))
        self.assertEqual(network("2001:db8:1:1::1"), network("2001:db8:1:1::3"))
        self.assertNotEqual(network("2001:db8:1:1::1"), network("2001:db8:1:2::1"))

    async def test_large_requests_check_session_before_collecting_body(self):
        async def content():
            raise AssertionError("must reject before reading body")
            yield b""
        for path in ("image", "asr", "memory"):
            result = await self.client.post(API + path, headers={"Authorization": "Bearer expired"},
                                            content=content())
            self.assertEqual(result.status_code, 401)

    async def test_rotation_and_cross_endpoint_calls_cannot_reset_budget(self):
        now = [100.]
        self.store.budget = WorkBudget(lambda: now[0], per_session=4, per_network=4, total=6)
        auth = await self.login()
        peer = await self.device("192.0.2.2")
        third = await self.device("192.0.2.3")
        other, last = await self.login(peer), await self.login(third)

        async def related(client, headers):
            return await client.post(API + "journal/related", headers=headers, json={"label": "井盖"})

        with patch.object(routes.journal_related, "fetch_related_posts", return_value=[]) as fetch, \
                patch.object(routes.treasure_map, "discover_custom_treasure",
                             return_value={"id": "a", "bounty": False}):
            self.assertEqual((await related(self.client, auth)).status_code, 200)
            first = await self.client.post(API + "treasure-map/discover", headers=auth, json={"query": "树叶"})
            self.assertEqual(first.status_code, 200)
            self.assertEqual((await self.client.delete(API + "session", headers=auth)).status_code, 204)
            fresh = await self.login()
            now[0] += 17
            blocked = await related(self.client, fresh)
            self.assertEqual((blocked.status_code, blocked.headers["retry-after"]), (429, "43"))
            self.assertEqual((await related(peer, other)).status_code, 200)
            self.assertEqual((await related(third, last)).status_code, 429)
            self.assertEqual(fetch.await_count, 2)
            self.assertEqual((await self.client.get(API + "memory", headers=fresh)).status_code, 200)
            stop = await self.client.post(API + "stop", headers=fresh, json={"version": 1, "selection": 1})
            self.assertEqual(stop.status_code, 409)  # stale selection, never rate limited
            now[0] += 43
            self.assertEqual((await related(self.client, fresh)).status_code, 200)
            self.assertEqual((await related(third, last)).status_code, 200)

    async def test_classification_only_charges_distinct_external_misses_atomically(self):
        self.store.budget = WorkBudget(per_session=48)
        auth, other = await self.login(), await self.login()
        labels = ["幻形之谜" + str(i) for i in range(24)]
        async def classify(batch, headers=auth):
            return await self.client.post(API + "topic/classify", json={"labels": batch}, headers=headers)
        with patch.object(planets, "api_available", return_value=True), patch.object(planets, "_search_cache", {}), \
                patch.object(planets, "api_search", return_value=[{"Title": "火星"}]) as upstream:
            first = await classify(labels)
            self.assertEqual(first.status_code, 200)
            self.assertEqual(upstream.await_count, 24)
            local = await classify(["屋脊兽", labels[0], labels[0]])
            self.assertEqual(local.status_code, 200)
            self.assertEqual(local.json()["planets"]["屋脊兽"]["source"], "rules")
            self.assertEqual(local.json()["planets"][labels[0]], first.json()["planets"][labels[0]])
            self.assertEqual((await classify(["新谜一", "新谜二"])).status_code, 429)
            self.assertEqual(upstream.await_count, 24)
            self.assertEqual((await classify(["新谜一", "新谜一"], other)).status_code, 200)
            self.assertEqual(upstream.await_count, 25)

    async def test_classification_has_service_wide_concurrency_limit(self):
        active = peak = 0
        async def slow(*args, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(.015)
            active -= 1
            return []
        with patch.object(planets, "api_available", return_value=True), patch.object(planets, "_search_cache", {}), \
                patch.object(planets, "api_search", side_effect=slow) as upstream:
            users = [await self.login() for _ in range(4)]
            results = await asyncio.gather(*(self.client.post(
                API + "topic/classify", headers=user,
                json={"labels": [f"幻形之谜{i}-{j}" for j in range(5)]}
            ) for i, user in enumerate(users)))
            self.assertTrue(all(r.status_code == 200 for r in results))
            self.assertEqual(upstream.await_count, 20)
            self.assertLessEqual(peak, 8)

    async def test_rejected_card_preserves_inflight_answer_and_stop_releases_slot(self):
        self.store.budget = WorkBudget(network_points=1)
        first, second = await self.login(), await self.login()
        session = self.store.lookup(first["Authorization"])
        body = dict(version=1, selection=1, request_id="first", interaction="direct",
                    inspiration=CARD, x=.5, y=.5)
        started = asyncio.Event()
        done = asyncio.Event()

        async def resolve(*args):
            started.set()
            await done.wait()
            return {"status": "unclear", "text": "请换个角度。", "version": 1, "selection": 1}

        with patch.object(routes, "resolve", side_effect=resolve) as worker:
            pending = asyncio.create_task(self.client.post(API + "point", headers=first, json=body))
            await asyncio.wait_for(started.wait(), 3)
            try:
                self.assertEqual(len(self.store.budget.points), 1)
                other = await self.client.post(API + "point/stream", headers=second, json=body)
                self.assertEqual(other.status_code, 429)
                new = {**body, "version": 2, "inspiration": zhihu_search._FALLBACK_INSPIRATIONS[1]["title"]}
                self.assertEqual((await self.client.post(API + "point", headers=first, json=new)).status_code, 429)
                self.assertEqual(session.inspiration.title, CARD)
                self.assertEqual(session.version, 1)
                self.assertFalse(session.run.interrupted)
                self.assertEqual(worker.await_count, 1)
                stopped = await self.client.post(API + "stop", headers=first, json={"version": 1, "selection": 2})
                self.assertEqual(stopped.status_code, 200)
            finally:
                done.set()
                result = await asyncio.wait_for(pending, 3)
            self.assertEqual(result.status_code, 409)
            self.assertFalse(self.store.budget.points)
            for endpoint in ("point/stream", "point"):
                self.assertEqual((await self.client.post(API + endpoint, headers=second, json=body)).status_code, 200)
            self.assertEqual(worker.await_count, 2)  # JSON retries share the SSE result
            self.assertEqual(len(self.store.lookup(second["Authorization"]).usage), 3)

    async def test_concurrent_hotspot_and_quiz_requests_share_results(self):
        auth = await self.login()
        session = self.store.lookup(auth["Authorization"])
        session.version = session.selection = 1
        session.frame = routes.Frame(b"", 2, 2, b"")
        session.run = SimpleNamespace(terminal=asyncio.Event(), result=AsyncMock(return_value={"sources": [{}]}),
                                      cancel=lambda: None)
        session.run.terminal.set()
        session.explanation = {"source": {"url": "https://www.zhihu.com/question/1", "evidence": "测试来源"}}
        async def scan(*args):
            await asyncio.sleep(.02)
            return [{"x": .5, "y": .5, "label": "井盖"}]
        async def quiz(**kwargs):
            await asyncio.sleep(.02)
            return {"available": True, "question": "形状是什么？"}
        with patch.object(routes, "scan_frame_hotspots", side_effect=scan) as vision, \
                patch.object(routes, "generate_quiz_for_source", side_effect=quiz) as question:
            for path, payload in (("hotspots", {"version": 1}), ("quiz", {"version": 1, "selection": 1})):
                results = await asyncio.gather(*(self.client.post(API + path, headers=auth, json=payload)
                                                 for _ in range(5)))
                self.assertEqual(results[0].status_code, 200)
                self.assertTrue(all(r.json() == results[0].json() for r in results))
            self.assertEqual((vision.await_count, question.await_count, len(session.usage)), (1, 1, 2))
