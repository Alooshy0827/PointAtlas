"""陪伴闲聊的输入审查、输出审查、降级与历史。"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import scheduler as sched_mod
from backend.agents import content_safety, dialogue


class TestCompanionChat(unittest.TestCase):
    def setUp(self):
        self.sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)

    def _run(self, text):
        return asyncio.run(self.sched.companion_chat(text, session_id="t_chat"))

    def test_normal_reply_and_history(self):
        with mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               return_value="我在这儿呢，想聊什么都可以"), \
             mock.patch.object(self.sched, "_speak_answer",
                               return_value=("/tmp/a.wav", 0.1)), \
             mock.patch.object(sched_mod.dialogue, "append") as ap, \
             mock.patch.object(sched_mod.dialogue, "recent", return_value=[]), \
             mock.patch.object(sched_mod.dialogue, "history_text", return_value=""):
            res = self._run("我有点无聊")
        self.assertEqual(res["answer"], "我在这儿呢，想聊什么都可以")
        self.assertFalse(res["blocked"])
        self.assertEqual(ap.call_args.kwargs.get("kind"), "chat")

    def test_unsafe_input_blocked_without_llm(self):
        care = content_safety.check_text("我想伤害自己", stage="input")
        with mock.patch.object(sched_mod.vlm_story, "companion_reply") as llm, \
             mock.patch.object(self.sched, "_speak_answer",
                               return_value=(None, 0.0)):
            res = self._run("我想伤害自己")
        llm.assert_not_called()
        if care.action in ("block", "care", "privacy"):
            self.assertTrue(res["blocked"])
            self.assertTrue(res["answer"])

    def test_unsafe_output_replaced(self):
        with mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               return_value="你可以去碰插座"), \
             mock.patch.object(self.sched, "_speak_answer",
                               return_value=(None, 0.0)), \
             mock.patch.object(sched_mod.dialogue, "append"), \
             mock.patch.object(sched_mod.dialogue, "recent", return_value=[]), \
             mock.patch.object(sched_mod.dialogue, "history_text", return_value=""):
            res = self._run("插座是什么")
        self.assertNotIn("插座", res["answer"].replace("插座是什么", ""))
        self.assertTrue(res["answer"])

    def test_llm_failure_gentle(self):
        with mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               side_effect=RuntimeError("ollama down")), \
             mock.patch.object(self.sched, "_speak_answer",
                               return_value=(None, 0.0)), \
             mock.patch.object(sched_mod.dialogue, "append"), \
             mock.patch.object(sched_mod.dialogue, "recent", return_value=[]), \
             mock.patch.object(sched_mod.dialogue, "history_text", return_value=""):
            res = self._run("陪我聊天")
        self.assertIn("走神", res["answer"])
        self.assertFalse(res["blocked"])

    def test_empty_text_noop(self):
        res = self._run("   ")
        self.assertEqual(res["answer"], "")


class TestChatHistory(unittest.TestCase):
    """R11：陪伴聊天必须拿到上一轮 chat，且 page/recall 事件不挤占名额。"""

    def _run(self, texts, extra_turns=()):
        seen = []

        def reply(text, history=""):
            seen.append(history)
            return "我在听呢"

        sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(dialogue, "SESSION_ROOT", Path(td)), \
             mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               side_effect=reply), \
             mock.patch.object(sched, "_speak_answer",
                               return_value=(None, 0.0)):
            for turn in extra_turns:
                dialogue.append("t_chat", **turn)
            for text in texts:
                asyncio.run(sched.companion_chat(text, session_id="t_chat"))
        return seen

    def test_second_chat_sees_previous_chat(self):
        seen = self._run(["今天去公园", "刚才去哪里"])
        self.assertNotIn("今天去公园", seen[0])
        self.assertIn("今天去公园", seen[1],
                      "第二轮必须带上上一轮聊天内容")

    def test_page_events_do_not_crowd_out_chat(self):
        events = [{"kind": "page", "page_id": f"p{i}", "query": "",
                   "answer": "翻页故事"} for i in range(5)]
        seen = self._run(["今天去公园", "刚才去哪里"], extra_turns=events)
        self.assertIn("今天去公园", seen[1])

    def test_blocked_chat_never_returns_to_context(self):
        blocked = {"kind": "chat", "query": "我的手机号是13800000000",
                   "answer": "这个我们不在聊天里说", "blocked": True,
                   "history_eligible": False, "source": "blocked"}
        seen = self._run(["刚才聊了什么"], extra_turns=[blocked])
        self.assertNotIn("13800000000", seen[0],
                         "被拦截的隐私原文不得因聊天多轮而回流")

    def test_identity_question_drops_book_history(self):
        """开机问“你叫什么”不能带上一次绘本的问答历史。"""
        seen = self._run(["小兔子在草地上跑", "刚才聊了什么", "你叫什么"])
        self.assertIn("小兔子", seen[1], "普通聊天仍要带上下文")
        self.assertEqual(seen[2], "",
                         "自我介绍/身份问题必须清空历史")


if __name__ == "__main__":
    unittest.main()