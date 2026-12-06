"""缓存命中页的阅读位置回归。

同一张页图再次被拍到（孩子翻回旧页 / 书里出现重复插图）时，/api/page
走缓存分支。这时仍要如实回答“刚才读到哪”：prev_page_id 应是本次阅读
会话的前一页，而不是首次读到这一页时的前一页。
"""
import asyncio
import unittest
from unittest import mock

from backend import scheduler as sched_mod
from backend.agents.retrieval import PageContent


def _sched():
    return sched_mod.Scheduler()


class TestCachedPage(unittest.TestCase):
    def test_cached_page_reports_session_prev(self):
        content = PageContent(page_id="p3", text="小和尚挑水。",
                              story="第三页故事。", book_id="book:x",
                              page_index=3, prev_page_id="p2")
        with mock.patch.object(sched_mod.cache, "get", return_value=content), \
             mock.patch.object(sched_mod.Scheduler, "_ensure_page_audio",
                               return_value={"audio_path": None,
                                             "audio_pending": False,
                                             "audio_error": None}), \
             mock.patch.object(sched_mod.book_memory, "session_prev",
                               return_value="p4") as sp, \
             mock.patch.object(sched_mod.book_memory, "touch") as tp:
            res = asyncio.run(_sched().process_page(
                "data/whatever.jpg", page_id="p3", book_id="book:x"))
        self.assertTrue(res["cached"])
        self.assertEqual(res["prev_page_id"], "p4")
        self.assertEqual(res["page_index"], 3)
        self.assertEqual(res["book_id"], "book:x")
        sp.assert_called_once_with("book:x")
        tp.assert_called_once_with("book:x", "p3")

    def test_cached_page_without_book_id_has_empty_prev(self):
        content = PageContent(page_id="p9", story="旧缓存故事。")
        with mock.patch.object(sched_mod.cache, "get", return_value=content), \
             mock.patch.object(sched_mod.Scheduler, "_ensure_page_audio",
                               return_value={"audio_path": None,
                                             "audio_pending": False,
                                             "audio_error": None}), \
             mock.patch.object(sched_mod.book_memory, "session_prev") as sp, \
             mock.patch.object(sched_mod.book_memory, "resolve") as rv, \
             mock.patch.object(sched_mod.book_memory, "remember") as rm, \
             mock.patch.object(sched_mod.cache, "put") as put:
            rv.return_value = mock.Mock(book_id="misc:p9", title="")
            rm.return_value = {"index": 1, "summary": ""}
            res = asyncio.run(_sched().process_page(
                "data/whatever.jpg", page_id="p9"))
        self.assertTrue(res["cached"])
        self.assertEqual(res["prev_page_id"], "")
        sp.assert_not_called()
        put.assert_called_once()


if __name__ == "__main__":
    unittest.main()
