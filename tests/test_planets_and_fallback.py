"""Regression tests for newly integrated planets, /home mount, credentials, and CLI->HTTP fallback."""
from __future__ import annotations

import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import explore_web
from backend.agents import planets, zhida_narrator, zhihu_api, zhihu_credentials, zhihu_search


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
        self.assertEqual(ids, ["animal", "plant", "space", "build", "nature", "life", "unknown"])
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
        self.assertIn("指间万象", root_resp.text)

        home_resp = self.client.get("/home/")
        self.assertEqual(home_resp.status_code, 200)
        self.assertIn("<div id=\"app\"></div>", home_resp.text)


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
                await zhida_narrator._request("first")
            result = await zhida_narrator._request("retry")
        self.assertEqual(result, {"status": "ok", "text": "ok"})
        self.assertEqual(mock_cli.await_count, 2)
        self.assertIsInstance(zhihu_search.SearchUnavailable(), Exception)


if __name__ == "__main__":
    unittest.main()
