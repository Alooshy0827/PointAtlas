"""本地字典与讲解降级。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import char_dict


class TestLocalCharDict(unittest.TestCase):
    """本地字典：写一次、读多次；读不到不猜。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_path = char_dict.PATH
        char_dict.PATH = Path(self.tmp.name) / "char_dict.json"
        char_dict._CACHE = None

    def tearDown(self):
        char_dict.PATH = self._old_path
        char_dict._CACHE = None
        self.tmp.cleanup()

    def test_put_then_get_persists(self):
        self.assertEqual(char_dict.get("布"), "")
        char_dict.put("布", "布能做衣服。")
        char_dict._CACHE = None          # 模拟重启：重新从磁盘读
        self.assertEqual(char_dict.get("布"), "布能做衣服。")

    def test_fallback_never_empty(self):
        char_dict.put("布", "")
        self.assertTrue(char_dict.fallback("布"))


class TestSchedulerExplain(unittest.TestCase):
    """解释来源：字典命中零延迟；LLM 不可用时给兜底句、不落盘。"""

    def _sched(self):
        import asyncio
        from backend import scheduler as sched_mod
        return asyncio, sched_mod.Scheduler()

    def test_dict_hit_skips_llm(self):
        asyncio, sched = self._sched()
        with mock.patch.object(char_dict, "get", return_value="布能做衣服。"), \
                mock.patch("backend.agents.vlm_story.explain_char") as gen:
            res = asyncio.run(sched.explain_char("布"))
        self.assertEqual(res["source"], "dict")
        self.assertEqual(res["explanation"], "布能做衣服。")
        gen.assert_not_called()

    def test_llm_failure_falls_back_without_caching(self):
        asyncio, sched = self._sched()
        with mock.patch.object(char_dict, "get", return_value=""), \
                mock.patch.object(char_dict, "put") as put, \
                mock.patch("backend.agents.vlm_story.explain_char",
                           side_effect=RuntimeError("offline")):
            res = asyncio.run(sched.explain_char("布"))
        self.assertEqual(res["source"], "fallback")
        self.assertTrue(res["explanation"])
        put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
