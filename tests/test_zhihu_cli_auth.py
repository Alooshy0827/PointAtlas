"""Offline cases for the official CLI's local and upstream auth errors."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import zhihu_search as zs


def cli_result(payload, exit_code=3):
    proc = SimpleNamespace(returncode=exit_code, communicate=AsyncMock(
        return_value=(json.dumps(payload).encode(), b"")))
    return patch.object(zs.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))


class CliAuthTest(unittest.IsolatedAsyncioTestCase):
    async def test_search_and_hot_classify_auth_before_nonzero_exit(self):
        cases = [
            ({"ok": False, "error": {"code": "AUTH_REQUIRED", "message": "private"}}, "cli_unconfigured"),
            ({"ok": False, "error": {"code": "KEYCHAIN_UNAVAILABLE"}}, "cli_keychain_unavailable"),
            ({"ok": False, "error": {"code": "AUTH_INVALID"}}, "cli_unauthorized"),
            ({"Code": 20001}, "cli_unauthorized"),
        ]
        for payload, reason in cases:
            for call, arg in ((zs._search_via_cli, "茶杯"), (zs._hot_via_cli, 3)):
                with self.subTest(call=call.__name__, reason=reason), cli_result(payload):
                    with self.assertRaises(zs.SearchUnavailable) as error:
                        await call(arg)
                    self.assertTrue(error.exception.auth)
                    self.assertEqual(str(error.exception), reason)

    async def test_missing_cli_auth_uses_configured_api_without_writing_credentials(self):
        rows = [{"Title": "茶杯"}]
        with (cli_result({"ok": False, "error": {"code": "AUTH_REQUIRED"}}),
              patch.object(zs, "api_available", return_value=True),
              patch.object(zs, "cli_available", return_value=True),
              patch.object(zs, "mark_cli_down") as cooldown,
              patch.object(zs, "repair_cli") as repair,
              patch.object(zs, "api_search", return_value=rows) as api):
            self.assertEqual(await zs._fetch_posts("茶杯"), rows)
            cooldown.assert_called_once_with(auth=True)
            repair.assert_not_awaited()
            api.assert_awaited_once_with("茶杯", count=8)

    async def test_network_failure_is_not_auth_and_success_still_returns_items(self):
        with cli_result({"ok": False, "error": {"code": "NETWORK_ERROR"}}):
            with self.assertRaises(zs.SearchUnavailable) as error:
                await zs._search_via_cli("茶杯")
            self.assertFalse(error.exception.auth)
        rows = [{"Title": "茶杯"}]
        with cli_result({"Code": 0, "Data": {"Items": rows}}, 0):
            self.assertEqual(await zs._search_via_cli("茶杯"), rows)


if __name__ == "__main__":
    unittest.main()
