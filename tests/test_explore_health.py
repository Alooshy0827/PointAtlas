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
from backend.agents import narration_audit, point_vision, zhida_narrator, zhihu_search


class StartupChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_ZHIHU_CLI": sys.executable}, clear=True))
        self.cli = self.enterContext(patch.object(subprocess, "run"))
        self.allowed = self.enterContext(patch.object(zhihu_search, "cli_available", return_value=True))
        self.api = self.enterContext(patch.object(zhihu_search, "api_available", return_value=False))
        self.local = self.enterContext(patch.object(point_vision, "available", return_value=False))
        self.enterContext(patch.object(narration_audit, "last_qwen_audit", None))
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

    async def test_moderation_only_probes_the_enabled_qwen_review_channel(self):
        self.allowed.return_value = False
        os.environ.update(DEEPSEEK_API_KEY="fixture-private", OLLAMA_LLM_MODEL="fixture-private",
                          POINTATLAS_MODERATION_OFFLINE="0", POINTATLAS_MODERATION_FORCE_READY="1")
        with patch.object(httpx, "AsyncClient") as network:
            for provider, key, audit, workspace in (
                ("zhida", "fixture-private", "true", ""), ("qwen", "", "true", ""),
                ("qwen", "fixture-private", "off", ""), ("qwen", "fixture-private", "true", "bad !"),
                ("bailian", "bad key", "true", ""),
            ):
                os.environ.update(POINTATLAS_FOLLOWUP_PROVIDER=provider, POINTATLAS_QWEN_TEXT_API_KEY=key,
                                  POINTATLAS_NARRATION_AUDIT=audit, POINTATLAS_QWEN_TEXT_WORKSPACE=workspace)
                self.assertEqual((await self.health())["moderation"], "offline")
            network.assert_not_called()

    async def test_moderation_reuses_workspace_and_coalesces_public_health_requests(self):
        self.allowed.return_value = False
        os.environ.update(POINTATLAS_FOLLOWUP_PROVIDER="bailian", POINTATLAS_QWEN_TEXT_WORKSPACE="demo",
                          POINTATLAS_QWEN_TEXT_MODEL="fixture-private-model", DASHSCOPE_API_KEY="fixture-private")
        received = []

        def reply(request):
            received.append(request)
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                         "message": {"content": '{"pass":true}'}}]})

        client = httpx.AsyncClient
        with patch.object(httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(reply), **kw)):
            results = await asyncio.gather(*(self.health() for _ in range(8)))
            for data in results:
                self.assertEqual((data["moderation"], data["moderation_reason"]), ("ready", "qwen"))
            for value in ("1", "TRUE", " yes ", "on"):
                os.environ["POINTATLAS_MODERATION_OFFLINE"] = value
                data = await self.health()
                self.assertEqual((data["moderation"], data["moderation_reason"]), ("offline", "forced"))
            os.environ.update(POINTATLAS_MODERATION_OFFLINE="0", POINTATLAS_NARRATION_AUDIT="false")
            self.assertEqual((await self.health())["moderation"], "offline")
        self.assertEqual(len(received), 1)
        request = received[0]
        self.assertEqual(request.url.host, "demo.cn-beijing.maas.aliyuncs.com")
        self.assertEqual(request.headers["authorization"], "Bearer fixture-private")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "fixture-private-model")
        self.assertLessEqual(body["max_tokens"], 32)
        self.assertEqual(body["messages"], [{"role": "user", "content": explore_health.ModerationHealth._PROMPT}])

    async def test_moderation_fails_closed_on_malformed_rejected_or_unavailable_probe(self):
        self.allowed.return_value = False
        os.environ.update(POINTATLAS_FOLLOWUP_PROVIDER="qwen", POINTATLAS_QWEN_TEXT_API_KEY="fixture-private")
        failures = [OSError("fixture-private"), zhida_narrator.ZhidaUnavailable(),
                    {"pass": False}, {"pass": "true"}, {"pass": 1}, {}]
        with patch.object(zhida_narrator, "_request_qwen_followup", side_effect=failures):
            data = await self.health()
            self.assertEqual((data["moderation"], data["moderation_reason"]), ("offline", "unavailable"))
            for _ in failures[1:]:
                self.assertEqual((await explore_health.ModerationHealth().check())["moderation"], "offline")

    async def test_cancelled_page_cannot_restart_a_paid_probe_and_timeout_is_cached(self):
        os.environ.update(POINTATLAS_FOLLOWUP_PROVIDER="qwen", POINTATLAS_QWEN_TEXT_API_KEY="fixture-private")
        entered = asyncio.Event()

        async def slow(*args, **kwargs):
            entered.set()
            await asyncio.Future()

        check = explore_health.ModerationHealth()
        check._TIMEOUT = 0.05
        with patch.object(zhida_narrator, "_request_qwen_followup", side_effect=slow) as request:
            first = asyncio.create_task(check.check())
            await asyncio.wait_for(entered.wait(), 1)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertEqual((await asyncio.wait_for(check.check(), 1))["moderation"], "offline")
            request.side_effect = None
            request.return_value = {"pass": True}
            self.assertEqual((await check.check())["moderation"], "offline")
            request.assert_awaited_once()
            check._probe_status = (check._probe_status[0] - 9, False)
            self.assertEqual((await check.check())["moderation"], "ready")

    async def test_recent_review_rejection_counts_as_online_but_failure_invalidates_it(self):
        self.allowed.return_value = False
        os.environ.update(POINTATLAS_FOLLOWUP_PROVIDER="qwen", POINTATLAS_QWEN_TEXT_API_KEY="fixture-private")
        with patch.object(zhida_narrator, "_request_qwen_followup") as probe, patch.object(
                narration_audit, "_request_qwen_followup", side_effect=[{"pass": False}, TimeoutError()]) as audit:
            for status in ("ready", "offline"):
                await narration_audit.audit_narration_llm("春天树叶变绿了。", narration="excerpt")
                self.assertEqual((await self.health())["moderation"], status)
            self.assertEqual(audit.await_count, 2)
            probe.assert_not_awaited()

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
