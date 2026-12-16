"""Local startup checks. All CLI responses and cloud settings are fixtures."""
import asyncio
import json
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import httpx

from backend import explore_health, explore_web
from backend.agents import point_vision, zhihu_search


class StartupChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_ZHIHU_CLI": sys.executable}, clear=True))
        self.cli = self.enterContext(patch.object(subprocess, "run"))
        self.allowed = self.enterContext(patch.object(zhihu_search, "cli_available", return_value=True))
        self.api = self.enterContext(patch.object(zhihu_search, "api_available", return_value=False))
        self.local = self.enterContext(patch.object(point_vision, "available", return_value=False))
        self.enterContext(patch.object(zhihu_search, "repair_cli", side_effect=AssertionError))
        self.enterContext(patch.object(zhihu_search, "api_search", side_effect=AssertionError))
        app = explore_web.create_app()
        self.addCleanup(app.state.sessions.close)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"))

    def reply(self, data, code=0):
        self.cli.return_value = subprocess.CompletedProcess([], code, json.dumps(data).encode())

    async def health(self):
        response = await self.client.get("/api/explore/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("fixture-private", response.text)
        self.assertNotIn(sys.executable, response.text)
        data = response.json()
        self.assertEqual(data["app"], "ok")
        self.assertIsInstance(data["uptime"], int)
        return data

    async def test_cli_zero_exit_without_credentials_and_api_fallback(self):
        self.reply({"ok": True, "environment_set": False, "keychain": "not_found",
                    "verification": "unknown", "message": "fixture-private"})
        results = await asyncio.gather(*(self.health() for _ in range(8)))
        for data in results:
            self.assertEqual((data["zhihu"], data["zhihu_status"]), ("none", "unavailable"))
        self.api.return_value = True
        data = await self.health()
        self.assertEqual((data["zhihu"], data["zhihu_status"]), ("api", "configured"))
        self.cli.assert_called_once()
        self.assertEqual(self.cli.call_args.args[0], [sys.executable, "auth", "status"])
        options = self.cli.call_args.kwargs
        self.assertLessEqual(options["timeout"], 1.5)
        self.assertEqual((options["stdin"], options["stderr"]), (subprocess.DEVNULL,) * 2)

    async def test_local_credential_presence_does_not_claim_remote_validation(self):
        for env, store in ((True, "not_found"), (False, "found")):
            with self.subTest(env=env):
                self.reply({"ok": True, "environment_set": env, "keychain": store,
                            "verification": "unknown", "masked": "fixture-private"})
                self.assertEqual(await explore_health.SearchHealth().check(),
                                 {"zhihu": "cli", "zhihu_status": "configured"})
        self.allowed.return_value = False
        self.api.return_value = True
        self.assertEqual((await self.health())["zhihu"], "api")
        self.assertEqual(self.cli.call_count, 2)

    async def test_explicit_auth_errors_and_missing_binary(self):
        for code in ("AUTH_REQUIRED", "KEYCHAIN_UNAVAILABLE", "AUTH_INVALID"):
            self.reply({"ok": False, "error": {"code": code, "message": "fixture-private"}}, 3)
            self.assertEqual((await explore_health.SearchHealth().check())["zhihu_status"], "unavailable")
        self.reply({"ok": True, "environment_set": True, "verification": "invalid"})
        self.assertEqual((await explore_health.SearchHealth().check())["zhihu_status"], "unavailable")
        self.cli.reset_mock()
        os.environ["POINTATLAS_ZHIHU_CLI"] = "invalid-relative"
        self.assertEqual((await self.health())["zhihu"], "none")
        self.cli.assert_not_called()

    async def test_cli_does_not_block_the_event_loop(self):
        loop_thread = threading.get_ident()

        def probe(*args, **kwargs):
            self.assertNotEqual(threading.get_ident(), loop_thread)
            return subprocess.CompletedProcess([], 1, b"unsupported")

        self.cli.side_effect = probe
        self.assertEqual((await self.health())["zhihu_status"], "unknown")

    async def test_unknown_probe_and_timeout_expire_then_recheck(self):
        self.cli.side_effect = subprocess.TimeoutExpired("fixture-private", 1)
        check = explore_health.SearchHealth()
        self.assertEqual(await check.check(), {"zhihu": "none", "zhihu_status": "unknown"})
        self.api.return_value = True
        self.assertEqual((await check.check())["zhihu"], "api")
        self.api.return_value = False
        self.cli.side_effect = None
        self.reply({"ok": True})  # Older CLI without the documented state fields.
        self.assertEqual((await explore_health.SearchHealth().check())["zhihu_status"], "unknown")
        self.reply({"ok": True, "environment_set": True})
        check._expires = 0
        self.assertEqual((await check.check())["zhihu"], "cli")

    async def test_local_vision_and_requested_cloud_fallback(self):
        self.allowed.return_value = False
        data = await self.health()
        self.assertEqual((data["vision"], data["vision_issue"]), ("degraded", "local_unavailable"))
        os.environ["POINTATLAS_VISION_PROVIDER"] = "deepseek"
        data = await self.health()
        self.assertEqual((data["vision"], data["vision_issue"]), ("degraded", "cloud_missing"))
        self.local.return_value = True
        data = await self.health()
        self.assertEqual((data["vision"], data["provider"]), ("ready", "local"))

    async def test_cloud_settings_checked_locally_and_never_echoed(self):
        self.allowed.return_value = False
        os.environ.update(POINTATLAS_VISION_PROVIDER="bailian", DASHSCOPE_API_KEY="fixture-private")
        data = await self.health()
        self.assertEqual((data["vision"], data["provider"]), ("configured", "qwen"))
        os.environ["POINTATLAS_QWEN_VISION_WORKSPACE"] = "fixture-private!"
        data = await self.health()
        self.assertEqual((data["vision"], data["vision_issue"]), ("degraded", "cloud_invalid"))
