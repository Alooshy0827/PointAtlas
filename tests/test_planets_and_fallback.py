"""Regression tests for newly integrated planets, /home mount, credentials, and CLI->HTTP fallback."""
from __future__ import annotations

import os
import re
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import explore_web
from backend.agents import explanation, planets, source_match, zhida_narrator, zhihu_api, zhihu_credentials, zhihu_search


class PlanetsAndHomeRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(explore_web.app)
        planets._search_cache.clear()

    def test_planets_endpoint_exposes_public_metadata_without_terms(self) -> None:
        resp = self.client.get("/api/explore/planets")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("planets", data)
        ids = [p["id"] for p in data["planets"]]
        self.assertEqual(
            ids,
            [
                "animal", "plant", "space", "build", "nature", "life",
                "huaxin", "qingre", "liqi", "huoxue", "zhixue", "zhike", "anshen",
                "unknown",
            ],
        )
        for p in data["planets"]:
            self.assertNotIn("terms", p)
            self.assertIn("name", p)
            self.assertIn("color", p)

    def test_classify_rules_and_search_fallback(self) -> None:
        unauth = self.client.post("/api/explore/topic/classify", json={"labels": ["屋脊兽"]})
        self.assertEqual(unauth.status_code, 401)

        token = self.client.post("/api/explore/session").json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        fake_items = [
            {"Title": "什么是陨石坑与火星地貌", "ContentText": "宇航员在太空观测到行星表面"}
        ]
        with patch.object(planets, "api_available", return_value=True), patch.object(
            planets, "api_search", AsyncMock(return_value=fake_items)
        ) as mock_search:
            resp = self.client.post(
                "/api/explore/topic/classify",
                json={"labels": ["屋脊兽", "日晷", "神秘奇物", "日晷"]},
                headers=headers,
            )
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["planets"]
        self.assertEqual(items["屋脊兽"], {"planet": "build", "source": "rules"})
        self.assertEqual(items["日晷"], {"planet": "life", "source": "rules"})
        self.assertEqual(items["神秘奇物"], {"planet": "space", "source": "zhihu_search"})
        mock_search.assert_awaited_once()

    def test_home_mount_and_root_both_serve_cleanly(self) -> None:
        root_resp = self.client.get("/")
        self.assertEqual(root_resp.status_code, 200)
        self.assertEqual(root_resp.url.path, "/home/")
        self.assertIn("指间万象", root_resp.text)

        home_resp = self.client.get("/home/")
        self.assertEqual(home_resp.status_code, 200)
        self.assertRegex(home_resp.text, r'<div id="app">\s*<main role="status"')
        self.assertIn('id="boot-help"', home_resp.text)
        entry = re.search(r'<script[^>]*src="\./(assets/[^"]+\.js)"', home_resp.text)
        self.assertIsNotNone(entry)
        script = self.client.get(f"/home/{entry.group(1)}")
        self.assertEqual(script.status_code, 200)
        self.assertIn("javascript", script.headers["content-type"])


class CredentialsAndFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        zhihu_api.reset_cli_state()
        zhihu_credentials._bad.clear()
        zhihu_credentials._active = ""

    def tearDown(self) -> None:
        zhihu_api.reset_cli_state()
        zhihu_credentials._bad.clear()
        zhihu_credentials._active = ""

    def test_credential_priority_rotation_and_masking(self) -> None:
        env = {
            "POINTATLAS_ZHIHU_ACCESS_SECRET": "sec_primary_123456",
            "POINTATLAS_ZHIHU_ACCESS_SECRETS": "sec_backup_abcdef, sec_primary_123456",
            "ZHIHU_ACCESS_SECRET": "sec_fallback_999999",
        }
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(
                zhihu_credentials.candidates(),
                ["sec_primary_123456", "sec_backup_abcdef", "sec_fallback_999999"],
            )
            self.assertEqual(zhihu_credentials.current(), "sec_primary_123456")
            zhihu_credentials.note_invalid("sec_primary_123456")
            self.assertEqual(zhihu_credentials.current(), "sec_backup_abcdef")
            st = zhihu_credentials.status()
            self.assertNotIn("sec_primary_123456", str(st))
            self.assertEqual(st["active"], "sec_...cdef")

    async def test_search_fallback_to_http_api_and_circuit_breaker(self) -> None:
        fake_posts = [{"Title": "故宫屋脊兽", "Url": "https://www.zhihu.com/question/1", "ContentText": "古建筑"}]
        with patch.object(zhihu_search, "api_available", return_value=True), patch.object(
            zhihu_api, "api_available", return_value=True
        ), patch.object(
            zhihu_search, "_search_via_cli", AsyncMock(side_effect=zhihu_search.SearchUnavailable("cli_down"))
        ) as mock_cli, patch.object(
            zhihu_search, "api_search", AsyncMock(return_value=fake_posts)
        ) as mock_api:
            first = await zhihu_search.search_posts("屋脊兽")
            second = await zhihu_search.search_posts("日晷")
        self.assertEqual(first, fake_posts)
        self.assertEqual(second, fake_posts)
        # First call tried CLI then tripped circuit breaker; second call bypassed CLI straight to HTTP API.
        self.assertEqual(mock_cli.await_count, 1)
        self.assertEqual(mock_api.await_count, 2)

    async def test_cli_without_http_api_never_trips_circuit_breaker(self) -> None:
        with patch.object(zhida_narrator, "api_available", return_value=False), patch.object(
            zhihu_api, "api_available", return_value=False
        ), patch.object(
            zhida_narrator,
            "_request_via_cli",
            AsyncMock(side_effect=[zhida_narrator.ZhidaUnavailable(), {"status": "ok", "text": "ok"}]),
        ) as mock_cli:
            with self.assertRaises(zhida_narrator.ZhidaUnavailable):
                await zhida_narrator._request("first", provider="zhida")
            result = await zhida_narrator._request("retry", provider="zhida")
        self.assertEqual(result, {"status": "ok", "text": "ok"})
        self.assertEqual(mock_cli.await_count, 2)
        self.assertIsInstance(zhihu_search.SearchUnavailable(), Exception)


class ZhihuBroadeningAndThirdPartyFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_subpart_broadens_to_parent_in_zhihu_and_skips_third_party(self) -> None:
        self.assertEqual(source_match._broader_name("航天服颈环"), "航天服")
        zhihu_hit = {
            "Title": "航天服为什么这么厚重",
            "AuthorName": "星河漫步",
            "Url": "https://zhuanlan.zhihu.com/p/701",
            "ContentText": "航天服由多层隔热与气密结构组成，用来保护航天员在太空安全活动。",
        }
        with patch.object(
            explanation, "search_posts", AsyncMock(side_effect=[[], [zhihu_hit]])
        ) as mock_search, patch.object(
            explanation, "narrate", AsyncMock(return_value="知乎作者星河漫步这样解释。航天服由多层气密结构组成，能保护航天员。")
        ), patch.object(
            explanation, "third_party_fallback_available", return_value=True
        ), patch.object(
            explanation, "narrate_third_party_fallback", AsyncMock()
        ) as mock_fb:
            out = await explanation.explain_detail({"status": "recognized", "label": "航天服颈环"})
        self.assertEqual(out["status"], "matched")
        self.assertEqual(out["source"]["author"], "星河漫步")
        self.assertEqual(mock_search.await_count, 2)
        self.assertIn("航天服", mock_search.await_args_list[1].args[0])
        mock_fb.assert_not_awaited()

    async def test_parent_object_lifeline_finds_zhihu_before_third_party(self) -> None:
        zhihu_hit = {
            "Title": "老式打字机怎么工作",
            "AuthorName": "机械迷",
            "Url": "https://zhuanlan.zhihu.com/p/702",
            "ContentText": "打字机通过按键带动杠杆敲击色带，用来在纸上印出清晰的字符。",
        }
        with patch.object(
            explanation, "search_posts", AsyncMock(side_effect=[[], [], [zhihu_hit]])
        ) as mock_search, patch.object(
            explanation, "narrate", AsyncMock(return_value="知乎作者机械迷这样解释。打字机通过按键带动杠杆敲击色带印出字符。")
        ), patch.object(
            explanation, "third_party_fallback_available", return_value=True
        ), patch.object(
            explanation, "narrate_third_party_fallback", AsyncMock()
        ) as mock_fb:
            out = await explanation.explain_detail(
                {"status": "recognized", "label": "金属小拨片", "object": "老式打字机"}
            )
        self.assertEqual(out["status"], "matched")
        self.assertIn("关于它所在的打字机", out["text"])
        self.assertEqual(out["source"]["url"], zhihu_hit["Url"])
        self.assertEqual(mock_search.await_count, 3)
        mock_fb.assert_not_awaited()

    async def test_third_party_fallback_runs_only_when_zhihu_has_zero_connection(self) -> None:
        events = []

        async def on_progress(ev, data):
            events.append((ev, data))

        fake_fb = {
            "text": "这是一种用来固定和连接零件的小型卡环，常见于精密机械结构中。",
            "guide": "仔细看看它的弧形边缘，你猜它为什么要留出一个小小的缺口？",
            "followups": ["它为什么有缺口？", "怎么把它装上去？"],
        }
        with patch.object(
            explanation, "search_posts", AsyncMock(return_value=[])
        ) as mock_search, patch.object(
            explanation, "third_party_fallback_available", return_value=True
        ), patch.object(
            explanation, "narrate_third_party_fallback", AsyncMock(return_value=fake_fb)
        ) as mock_fb:
            out = await explanation.explain_detail(
                {"status": "recognized", "label": "精密卡环"}, on_progress=on_progress
            )
        self.assertEqual(mock_search.await_count, 2)
        mock_fb.assert_awaited_once()
        self.assertEqual(out["status"], "fallback")
        self.assertEqual(out["kind"], "companion")
        self.assertEqual(out["narration"], "third_party_ai")
        self.assertIsNone(out["source"])
        self.assertEqual(out["followups"], fake_fb["followups"])
        self.assertIn("fallback", [e for e, _ in events])

    async def test_third_party_fallback_rejects_forged_zhihu_credit_and_outage(self) -> None:
        # Must NOT run on Zhihu SearchUnavailable outage
        with patch.object(
            explanation, "search_posts", AsyncMock(side_effect=zhihu_search.SearchUnavailable())
        ), patch.object(
            explanation, "third_party_fallback_available", return_value=True
        ), patch.object(
            explanation, "narrate_third_party_fallback", AsyncMock()
        ) as mock_fb:
            out = await explanation.explain_detail({"status": "recognized", "label": "精密卡环"})
        self.assertEqual(out["status"], "unavailable")
        mock_fb.assert_not_awaited()

        # Must reject third-party output that pretends to cite a Zhihu author
        forged = {"status": "ok", "text": "知乎作者小明说过，这是一个用来固定结构的金属卡环。", "guide": "", "followups": []}
        with patch.object(zhida_narrator, "_request_third_party_fallback", AsyncMock(return_value=forged)):
            with self.assertRaises(zhida_narrator.ZhidaUnavailable):
                await zhida_narrator.narrate_third_party_fallback(label="精密卡环")

    def test_third_party_dedicated_config_requires_https(self) -> None:
        with patch.dict(os.environ, {
            "POINTATLAS_FALLBACK_LLM_ENABLED": "true",
            "POINTATLAS_FALLBACK_LLM_API_KEY": "test-key",
            "POINTATLAS_FALLBACK_LLM_BASE_URL": "http://insecure.example.com/v1/chat/completions",
            "POINTATLAS_FALLBACK_LLM_MODEL": "deepseek-chat",
        }, clear=False):
            self.assertIsNone(zhida_narrator._third_party_fallback_config())

        with patch.dict(os.environ, {
            "POINTATLAS_FALLBACK_LLM_ENABLED": "true",
            "POINTATLAS_FALLBACK_LLM_API_KEY": "test-key",
            "POINTATLAS_FALLBACK_LLM_BASE_URL": "https://api.deepseek.com/v1/chat/completions",
            "POINTATLAS_FALLBACK_LLM_MODEL": "deepseek-chat",
        }, clear=False):
            cfg = zhida_narrator._third_party_fallback_config()
            self.assertEqual(cfg, ("https://api.deepseek.com/v1/chat/completions", "deepseek-chat", "test-key"))
            self.assertTrue(zhida_narrator.third_party_fallback_available())

    async def test_hot_inspirations_blocks_adult_business_commentary(self) -> None:
        zhihu_search._hot_cache = None
        fake_hot = [
            {
                "Title": "如何看待比亚迪在丰田全球公开竞标中，正式获得丰田零部件订单？",
                "Url": "https://www.zhihu.com/question/999001",
            },
            {
                "Title": "如何评价某芯片企业本季度营收与销量数据？",
                "Url": "https://www.zhihu.com/question/999002",
            },
            {
                "Title": "某地5.8级地震已致多人遇难，目前救援进展如何？",
                "Url": "https://www.zhihu.com/question/999004",
            },
            {
                "Title": "请问先秦的蔬菜葵，是如何被取代的？",
                "Url": "https://www.zhihu.com/question/999003",
            },
        ]
        with patch.object(zhihu_search, "_hot_via_cli", AsyncMock(return_value=fake_hot)):
            picked = await zhihu_search.fetch_hot_inspirations(limit=3)
        titles = [item["title"] for item in picked]
        self.assertEqual(len(titles), 3)
        self.assertIn("请问先秦的蔬菜葵，是如何被取代的？", titles)
        self.assertFalse(any("比亚迪" in t or "竞标" in t or "营收" in t or "遇难" in t for t in titles))
        zhihu_search._hot_cache = None


if __name__ == "__main__":
    unittest.main()
