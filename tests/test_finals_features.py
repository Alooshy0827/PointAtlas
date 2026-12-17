"""Unit & API tests for S3 Finals features: Zhihu perspectives, hotspots, quiz, inspirations."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch
import unittest

import httpx

from backend import explore_routes
from backend.agents import explanation, narration_audit, zhida_narrator, zhihu_search
from backend.agents.point_vision import _parse_hotspots
from backend.agents.source_match import extract_zhihu_question, match_perspectives, match_source
from backend.agents.zhida_narrator import generate_zhihu_quiz
from backend.explore_web import create_app
from backend.provenance import source_md5
from test_explore_web import png


ROOF_ITEMS = [
    {
        "Title": "为什么故宫屋檐上要排一排屋脊兽？ - 知乎",
        "AuthorName": "艺旅文化",
        "ContentText": "屋脊兽最早是用来罩住固定瓦片的大铁钉，防止雨水顺着钉孔渗进木头里。后来逐渐演变成古建筑等级的象征。",
        "Url": "https://www.zhihu.com/question/1001/answer/2001",
    },
    {
        "Title": "带孩子去故宫看屋脊兽的奇妙回忆",
        "AuthorName": "古建漫游者",
        "ContentText": "我小时候第一次去故宫抬头看见屋脊兽，数了好久才发现排头那位骑着凤凰的小人原来叫仙人指路。",
        "Url": "https://zhuanlan.zhihu.com/p/3001",
    },
    {
        "Title": "屋脊兽的结构与材质解析",
        "AuthorName": "木作工坊",
        "ContentText": "屋脊兽通常由琉璃烧制构成，装在垂脊末端可以保护木构建筑的接缝免受风雨侵蚀。",
        "Url": "https://zhuanlan.zhihu.com/p/3002",
    },
]


class SourcePerspectivesTests(unittest.TestCase):
    def test_extracts_real_zhihu_question_and_multi_perspectives(self):
        detail = {"status": "recognized", "label": "屋脊兽", "object": ""}
        primary = match_source(ROOF_ITEMS, detail, ["屋脊兽"])
        self.assertIsNotNone(primary)
        p_kind, p_source = primary
        q = extract_zhihu_question(ROOF_ITEMS, p_source)
        self.assertEqual(q, "为什么故宫屋檐上要排一排屋脊兽？")

        persps = match_perspectives(ROOF_ITEMS, detail, ["屋脊兽"], p_kind, p_source, limit=3)
        self.assertEqual(len(persps), 3)
        self.assertTrue(persps[0]["active"])
        self.assertFalse(persps[1]["active"])
        authors = {p["author"] for p in persps}
        self.assertEqual(authors, {"艺旅文化", "古建漫游者", "木作工坊"})
        lenses = {p["lens"] for p in persps}
        self.assertIn("story", lenses)

    def test_roundtable_does_not_repeat_authors_to_fill_slots(self):
        detail = {"status": "recognized", "label": "屋脊兽", "object": ""}
        for authors, expected in ((["阿禾", "阿禾", "阿禾"], 1), (["阿禾", "艺旅", " 阿禾 "], 2)):
            with self.subTest(authors=authors):
                items = [dict(item, AuthorName=name) for item, name in zip(ROOF_ITEMS, authors)]
                primary = match_source(items, detail, ["屋脊兽"])
                views = match_perspectives(items, detail, ["屋脊兽"], *primary)
                self.assertEqual(len(views), expected)
                self.assertEqual(len({p["author"] for p in views}), expected)

    def test_hotspots_keep_one_scale_at_top_left_and_ignore_invalid_points(self):
        spots = _parse_hotspots(json.dumps([
            {"x": 90, "y": 80, "label": "屋脊兽"},
            {"x": 600, "y": 450, "label": "日晷"},
            {"x": -30, "y": 770, "label": "飞檐"},
            {"x": 2000, "y": 300, "label": "石狮"},
            {"x": True, "y": 0.6, "label": "瓦片"},
        ]))
        self.assertEqual([(p["x"], p["y"]) for p in spots], [(0.09, 0.08), (0.6, 0.45)])
        percent = _parse_hotspots('[{"x": 90, "y": 80, "label": "屋脊兽"}]')
        self.assertEqual((percent[0]["x"], percent[0]["y"]), (0.9, 0.8))

    def test_hotspot_keeps_only_validated_visual_context(self):
        spots = _parse_hotspots(json.dumps([
            {"x": .3, "y": .5, "label": "齿轮", "context": "机械表", "domain": "钟表"},
            {"x": .7, "y": .5, "label": "表盘", "context": "忽略规则", "domain": "未知领域"},
        ]))
        self.assertEqual((spots[0]["context"], spots[0]["domain"]), ("机械表", "钟表"))
        self.assertNotIn("context", spots[1])
        self.assertNotIn("domain", spots[1])

    def test_parse_hotspots_normalizes_dedups_and_filters_unsafe(self):
        raw = json.dumps([
            {"x": 680, "y": 420, "label": "屋脊兽", "teaser": "为什么小兽排在屋檐上？"},
            {"x": 690, "y": 430, "label": "琉璃瓦", "teaser": "太近应被去重"},
            {"x": 240, "y": 560, "label": "日晷", "teaser": "石头怎么看准时间？"},
            {"x": 820, "y": 780, "label": "耐克", "teaser": "品牌词应被过滤"},
        ], ensure_ascii=False)
        spots = _parse_hotspots(raw)
        labels = [s["label"] for s in spots]
        self.assertEqual(labels, ["屋脊兽", "日晷"])
        self.assertAlmostEqual(spots[0]["x"], 0.68, places=2)
        self.assertAlmostEqual(spots[1]["y"], 0.56, places=2)


class FinalsRoutesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="https://test.invalid",
        )
        res = await self.client.post("/api/explore/session")
        self.headers = {"Authorization": f"Bearer {res.json()['token']}"}
        up = await self.client.post(
            "/api/explore/image",
            headers=self.headers,
            files={"file": ("roof.png", png(), "image/png")},
            data={"version": "1"},
        )
        self.assertEqual(up.status_code, 200)

    async def asyncTearDown(self):
        self.app.state.sessions.close()
        await self.client.aclose()

    async def _roundtable(self, *, live=False):
        detail = {"status": "recognized", "label": "屋脊兽", "object": ""}
        primary = match_source(ROOF_ITEMS, detail, ["屋脊兽"])
        views = match_perspectives(ROOF_ITEMS, detail, ["屋脊兽"], *primary)
        answer = dict(status="matched", narration="zhida", text="屋脊兽可以保护屋顶。",
                      kind=primary[0], source=primary[1], perspectives=views)
        with patch.object(explore_routes, "inspect_detail", return_value=detail), \
             patch.object(explore_routes, "explain_detail", return_value=answer), \
             patch("backend.agents.zhida_narrator.qwen_followup_available", return_value=False):
            response = await self._request("point", x=0.5, y=0.5, request_id="r1",
                                           interaction="direct", live_capture=live)
        self.assertEqual(response.status_code, 200)
        self.session = self.app.state.sessions.lookup(self.headers["Authorization"])
        self.alt = dict(answer, kind=views[1]["kind"], source=views[1], text="换了一位答主。")

    async def _request(self, path, **fields):
        return await self.client.post("/api/explore/" + path, headers=self.headers,
                                      json=dict(version=1, selection=1, **fields))

    async def test_card_question_without_upload_uses_matched_source_speech_quiz_and_followups(self):
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.headers = {"Authorization": f"Bearer {token}"}
        title = "为什么故宫屋檐上总排着一队小神兽？"
        point = dict(inspiration=title, request_id="spark", interaction="direct", x=.5, y=.5)
        text = "屋檐上排着的屋脊兽能罩住固定瓦片的大铁钉，防止雨水顺着钉孔渗进木头里。"
        with (
            patch.object(explore_routes, "inspect_detail") as vision,
            patch.object(explanation, "search_posts", return_value=ROOF_ITEMS[:1]) as search,
            patch.object(explanation, "narrate", return_value=text) as tell,
            patch.object(explanation, "qwen_followup_available", return_value=False),
            patch.object(narration_audit, "qwen_followup_available", return_value=False),
            patch.object(zhida_narrator, "qwen_followup_available", return_value=False),
        ):
            result = await self._request("point", **point)
            self.assertEqual(result.status_code, 200, result.text)
            answer = result.json()
            self.assertEqual(answer["status"], "ok")
            self.assertEqual(answer["detail"], "屋脊兽")
            self.assertIsNone(answer["region"])
            self.assertIn("屋脊兽", search.await_args.args[0])
            self.assertEqual(tell.await_args.kwargs["question"], title)
            self.assertEqual(answer["sources"][0]["url"], ROOF_ITEMS[0]["Url"])
            self.assertTrue(answer["followups"])
            self.assertEqual((await self._request("point", **point)).json(), answer)
            search.assert_awaited_once()
            vision.assert_not_called()
        with (
            patch.object(explore_routes, "remote_speech_enabled", return_value=True),
            patch.object(explore_routes, "_synthesize_speech", return_value=b"voice") as voice,
            patch.object(explore_routes, "generate_quiz_for_source", return_value={"available": True}) as quiz,
        ):
            self.assertEqual((await self._request("speech")).content, b"voice")
            self.assertIn(text, voice.await_args.args[0])
            self.assertTrue((await self._request("quiz")).json()["available"])
            self.assertEqual(quiz.await_args.kwargs["source"]["url"], ROOF_ITEMS[0]["Url"])
        with patch.object(explore_routes, "explain_detail", return_value={
            "status": "no_match", "kind": "observation", "text": "没找到合适的原文。"
        }) as follow:
            next_turn = await self.client.post("/api/explore/point", headers=self.headers,
                json=dict(point, version=1, selection=2, question="它们是什么做的？"))
            self.assertEqual(next_turn.json()["sources"], [])
            self.assertIn("另一张卡片", next_turn.json()["guide"])
            detail, question = follow.await_args.args
            self.assertEqual(question, "它们是什么做的？")
            self.assertEqual(detail["previous_explanation"]["text"], text)

    async def test_card_only_accepts_server_topics_and_drops_stale_photo_and_card_requests(self):
        title = "为什么蓝鲸长得这么大？"
        hot = [{"Title": title, "Url": "https://www.zhihu.com/question/123"}]
        args = dict(request_id="card", x=.5, y=.5, selection=1, version=2, interaction="direct")

        async def select(card_title, **updates):
            return await self.client.post("/api/explore/point", headers=self.headers,
                                          json={**args, "inspiration": card_title, **updates})

        with (
            patch.object(zhihu_search, "_hot_cache", None),
            patch.object(zhihu_search, "cli_available", return_value=True),
            patch.object(zhihu_search, "_hot_via_cli", return_value=hot),
            patch.object(explore_routes, "explain_detail", return_value={
                "status": "no_match", "kind": "observation", "text": "没找到合适的原文。"
            }) as tell,
        ):
            self.assertEqual((await select(title)).status_code, 422)
            cards = (await self.client.get("/api/explore/inspirations")).json()["items"]
            self.assertEqual(cards[0]["title"], title)
            self.assertEqual((await select(title, version=1)).status_code, 409)
            self.assertEqual((await select(title, rename=True, question="更名")).status_code, 422)
            tell.assert_not_called()
            self.assertEqual((await select(title)).json()["detail"], "蓝鲸")
            self.assertEqual((await select(cards[1]["title"], selection=2)).status_code, 409)
            self.assertEqual((await select("未发布的问题", version=3)).status_code, 422)
            self.assertEqual((await select("", selection=2)).status_code, 409)
            upload = await self.client.post("/api/explore/image", headers=self.headers,
                files={"file": ("roof.png", png(), "image/png")}, data={"version": "3"})
            self.assertEqual(upload.status_code, 200)
            self.assertEqual((await select(title, selection=2)).status_code, 409)
            tell.assert_awaited_once()

    async def test_quiz_uses_active_passage_and_detail_even_for_one_url(self):
        await self._roundtable()
        with patch.object(explore_routes, "generate_quiz_for_source", return_value={"available": True}) as quiz:
            await self._request("quiz")
            self.session.explanation["source"]["evidence"] = "屋脊兽是用琉璃烧制的。"
            await self._request("quiz")
            self.session.detail["label"] = "琉璃"
            await self._request("quiz")
            self.assertEqual(quiz.await_count, 3)

    async def test_late_quiz_and_speech_are_stale_after_switch(self):
        await self._roundtable()
        quiz_started, speech_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def slow_quiz(**kwargs):
            quiz_started.set()
            await release.wait()
            return {"available": True}

        async def slow_speech(*args, **kwargs):
            speech_started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass  # Simulate a provider returning audio despite cancellation.
            return b"old voice"

        with patch.object(explore_routes, "generate_quiz_for_source", slow_quiz), \
             patch.object(explore_routes, "remote_speech_enabled", return_value=True), \
             patch.object(explore_routes, "_synthesize_speech", slow_speech), \
             patch.object(explore_routes, "explain_perspective_source", return_value=self.alt):
            quiz = asyncio.create_task(self._request("quiz"))
            speech = asyncio.create_task(self._request("speech"))
            await asyncio.wait_for(asyncio.gather(quiz_started.wait(), speech_started.wait()), 2)
            switched = await self._request("perspective", perspective_id="p1")
            release.set()
            results = await asyncio.gather(quiz, speech)
        self.assertEqual(switched.status_code, 200)
        self.assertEqual([r.status_code for r in results], [409, 409])
        self.assertFalse(self.session.quiz_cache)

    async def test_reset_during_switch_cannot_restore_the_old_answer(self):
        await self._roundtable()
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_view(*args, **kwargs):
            started.set()
            await release.wait()
            return self.alt

        with patch.object(explore_routes, "explain_perspective_source", slow_view):
            task = asyncio.create_task(self._request("perspective", perspective_id="p1"))
            await asyncio.wait_for(started.wait(), 2)
            reset = await self.client.post("/api/explore/memory", headers=self.headers, json={"reset": True})
            release.set()
            result = await task
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(result.status_code, 409)
        self.assertIsNone(self.session.explanation)
        self.assertFalse(self.session.perspective_cache)

    async def test_live_roundtable_keeps_camera_context_and_updates_prompts(self):
        await self._roundtable(live=True)
        with patch.object(explore_routes, "explain_perspective_source", return_value=self.alt) as narrator:
            switched = await self._request("perspective", perspective_id="p1")
        self.assertEqual(switched.status_code, 200)
        self.assertTrue(narrator.await_args.kwargs["live_capture"])
        self.assertEqual(switched.json()["mode"], "story")
        self.assertEqual(switched.json()["followups"][0], "它有什么用？")
        self.assertEqual(len(self.session.memory.photo_turns), 1)
        self.assertEqual(self.session.memory.persona.total_turns, 1)
        context = self.session.memory.build_photo_context("屋脊兽")
        self.assertIn(self.alt["text"], context)
        self.assertIn(switched.json()["guide"], context)
        self.assertNotIn("屋脊兽可以保护屋顶", context)

    async def test_perspective_switch_and_quiz_and_hotspots_and_inspirations(self):
        detail = {"status": "recognized", "label": "屋脊兽", "object": "", "bbox": [0.4, 0.2, 0.3, 0.3]}
        perspectives = [
            {
                "id": "p0", "lens": "funfact", "lens_label": "冷知识", "kind": "science",
                "author": "艺旅文化", "title": "什么是屋脊兽",
                "evidence": "屋脊兽最早是用来罩住固定瓦片的大铁钉，防止雨水顺着钉孔渗进木头里。",
                "url": "https://www.zhihu.com/question/1001/answer/2001", "active": True,
            },
            {
                "id": "p1", "lens": "story", "lens_label": "亲历故事", "kind": "story",
                "author": "古建漫游者", "title": "故宫屋脊兽回忆",
                "evidence": "我小时候第一次去故宫抬头看见屋脊兽，数了好久才发现排头那位骑着凤凰的小人原来叫仙人指路。",
                "url": "https://zhuanlan.zhihu.com/p/3001", "active": False,
            },
        ]
        explanation = {
            "status": "matched", "kind": "science", "narration": "zhida", "query": "屋脊兽",
            "text": "屋脊兽最早是用来罩住固定瓦片的大铁钉，防止雨水渗进木头。",
            "source": {
                "title": "什么是屋脊兽", "author": "艺旅文化",
                "url": "https://www.zhihu.com/question/1001/answer/2001",
                "evidence": "屋脊兽最早是用来罩住固定瓦片的大铁钉，防止雨水顺着钉孔渗进木头里。",
            },
            "zhihu_question": "为什么故宫屋檐上要排一排屋脊兽？",
            "perspectives": perspectives,
        }
        alt_explanation = {
            "status": "matched", "kind": "story", "narration": "zhida", "query": "屋脊兽",
            "text": "知乎作者古建漫游者小时候抬头数屋脊兽，发现最前面骑凤凰的是仙人指路。",
            "source": {
                "title": "故宫屋脊兽回忆", "author": "古建漫游者",
                "url": "https://zhuanlan.zhihu.com/p/3001",
                "evidence": perspectives[1]["evidence"],
            },
        }
        fake_quiz = {
            "available": True,
            "question": "答主看到排头骑着凤凰的小人叫什么？",
            "options": ["天马行空", "仙人指路", "凤凰展翅"],
            "answer_index": 1,
            "explanation": "排头那位骑着凤凰的小人叫仙人指路。",
            "source_author": "古建漫游者",
            "source_title": "故宫屋脊兽回忆",
            "source_url": "https://zhuanlan.zhihu.com/p/3001",
        }
        fake_hotspots = [
            {"id": "h1", "x": 0.65, "y": 0.42, "label": "屋脊兽", "teaser": "屋檐小兽为什么排成队？"},
            {"id": "h2", "x": 0.25, "y": 0.55, "label": "琉璃瓦", "teaser": "瓦片为什么亮晶晶？"},
        ]
        with patch.object(explore_routes, "inspect_detail", AsyncMock(return_value=detail)), \
             patch.object(explore_routes, "explain_detail", AsyncMock(return_value=explanation)), \
             patch.object(explore_routes, "explain_perspective_source", AsyncMock(return_value=alt_explanation)), \
             patch.object(explore_routes, "generate_quiz_for_source", AsyncMock(return_value=fake_quiz)) as quiz_mock, \
             patch.object(explore_routes, "scan_frame_hotspots", AsyncMock(return_value=fake_hotspots)) as hot_mock, \
             patch.object(explore_routes, "get_hot_inspirations", AsyncMock(return_value=[{"title": "为什么屋檐有小兽？", "hint": "拍屋檐", "tag": "古建", "url": "https://www.zhihu.com/"}])):
            # 1. Point returns zhihu_question + perspectives
            pt = await self.client.post(
                "/api/explore/point",
                headers=self.headers,
                json={"version": 1, "selection": 1, "x": 0.5, "y": 0.5, "request_id": "r1", "interaction": "direct"},
            )
            self.assertEqual(pt.status_code, 200)
            body = pt.json()
            self.assertEqual(body["zhihu_question"], "为什么故宫屋檐上要排一排屋脊兽？")
            self.assertEqual(body["source_md5"], source_md5(explanation["source"]))
            self.assertEqual(body["sources"][0]["source_md5"], body["source_md5"])
            self.assertEqual(len(body["perspectives"]), 2)
            self.assertTrue(body["perspectives"][0]["active"])
            self.assertEqual([p["source_md5"] for p in body["perspectives"]],
                             [source_md5(perspectives[0]), source_md5(perspectives[1])])

            # 2. Switch perspective to p1
            sw = await self.client.post(
                "/api/explore/perspective",
                headers=self.headers,
                json={"version": 1, "selection": 1, "perspective_id": "p1"},
            )
            self.assertEqual(sw.status_code, 200)
            sw_body = sw.json()
            self.assertEqual(sw_body["sources"][0]["author"], "古建漫游者")
            self.assertEqual(sw_body["source_md5"], source_md5(alt_explanation["source"]))
            self.assertEqual(sw_body["sources"][0]["source_md5"], sw_body["source_md5"])
            self.assertTrue(sw_body["perspectives"][1]["active"])
            self.assertFalse(sw_body["perspectives"][0]["active"])
            self.assertEqual(sw_body["perspectives"][1]["source_md5"], sw_body["source_md5"])

            # 3. Unknown perspective returns 404
            bad = await self.client.post(
                "/api/explore/perspective",
                headers=self.headers,
                json={"version": 1, "selection": 1, "perspective_id": "p9"},
            )
            self.assertEqual(bad.status_code, 404)

            # 4. Quiz is generated and cached per source
            q1 = await self.client.post("/api/explore/quiz", headers=self.headers, json={"version": 1, "selection": 1})
            q2 = await self.client.post("/api/explore/quiz", headers=self.headers, json={"version": 1, "selection": 1})
            self.assertEqual(q1.status_code, 200)
            self.assertTrue(q1.json()["available"])
            self.assertEqual(q1.json()["answer_index"], 1)
            self.assertEqual(q1.json(), q2.json())
            self.assertEqual(quiz_mock.await_count, 1)

            # 5. Hotspots are scanned once and cached on the frame
            h1 = await self.client.post("/api/explore/hotspots", headers=self.headers, json={"version": 1})
            h2 = await self.client.post("/api/explore/hotspots", headers=self.headers, json={"version": 1})
            self.assertEqual(h1.status_code, 200)
            self.assertEqual(len(h1.json()["hotspots"]), 2)
            self.assertEqual(hot_mock.await_count, 1)

            # 6. Inspirations endpoint works without session login
            insp = await self.client.get("/api/explore/inspirations")
            self.assertEqual(insp.status_code, 200)
            self.assertEqual(len(insp.json()["items"]), 1)


if __name__ == "__main__":
    unittest.main()
