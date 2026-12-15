"""Unit & API tests for S3 Finals features: Zhihu perspectives, hotspots, quiz, inspirations."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
import unittest

import httpx

from backend import explore_routes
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
        await self.client.aclose()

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
            "question": "古人最早在屋脊上放屋脊兽，最实在的作用是什么？",
            "options": ["吓跑停在屋顶的小鸟", "盖住铁钉防止雨水渗漏", "当成屋顶避雷针"],
            "answer_index": 1,
            "explanation": "屋脊兽最早用来罩住固定瓦片的大铁钉，挡住雨水渗进木头。",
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
