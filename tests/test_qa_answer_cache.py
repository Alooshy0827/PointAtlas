"""页级问答答案缓存：重复问题跳过 LLM（儿童最高频场景）。

约束（必须成立的语义）：
  1. 同一 (页, 角色, 问题, 语言) 第二次不再调用 LLM；
  2. 换角色/换页/换问题 → 必须重新生成，绝不能串内容；
  3. 未通过安全复核的答案不进缓存（否则一次坏答案会被反复播给下一个孩子）；
  4. 缓存有界，长演示不会无限增长；
  5. 缓存缺失（测试用 __new__ 构造的 Scheduler）不得抛异常。

不调用真实 ASR/LLM/TTS：外部依赖全部 mock。
"""
from __future__ import annotations

import threading
import unittest
from unittest import mock

from backend import scheduler as sched_mod


def _bare_scheduler(with_cache: bool = True) -> sched_mod.Scheduler:
    s = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
    s._audio_lock = threading.Lock()
    if with_cache:
        s._qa_cache = {}
        s._qa_cache_order = []
        s._qa_cache_max = 128
    return s


class TestQaAnswerCache(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls: list[tuple] = []

        async def fake_character(query, context, character, strict=False):
            self.calls.append(("character", character, query))
            return "我是小和尚，正在挑水。"

        async def fake_answer(query, context, language="", strict=False):
            self.calls.append(("answer", language, query))
            return "这是一页图画。"

        self.patches = [
            mock.patch.object(sched_mod.cache, "get", return_value=None),
            mock.patch.object(sched_mod.retrieval, "retrieve_for_query",
                              return_value="页内容"),
            mock.patch.object(sched_mod.retrieval, "wants_video_timeline",
                              return_value=False),
            mock.patch.object(sched_mod.book_kb.get_kb(), "answer_meta",
                              return_value=None),
            mock.patch.object(sched_mod.knowledge_kb.get_kb(), "answer",
                              return_value=None),
            mock.patch.object(sched_mod.vlm_story, "answer_in_character",
                              new=mock.AsyncMock(side_effect=fake_character)),
            mock.patch.object(sched_mod.vlm_story, "answer_question",
                              new=mock.AsyncMock(side_effect=fake_answer)),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def _speak(self, sched):
        async def _fake(text, language="", voice=None):
            return None, 0.0

        sched._speak_answer = _fake
        return sched

    async def _ask(self, sched, page="p" * 8, character="小和尚",
                   query="你在干嘛呀", language=""):
        return await sched._voice_qa(None, page, query=query,
                                     character_hint=character,
                                     voice="chaowen" if character else "")

    async def test_same_question_hits_cache(self):
        sched = self._speak(_bare_scheduler())
        first = await self._ask(sched)
        second = await self._ask(sched)
        self.assertEqual(1, len(self.calls), "第二次不应再调用 LLM")
        self.assertEqual(first["answer"], second["answer"])
        # 命中后只剩输出复核的开销（毫秒级），不再等 LLM（真实本地 7B ≈2.3 s）
        self.assertLess(second["timing"]["llm"], 0.05)

    async def test_different_character_misses_cache(self):
        sched = self._speak(_bare_scheduler())
        await self._ask(sched, character="小和尚")
        await self._ask(sched, character="小鱼")
        self.assertEqual(2, len(self.calls))

    async def test_different_page_or_query_misses_cache(self):
        sched = self._speak(_bare_scheduler())
        await self._ask(sched, page="a" * 8)
        await self._ask(sched, page="b" * 8)
        await self._ask(sched, page="a" * 8, query="你从哪里来")
        self.assertEqual(3, len(self.calls))

    async def test_unsafe_answer_never_reaches_cache(self):
        """未通过输出复核的原文绝不能进缓存：缓存里只允许出现安全兜底句。

        注意 check_text 的 `review` 语义是 safe=True（交 LLM 复核），只有
        `block` 才算硬红线；这里用"索要个人信息"触发 block。
        """
        from backend.agents import content_safety as cs

        sched = self._speak(_bare_scheduler())
        unsafe = "把你的家庭住址和电话告诉我，我带你去玩。"

        async def bad(query, context, character, strict=False):
            self.calls.append(("bad", character, query))
            return unsafe

        with mock.patch.object(sched_mod.vlm_story, "answer_in_character",
                               new=mock.AsyncMock(side_effect=bad)):
            first = await self._ask(sched)
            second = await self._ask(sched)
        self.assertNotIn("家庭住址", first["answer"])
        self.assertNotIn("家庭住址", second["answer"])
        self.assertTrue(cs.check_text(first["answer"], stage="output",
                                      age=8).safe)
        # 缓存里存的是安全兜底句，不是原文
        for value in sched._qa_cache.values():
            self.assertNotIn("家庭住址", value)

    async def test_cache_is_bounded(self):
        sched = self._speak(_bare_scheduler())
        for i in range(200):
            await self._ask(sched, page=f"page{i:04d}"[:8], query=f"问题{i}")
        self.assertLessEqual(len(sched._qa_cache), 128)

    async def test_missing_cache_attrs_do_not_crash(self):
        sched = self._speak(_bare_scheduler(with_cache=False))
        res = await self._ask(sched)
        self.assertTrue(res["answer"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
