"""读后回顾回归：意图路由 + 后端本地轨迹回顾 + 路由存在。

覆盖：
  - “刚才讲了什么/回顾一下” → REVIEW；“这一页讲了什么” 仍是 ASK
  - REVIEW 全状态可用（应用层处理，不进状态机）
  - scheduler.recall：按 last_seen 取最近 3 页、按页序讲；
    无摘要/无轨迹都给温暖引导；输出审查兜底
"""
import asyncio
import types
import unittest
from unittest import mock

from app import intent as intent_mod
from app.state import State
from backend import scheduler as sched_mod
from backend.agents.book_memory import BookMemory


def _mem(pages, title="小王子"):
    return BookMemory(book_id="book:x", title=title, pages=pages)


class TestRecallIntent(unittest.TestCase):
    def test_recall_phrases(self):
        for text in ("刚才讲了什么", "我们刚刚读了什么故事", "回顾一下",
                     "复习一下", "我们读过哪些页", "今天读了什么"):
            d = intent_mod.decide(text, State.S3)
            self.assertIs(d.intent, intent_mod.Intent.REVIEW, text)

    def test_page_question_stays_ask(self):
        for text in ("这一页讲了什么", "这页讲了什么", "画面里有谁"):
            d = intent_mod.decide(text, State.S3)
            self.assertIs(d.intent, intent_mod.Intent.ASK, text)

    def test_flip_back_keeps_prev(self):
        d = intent_mod.decide("翻回刚才那一页", State.S3)
        self.assertIs(d.intent, intent_mod.Intent.PAGE_PREV)

    def test_review_allowed_every_state(self):
        for st in State:
            self.assertIn(intent_mod.Intent.REVIEW, intent_mod.ALLOWED[st], st)


class TestSchedulerRecall(unittest.TestCase):
    def setUp(self):
        self.sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        for p in (
            mock.patch.object(self.sched, "_speak_answer",
                              return_value=("/tmp/r.wav", 0.1)),
            mock.patch.object(sched_mod.dialogue, "append"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _run(self, mem, page_id="p1"):
        content = types.SimpleNamespace(book_id="book:x")
        with mock.patch.object(sched_mod.cache, "get", return_value=content), \
             mock.patch.object(sched_mod.book_memory, "load", return_value=mem):
            return asyncio.run(self.sched.recall(page_id, session_id="t_recall"))

    def test_recent_three_by_last_seen_in_page_order(self):
        mem = _mem([
            {"index": 1, "summary": "小王子遇到狐狸", "last_seen": 100},
            {"index": 2, "summary": "狐狸说驯养", "last_seen": 300},
            {"index": 3, "summary": "玫瑰开了花", "last_seen": 200},
            {"index": 4, "summary": "飞行员画箱子", "last_seen": 50},
        ])
        res = self._run(mem)
        ans = res["answer"]
        self.assertIn("《小王子》", ans)
        self.assertIn("第1页", ans)
        self.assertIn("第2页", ans)
        self.assertIn("第3页", ans)
        self.assertNotIn("飞行员画箱子", ans)
        # 按页序讲，而不是按翻页时间倒序
        self.assertLess(ans.find("第1页"), ans.find("第2页"))
        self.assertLess(ans.find("第2页"), ans.find("第3页"))
        self.assertEqual(res["pages"], 3)
        self.assertTrue(res["audio_path"])

    def test_memory_without_summary_falls_back_to_count(self):
        mem = _mem([{"index": 1, "last_seen": 1},
                    {"index": 2, "last_seen": 2}])
        res = self._run(mem)
        self.assertIn("2页", res["answer"])
        self.assertEqual(res["pages"], 0)

    def test_no_memory_gentle(self):
        res = self._run(None)
        self.assertIn("还没开始读故事", res["answer"])

    def test_unsafe_answer_replaced(self):
        mem = _mem([{"index": 1, "summary": "血腥场面", "last_seen": 1}])
        bad = mock.Mock(safe=False)
        with mock.patch.object(sched_mod.content_safety, "check_text",
                               return_value=bad):
            res = self._run(mem)
        self.assertEqual(res["answer"],
                         "刚才读的故事真有意思。你翻一页，我接着给你讲。")

    def test_history_kind_recall(self):
        mem = _mem([{"index": 1, "summary": "小王子遇到狐狸", "last_seen": 1}])
        with mock.patch.object(sched_mod.dialogue, "append") as ap:
            self._run(mem)
        self.assertEqual(ap.call_args.kwargs.get("kind"), "recall")


if __name__ == "__main__":
    unittest.main()
