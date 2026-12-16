"""Offline ASGI checks for the home page's independent topic explainer."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend import explore_http, explore_routes, explore_web
from backend.agents import zhihu_search


PATH = "/api/explore/topic/explain"
TITLE = "为什么故宫屋檐上总排着一队小神兽？"
SOURCE = {"title": "屋脊上的小动物", "author": "山海", "url": "https://www.zhihu.com/question/12/answer/45",
          "evidence": "屋脊兽排列在屋脊上。"}
MATCH = {"status": "matched", "kind": "science", "text": "这些小动物叫屋脊兽。", "narration": "zhida",
         "source": SOURCE, "guide": "数一数有几只？"}


class TopicTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = explore_web.create_app()
        self.addCleanup(self.app.state.sessions.close)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"))
        self.token = self.app.state.sessions.create()
        self.auth = {"Authorization": "Bearer " + self.token}
        self.session = self.app.state.sessions.entries[self.token]
        self.explain = self.enterContext(patch.object(explore_routes, "explain_detail",
                                                       new=AsyncMock(return_value=MATCH)))

    async def post(self, title=TITLE, **kwargs):
        return await self.client.post(PATH, headers=self.auth, json={"title": title, **kwargs})

    async def test_only_authenticated_known_titles(self):
        self.assertEqual((await self.client.post(PATH, json={"title": TITLE})).status_code, 401)
        for title in ("", "任意自填话题", "题" * 39):
            self.assertEqual((await self.post(title)).status_code, 422)
        self.assertEqual((await self.post(label="伪造标题")).status_code, 422)
        self.explain.assert_not_awaited()

    async def test_real_match_ignores_client_url_and_preserves_active_photo(self):
        session = self.session
        session.frame = frame = explore_routes.Frame(b"frame", 40, 40, b"digest")
        session.version, session.selection = 8, 2
        session.last_question = "上一个问题"
        session.explanation = previous = {"text": "上个回答"}
        session.active_answer = active = (8, 2, previous)
        response = await self.post(url="https://example.org/untrusted")
        self.assertEqual(response.status_code, 200)
        self.explain.assert_awaited_once_with({"status": "recognized", "label": "屋脊兽", "object": ""}, TITLE)
        self.assertEqual(response.json(), {
            "status": "ok", "mode": "science", "text": MATCH["text"], "guide": MATCH["guide"],
            "narration": "zhida", "sources": [{"title": SOURCE["title"], "author": SOURCE["author"],
                                              "url": SOURCE["url"], "excerpt": SOURCE["evidence"]}]})
        self.assertIs(session.frame, frame)
        self.assertIs(session.explanation, previous)
        self.assertIs(session.active_answer, active)
        self.assertEqual((session.version, session.selection, session.last_question), (8, 2, "上一个问题"))
        self.assertFalse(session.memory.photo_turns)

    async def test_hot_title_and_story(self):
        hot = {"title": "天上的彩虹为什么是弯的？", "label": "彩虹"}
        self.explain.return_value = {**MATCH, "kind": "story", "narration": "excerpt"}
        with patch.object(zhihu_search, "_hot_cache", (0, [hot])):
            self.assertEqual((await self.post(hot["title"])).json()["mode"], "story")
        self.assertEqual(self.explain.await_args.args[0]["label"], "彩虹")

    async def test_ai_and_failures_never_use_a_zhihu_source(self):
        self.explain.return_value = {"status": "fallback", "kind": "companion", "narration": "third_party_ai",
                                     "source": None, "text": "我能补充一段小知识。"}
        answer = (await self.post()).json()
        self.assertEqual((answer["status"], answer["mode"], answer["narration"], answer["sources"]),
                         ("ok", "companion", "third_party_ai", []))
        for status in ("unavailable", "no_match"):
            self.explain.return_value = {**MATCH, "status": status}
            answer = (await self.post()).json()
            self.assertEqual((answer["status"], answer["sources"]), (status, []))
            self.assertNotIn(MATCH["text"], answer["text"])

    async def test_invalid_sources_reject_the_answer(self):
        for bad in ({"url": "https://example.org/answer/45"}, {"url": "https://www.zhihu.com/search?q=1"},
                    {"url": "https://www.zhihu.com/p/45"}, {"url": "https://zhuanlan.zhihu.com/answer/45"},
                    {"author": " "}, {"evidence": ""}, {"title": None}):
            self.explain.return_value = {**MATCH, "source": {**SOURCE, **bad}}
            result = (await self.post()).json()
            self.assertEqual((result["status"], result["sources"]), ("no_match", []))
            self.assertNotIn(MATCH["text"], result["text"])

    async def test_parallel_opens_share_only_inflight_work(self):
        gate = asyncio.Event()

        async def pause(*args):
            await gate.wait()
            return MATCH

        self.explain.side_effect = pause
        tasks = [asyncio.create_task(self.post()) for _ in range(2)]
        await asyncio.sleep(0.04)
        gate.set()
        results = await asyncio.gather(*tasks)
        self.assertEqual([r.json()["status"] for r in results], ["ok", "ok"])
        self.explain.assert_awaited_once()
        await self.post()
        self.assertEqual(self.explain.await_count, 2)

    async def test_timeout_and_error_retry(self):
        async def wait(*args):
            await asyncio.Event().wait()

        self.explain.side_effect = wait
        with patch.object(explore_routes, "TOPIC_TIMEOUT", 0.02):
            self.assertEqual((await self.post()).json()["status"], "unavailable")
        self.explain.side_effect = RuntimeError("private diagnostic")
        response = await self.post()
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertNotIn("private diagnostic", response.text)
        self.explain.side_effect = None
        self.assertEqual((await self.post()).json()["status"], "ok")

    async def test_closing_session_stops_background_work(self):
        entered = asyncio.Event()

        async def wait(*args):
            entered.set()
            await asyncio.Event().wait()

        self.explain.side_effect = wait
        pending = asyncio.create_task(self.post())
        await asyncio.wait_for(entered.wait(), 2)
        self.app.state.sessions.release(self.token)
        self.assertEqual((await asyncio.wait_for(pending, 2)).status_code, 401)
        self.assertFalse(self.session.topic_tasks)

    async def test_rate_limit(self):
        category, _ = explore_http._BUCKETS[("POST", PATH)]
        with patch.dict(explore_http._BUCKETS, {("POST", PATH): (category, 1)}):
            self.assertEqual((await self.post()).status_code, 200)
            response = await self.post()
            self.assertEqual(response.status_code, 429)
            self.assertIn("retry-after", response.headers)
        self.explain.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
