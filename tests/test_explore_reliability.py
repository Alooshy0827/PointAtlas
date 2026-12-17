"""Offline regressions for session cleanup, public HTTP policies and service failures."""
import asyncio
from collections import OrderedDict
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import httpx

from backend import explore_http, explore_routes, explore_web, zhihu_oauth
from backend.agents import point_vision, zhihu_api, zhihu_search


class PublicSurface(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = explore_web.create_app()
        self.addCleanup(self.app.state.sessions.close)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"))

    async def test_pagehide_release_is_idempotent_and_only_closes_its_own_session(self):
        sessions = self.app.state.sessions
        path = "/api/explore/session"
        survivor = sessions.create()
        self.assertEqual((await self.client.delete(path)).status_code, 401)
        for turn in range(50):
            token = (await self.client.post(path)).json()["token"]
            session = sessions.entries[token]
            if turn % 2:
                result = await self.client.delete(path, headers={"Authorization": "Bearer " + token})
            else:
                result = await self.client.post(path + "/release", json={"token": token})
            self.assertEqual((result.status_code, result.content), (204, b""))
            self.assertTrue(session.closed)
            self.assertEqual(list(sessions.entries), [survivor])
        self.assertEqual((await self.client.post(path + "/release", json={"token": token})).status_code, 204)
        self.assertNotIn(survivor, (await self.client.post(path + "/release", json={"wrong": survivor})).text)
        self.assertFalse(sessions.entries[survivor].closed)

    async def test_limits_share_point_stream_bucket_and_allow_cleanup(self):
        path = "/api/explore/session"
        with patch.dict(explore_http._BUCKETS, {("POST", path): ("session", 1)}):
            token = (await self.client.post(path)).json()["token"]
            limited = await self.client.post(path, headers={"X-Forwarded-For": "203.0.113.4"})
            self.assertEqual(limited.status_code, 429)
            self.assertIn(int(limited.headers["retry-after"]), range(1, 61))
            self.assertEqual((await self.client.post(path + "/release", json={"token": token})).status_code, 204)
        budgets = explore_http.RequestBudget()
        request = Mock(method="POST")
        request.url.path = "/api/explore/point"
        for _ in range(60):
            self.assertEqual(budgets.retry_after(request), 0)
        request.url.path += "/stream"
        self.assertGreater(budgets.retry_after(request), 0)
        request.client.host = "another"
        self.assertEqual(budgets.retry_after(request), 0)

    async def test_error_logs_never_contain_request_secrets(self):
        with self.assertLogs(explore_web.LOG, level="INFO") as log:
            response = await self.client.get("/api/explore/memory?secret=not-for-logs",
                                             headers={"Authorization": "Bearer test-private-token"})
        self.assertEqual(response.status_code, 401)
        self.assertIn("route=/api/explore/memory", log.output[0])
        self.assertNotIn("not-for-logs", str(log.output))
        self.assertNotIn("test-private-token", str(log.output))

    async def test_static_compression_validators_and_private_responses(self):
        css = await self.client.get("/assets/explore.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(css.headers["content-encoding"], "gzip")
        self.assertIn("must-revalidate", css.headers["cache-control"])
        repeat = await self.client.get("/assets/explore.css", headers={"If-None-Match": css.headers["etag"]})
        self.assertEqual((repeat.status_code, repeat.content), (304, b""))
        for name in ("kuai-le.css", "ZCOOLKuaiLe-ui.woff2", "ZCOOLKuaiLe-extra.woff2"):
            self.assertEqual((await self.client.get("/assets/" + name)).status_code, 200)
        with patch.object(explore_web, "marquee_installed", return_value=False):
            main = await self.client.get("/explore-page")
            self.assertIn('data-segmentation="off"', main.text)
        self.assertIn("script-src 'self'", main.headers["content-security-policy"])
        self.assertEqual(main.headers["cache-control"], "no-store")
        self.assertEqual((await self.client.head("/?code=ignore")).status_code, 200)
        with patch.object(zhihu_search, "cli_available", return_value=False), \
                patch.dict(os.environ, POINTATLAS_MODERATION_OFFLINE="1"):
            health = await self.client.get("/api/explore/health")
        self.assertEqual(health.json()["app"], "ok")
        self.assertEqual(health.json()["moderation"], "offline")
        self.assertEqual(health.headers["cache-control"], "no-store")
        self.assertNotIn("content-encoding", health.headers)
        self.assertEqual((await self.client.get("/api/health")).status_code, 404)

    async def test_favorites_are_isolated_and_cleared_on_logout(self):
        store = self.app.state.zhihu_oauth
        path = "/api/oauth/zhihu/"
        config = zhihu_oauth.OAuthConfig("app", "key", "uri", "secret")
        async def fetch(config, token, limit):
            await asyncio.sleep(.01)
            return [{"title": "条目" + token}]
        with patch.object(explore_web, "load_oauth_config", return_value=config), \
                patch.object(explore_web, "fetch_user_recent_favorites", side_effect=fetch) as upstream:
            for account in ("A", "B"):
                sid = store.create_session(account, 600, {})
                self.client.cookies.set(zhihu_oauth.SESSION_COOKIE, sid)
                results = await asyncio.gather(*(self.client.get(path + "me") for _ in range(3)))
                for result in results:
                    self.assertEqual(result.json()["favorites"], [{"title": "条目" + account}])
                await self.client.post(path + "logout")
                self.assertEqual((await self.client.get(path + "me")).json()["favorites"], [])
            self.assertEqual(upstream.await_count, 2)


class Resilience(unittest.IsolatedAsyncioTestCase):
    async def test_retry_get_only_on_transient_failures(self):
        req = httpx.Request("GET", "https://test.invalid/")
        ok = httpx.Response(200, request=req, json={"Code": 0, "Data": []})
        with patch.object(zhihu_api, "current", return_value="dummy"), patch.object(zhihu_api, "note_valid"):
            for error in (httpx.ReadTimeout("slow"), httpx.Response(503, request=req)):
                with patch.object(httpx.AsyncClient, "get", side_effect=[error, ok]) as get:
                    self.assertEqual(await zhihu_api.search("松果"), [])
                    self.assertEqual(get.await_count, 2)
            with patch.object(httpx.AsyncClient, "get", return_value=httpx.Response(429, request=req)) as get:
                with self.assertRaises(zhihu_api.ApiUnavailable):
                    await zhihu_api.search("树叶")
                self.assertEqual(get.await_count, 1)

    async def test_hot_list_requests_share_one_cold_fetch(self):
        async def slow(limit):
            await asyncio.sleep(.01)
            return []
        with patch.object(zhihu_search, "_hot_cache", None), patch.object(zhihu_search, "_hot_lock", asyncio.Lock()), \
                patch.object(zhihu_search, "cli_available", return_value=True), \
                patch.object(zhihu_search, "api_available", return_value=False), \
                patch.object(zhihu_search, "_hot_via_cli", side_effect=slow) as upstream:
            results = await asyncio.gather(*(zhihu_search.fetch_hot_inspirations() for _ in range(3)))
            self.assertTrue(all(cards == results[0] for cards in results))
            self.assertEqual(upstream.await_count, 1)

    async def test_search_only_caches_successful_results_and_returns_copies(self):
        cache = OrderedDict()
        with patch.object(zhihu_search, "_post_cache", cache), \
                patch.object(zhihu_search, "_fetch_posts", side_effect=[
                    zhihu_search.SearchUnavailable(), [{"Title": "松果"}], [{"Title": "新结果"}]]) as fetch:
            with self.assertRaises(zhihu_search.SearchUnavailable):
                await zhihu_search.search_posts("松果")
            posts = await zhihu_search.search_posts("松果")
            posts[0]["Title"] = "污染"
            self.assertEqual((await zhihu_search.search_posts("松果"))[0]["Title"], "松果")
            self.assertEqual(fetch.await_count, 2)
            key = next(iter(cache))
            cache[key] = (0, cache[key][1])
            self.assertEqual((await zhihu_search.search_posts("松果"))[0]["Title"], "新结果")

    def test_legacy_cloud_key_and_oauth_priority(self):
        with patch.dict(os.environ, {"POINTATLAS_ZHIHU_ACCESS_SECRET": "preferred", "ZHIHU_ACCESS_SECRET": "legacy",
                                     "DEEPSEEK_API_KEY": "placeholder", "DEEPSEEK_VLM_MODEL": "custom"}, clear=True):
            self.assertEqual(zhihu_oauth.load_oauth_config().access_secret, "preferred")
            del os.environ["POINTATLAS_ZHIHU_ACCESS_SECRET"]
            os.environ["POINTATLAS_ZHIHU_ACCESS_SECRETS"] = "first,second"
            self.assertEqual(zhihu_oauth.load_oauth_config().access_secret, "first")
            del os.environ["POINTATLAS_ZHIHU_ACCESS_SECRETS"]
            self.assertEqual(zhihu_oauth.load_oauth_config().access_secret, "legacy")
            self.assertEqual(point_vision._cloud_vision_config("deepseek")[1], "custom")

    def test_narration_keeps_literal_author_references(self):
        text = "作者不详的画作，创作者写下了什么？"
        data = {"narration": "zhida", "sources": [{"author": "阿禾"}]}
        self.assertEqual(explore_routes._strip_author_for_speech(text, data), text)

    def test_watchdog_recovers_only_the_owned_process_and_stops_on_shutdown(self):
        vision = point_vision
        first, second = Mock(), Mock()
        first.poll.return_value = second.poll.return_value = None
        with tempfile.TemporaryDirectory() as d, patch.object(vision, "ROOT", Path(d)), \
                patch.object(vision.Path, "is_file", return_value=True), patch.object(vision.socket, "socket"), \
                patch.object(vision.httpx, "Client") as client, patch.object(vision, "_CHECK_INTERVAL", .01), \
                patch.object(vision.subprocess, "Popen", side_effect=[first, second]) as start:
            client.return_value.__enter__.return_value.get.return_value.status_code = 200
            with self.assertLogs(vision.LOG, level="WARNING"), vision.local_model():
                self.assertTrue(vision.available())
                first.poll.return_value = 9
                for _ in range(200):
                    if vision.available():
                        break
                    time.sleep(.005)
                self.assertTrue(vision.available())
                self.assertEqual(start.call_count, 2)
            second.terminate.assert_called_once()
            self.assertFalse(vision.available())
