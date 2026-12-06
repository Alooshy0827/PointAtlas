"""陪伴闲聊回归：意图路由 + 后端安全口径 + 优雅降级。

覆盖：
  - social.chat 规则命中（情绪/社交），且不误伤既有指令/问答
  - CHAT 全状态可用（应用层处理，不进状态机）
  - scheduler.companion_chat：输入拦截 / 输出审查 / LLM 失败不吓孩子
"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import intent as intent_mod
from app.state import State
from backend import scheduler as sched_mod
from backend.agents import content_safety, dialogue


class TestChatIntent(unittest.TestCase):
    def test_emotion_and_social_hit_chat(self):
        for text in ("我不开心", "我好害怕", "陪我聊天", "好无聊",
                     "你是谁", "你在干嘛", "我今天真开心"):
            d = intent_mod.decide(text, State.S4)
            self.assertIs(d.intent, intent_mod.Intent.CHAT, text)

    def test_existing_routes_unchanged(self):
        cases = {
            "下一页": intent_mod.Intent.PAGE_NEXT,
            "再讲一遍": intent_mod.Intent.REPEAT,
            "为什么小猪在哭": intent_mod.Intent.ASK,
            "你好": intent_mod.Intent.GREET,
            "慢一点": intent_mod.Intent.SLOWER,
            "讲吧": intent_mod.Intent.CONFIRM,
        }
        for text, want in cases.items():
            d = intent_mod.decide(text, State.S4)
            self.assertIs(d.intent, want, text)

    def test_chat_allowed_every_state(self):
        for st in State:
            self.assertIn(intent_mod.Intent.CHAT, intent_mod.ALLOWED[st], st)

    def test_negation_not_chat(self):
        d = intent_mod.decide("不要翻页", State.S4)
        self.assertIsNot(d.intent, intent_mod.Intent.CHAT)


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