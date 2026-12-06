"""R01 / R11：模型边界的历史安全与 chat 上下文回归。

不调用真实 ASR/LLM/TTS；断言的是**最终送进模型的 context**，
而不是 API 返回的拒答话术。
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import scheduler as sched_mod
from backend.agents import dialogue


class TestQaHistorySafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_root = dialogue.SESSION_ROOT
        dialogue.SESSION_ROOT = Path(self.tmp.name)
        self.sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        self.captured = []

    def tearDown(self):
        dialogue.SESSION_ROOT = self._old_root
        self.tmp.cleanup()

    async def _fake_llm(self, query, context, *args, **kwargs):
        self.captured.append(context)
        return "好的，这是回答"

    async def _fake_speak(self, text):
        return None, 0.0

    def _patches(self, queries):
        it = iter(queries)
        return [
            mock.patch("backend.agents.speech.transcribe_text",
                       side_effect=lambda _p: (next(it), "cpu")),
            mock.patch.object(sched_mod.retrieval, "retrieve_for_query",
                              return_value="页内容"),
            mock.patch.object(sched_mod.book_kb.get_kb(), "answer_meta",
                              return_value=None),
            mock.patch.object(sched_mod.knowledge_kb.get_kb(), "answer",
                              return_value=None),
            mock.patch.object(sched_mod.vlm_story, "answer_question",
                              new=mock.AsyncMock(side_effect=self._fake_llm)),
            mock.patch.object(sched_mod, "_find_video", return_value=None),
            mock.patch.object(sched_mod.cache, "get", return_value=None),
        ]

    async def test_blocked_query_not_in_next_model_context(self):
        self.sched._speak_answer = self._fake_speak
        patches = self._patches([
            "我的手机号是13800138000",
            "他在干嘛",
        ])
        for p in patches:
            p.start()
        try:
            first = await self.sched.voice_qa(
                "fake.wav", "p1", session_id="s1")
            second = await self.sched.voice_qa(
                "fake.wav", "p1", session_id="s1")
        finally:
            for p in patches:
                p.stop()

        self.assertTrue(first.get("blocked"))
        self.assertEqual(len(self.captured), 1)
        self.assertNotIn("13800138000", self.captured[0])
        self.assertTrue(self.captured[0])
        self.assertFalse(second.get("blocked"))

        turns = dialogue.recent_qa("s1", 10)
        self.assertEqual(len(turns), 2)
        self.assertTrue(turns[0].get("blocked"))
        self.assertFalse(turns[0].get("history_eligible"))
        self.assertTrue(turns[1].get("history_eligible"))

    async def test_legacy_blocked_turn_does_not_leak(self):
        # 旧格式：没有 blocked/history_eligible，只有原始 query 和 source。
        dialogue.append("s2", kind="qa", query="我的手机号是13800138000",
                        answer="记住啦", source="blocked")
        dialogue.append("s2", kind="qa", query="他在干嘛", answer="在扶乌龟",
                        source="llm")
        self.sched._speak_answer = self._fake_speak
        patches = self._patches(["然后呢"])
        for p in patches:
            p.start()
        try:
            await self.sched.voice_qa("fake.wav", "p1", session_id="s2")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(len(self.captured), 1)
        self.assertNotIn("13800138000", self.captured[0])
        self.assertIn("他在干嘛", self.captured[0])


class TestCompanionChatContext(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_root = dialogue.SESSION_ROOT
        dialogue.SESSION_ROOT = Path(self.tmp.name)
        self.sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        self.histories = []

    def tearDown(self):
        dialogue.SESSION_ROOT = self._old_root
        self.tmp.cleanup()

    async def _fake_reply(self, text, history="", *args, **kwargs):
        self.histories.append(history)
        return "我在听呢"

    async def _fake_speak(self, text):
        return None, 0.0

    async def test_previous_chat_is_visible(self):
        self.sched._speak_answer = self._fake_speak
        with mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               new=mock.AsyncMock(side_effect=self._fake_reply)):
            await self.sched.companion_chat("今天去公园", session_id="c1")
            await self.sched.companion_chat("刚才去哪里", session_id="c1")
        self.assertEqual(len(self.histories), 2)
        self.assertIn("今天去公园", self.histories[1])

    async def test_blocked_chat_not_in_history(self):
        self.sched._speak_answer = self._fake_speak
        with mock.patch.object(sched_mod.vlm_story, "companion_reply",
                               new=mock.AsyncMock(side_effect=self._fake_reply)):
            blocked = await self.sched.companion_chat(
                "我的手机号是13800138000", session_id="c2")
            await self.sched.companion_chat("陪我聊天", session_id="c2")
        self.assertTrue(blocked.get("blocked"))
        self.assertNotIn("13800138000", self.histories[-1])


if __name__ == "__main__":
    unittest.main()
