"""模型预算/并发/provider 抽象（不产生真实云调用）。"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import api_budget
from backend.agents import providers


class TestBudget(unittest.TestCase):
    def test_reserve_commit_release(self):
        with tempfile.TemporaryDirectory() as td:
            led = api_budget.BudgetLedger(Path(td) / "b.json", 10)
            rid = led.reserve(2.5, "chat")
            self.assertEqual(led.snapshot()["remaining_cny"], 7.5)
            led.commit(rid, 2.0)
            snap = led.snapshot()
            self.assertEqual(snap["spent_cny"], 2.0)
            self.assertEqual(snap["remaining_cny"], 8.0)
            rid2 = led.reserve(1.0, "retry")
            led.release(rid2)
            self.assertEqual(led.snapshot()["reserved_cny"], 0.0)

    def test_budget_exceeded(self):
        with tempfile.TemporaryDirectory() as td:
            led = api_budget.BudgetLedger(Path(td) / "b.json", 1)
            with self.assertRaises(api_budget.BudgetExceeded):
                led.reserve(2.0, "image")

    def test_limiter_caps_concurrency(self):
        lim = api_budget.ProviderLimiter(2)
        entered = []
        with lim.slot():
            entered.append(1)
            with lim.slot():
                entered.append(2)
        self.assertEqual(entered, [1, 2])

    def test_async_limiter(self):
        lim = api_budget.ProviderLimiter(1)

        async def go():
            async with lim.async_slot():
                return 1
        self.assertEqual(asyncio.run(go()), 1)


class TestProviders(unittest.TestCase):
    def test_default_local_without_key(self):
        with mock.patch.object(providers, "ARK_API_KEY", ""), \
                mock.patch.dict("os.environ", {"LLM_PROVIDER": "local"}):
            self.assertEqual(providers.chat_provider().name, "local")

    def test_ark_requires_key(self):
        # 只验证缺 Key 的本地拦截，绝不能因为开发机环境里有 Key 就发真实请求。
        with mock.patch.object(providers, "ARK_API_KEY", ""), \
                mock.patch.dict("os.environ", {"ARK_API_KEY": ""}):
            p = providers.ArkChatProvider(api_key="")
            with self.assertRaises(providers.ProviderNotConfigured):
                asyncio.run(p.chat("hi", "ctx"))

    def test_ark_image_not_configured(self):
        with mock.patch.object(providers, "ARK_API_KEY", ""):
            with self.assertRaises(providers.ProviderNotConfigured):
                asyncio.run(providers.ArkImageProvider().generate("x"))

    def test_status_has_budget_and_limits(self):
        s = providers.status()
        self.assertIn("budget", s)
        self.assertLessEqual(s["concurrency"], 20)
        self.assertIn("chat", s["cost_table"])


if __name__ == "__main__":
    unittest.main()
