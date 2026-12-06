"""BookMemory：跨页上下文、阅读轨迹与角色合并。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import book_memory


class TestBookMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_dir = book_memory.MEMORY_DIR
        book_memory.MEMORY_DIR = Path(self.tmp.name)
        self.kb = mock.Mock()
        self.kb.match_text.return_value = []
        self.kb.get.return_value = None
        self._patch = mock.patch.object(
            book_memory.book_kb, "get_kb", return_value=self.kb)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        book_memory.MEMORY_DIR = self._old_dir
        self.tmp.cleanup()

    def test_new_book_and_empty_context(self):
        mem = book_memory.resolve("小和尚挑水", "p1", now=1000.0)
        self.assertEqual(mem.book_id, "misc:p1")
        self.assertEqual(book_memory.context(mem), "")

    def test_context_has_previous_page_and_characters(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(
            mem, "p1", text="小和尚挑水。乌龟翻倒了。",
            story="小和尚挑着水桶上山，看见乌龟翻倒在地。",
            characters=[{"name": "小和尚", "desc": "灰色僧衣"},
                        {"name": "乌龟", "desc": "绿色小龟"}],
            now=1001.0)

        ctx = book_memory.context(mem)
        self.assertIn("第1页", ctx)
        self.assertIn("小和尚", ctx)
        self.assertIn("乌龟", ctx)
        self.assertIn("灰色僧衣", ctx)
        self.assertIn("不要重讲上一页", ctx)

    def test_second_page_reuses_recent_book(self):
        mem1 = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem1, "p1", story="第一页。", now=1001.0)
        mem2 = book_memory.resolve("", "p2", now=1010.0)
        self.assertEqual(mem2.book_id, "misc:p1")
        self.assertEqual(mem2.last_page_id, "p1")

    def test_session_gap_starts_new_book(self):
        mem1 = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem1, "p1", story="第一页。", now=1001.0)
        mem2 = book_memory.resolve(
            "", "p2", now=1001.0 + book_memory.BOOK_SESSION_GAP_S + 1)
        self.assertEqual(mem2.book_id, "misc:p2")

    def test_kb_hit_uses_book_title(self):
        self.kb.match_text.return_value = [{"id": "42", "title": "三个和尚",
                                            "authors": []}]
        mem = book_memory.resolve("三个和尚下山", "p1", now=1000.0)
        self.assertEqual(mem.book_id, "kb:42")
        self.assertEqual(mem.title, "三个和尚")

    def test_character_merge_keeps_first_description(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem, "p1",
                             characters=[{"name": "小和尚", "desc": "灰色僧衣"}],
                             now=1001.0)
        book_memory.remember(mem, "p2",
                             characters=[{"name": "小和尚", "desc": "换了一件衣服"},
                                         {"name": "老和尚", "desc": "白胡子"}],
                             now=1002.0)
        by_name = {c["name"]: c for c in mem.characters}
        self.assertEqual(by_name["小和尚"]["desc"], "灰色僧衣")
        self.assertEqual(by_name["老和尚"]["desc"], "白胡子")

    def test_touch_moves_reading_position(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem, "p1", story="第一页。", now=1001.0)
        book_memory.remember(mem, "p2", story="第二页。", now=1002.0)
        self.assertTrue(book_memory.touch("misc:p1", "p1", now=1003.0))
        self.assertEqual(book_memory.load("misc:p1").last_page_id, "p1")

    def test_session_prev_tracks_last_read_position(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem, "p1", story="第一页。", now=1001.0)
        book_memory.remember(mem, "p2", story="第二页。", now=1002.0)
        self.assertEqual(book_memory.session_prev("misc:p1"), "p2")
        book_memory.touch("misc:p1", "p1", now=1003.0)
        self.assertEqual(book_memory.session_prev("misc:p1"), "p1")
        self.assertEqual(book_memory.session_prev(""), "")
        self.assertEqual(book_memory.session_prev("book:never-seen"), "")

    def test_summary_is_first_sentence(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        entry = book_memory.remember(
            mem, "p1", story="小和尚放下水桶。他蹲下来看乌龟。", now=1001.0)
        self.assertEqual(entry["summary"], "小和尚放下水桶")

    def test_stale_snapshots_merge_both_pages(self):
        """两页各用旧快照提交：页序不能撞号，也不能互相抹掉（R10）。"""
        mem1 = book_memory.resolve("", "p1", now=1000.0)
        mem2 = book_memory.resolve("", "p1", now=1000.0)   # 并行读者，尚未落盘
        book_memory.remember(
            mem1, "p1", story="第一页。",
            characters=[{"name": "小和尚", "desc": "灰色僧衣"}], now=1001.0)
        book_memory.remember(
            mem2, "p2", story="第二页。",
            characters=[{"name": "乌龟", "desc": "绿色小龟"}], now=1002.0)

        data = book_memory.load("misc:p1")
        ids = [p["page_id"] for p in data.pages]
        self.assertEqual(sorted(ids), ["p1", "p2"])
        indexes = {p["page_id"]: p["index"] for p in data.pages}
        self.assertNotEqual(indexes["p1"], indexes["p2"])
        self.assertEqual(data.next_index, max(indexes.values()))
        names = {c["name"] for c in data.characters}
        self.assertEqual(names, {"小和尚", "乌龟"})
        self.assertIn("第1页", book_memory.context(mem2))
        self.assertIn("第2页", book_memory.context(mem2))

    def test_same_page_concurrent_commit_has_one_index(self):
        mem1 = book_memory.resolve("", "p1", now=1000.0)
        mem2 = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem1, "p1", story="旧版。", now=1001.0)
        book_memory.remember(mem2, "p1", story="更新版。", now=1002.0)
        data = book_memory.load("misc:p1")
        self.assertEqual(len(data.pages), 1, "同页不得重复占两个条目")
        self.assertEqual(data.pages[0]["index"], 1)
        self.assertEqual(data.next_index, 1)
        self.assertEqual(data.pages[0]["story"], "更新版。")

    def test_touch_after_stale_remember_keeps_new_page(self):
        mem1 = book_memory.resolve("", "p1", now=1000.0)
        mem2 = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem1, "p1", story="第一页。", now=1001.0)
        book_memory.remember(mem2, "p2", story="第二页。", now=1002.0)
        self.assertTrue(book_memory.touch("misc:p1", "p1", now=1003.0))
        data = book_memory.load("misc:p1")
        self.assertEqual(sorted(p["page_id"] for p in data.pages),
                         ["p1", "p2"])
        self.assertEqual(data.last_page_id, "p1")

    def test_pruned_pages_are_not_resurrected(self):
        limit = book_memory.BOOK_MEMORY_MAX_PAGES
        mem = book_memory.resolve("", "p0", now=1000.0)
        stale = book_memory.resolve("", "p0", now=1000.0)
        for i in range(1, limit + 3):
            book_memory.remember(mem, f"p{i}", story=f"第{i}页。",
                                 now=1000.0 + i)
        book_memory.remember(stale, "p_new", story="新页。", now=2000.0)
        data = book_memory.load("misc:p0")
        ids = {p["page_id"] for p in data.pages}
        self.assertLessEqual(len(ids), limit)
        self.assertIn("p_new", ids)
        self.assertNotIn("p1", ids, "被裁剪的旧页不能因旧快照再次提交而复活")
        self.assertEqual(stale.next_index, data.next_index,
                         "调用者快照必须同步到合并后的最新状态")

    def test_remember_syncs_caller_snapshot(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem, "p1", story="第一页。",
                             characters=[{"name": "小和尚", "desc": "灰色僧衣"}],
                             now=1001.0)
        self.assertEqual(mem.next_index, 1)
        self.assertIn("小和尚", book_memory.context(mem))

    def test_write_failure_releases_lock(self):
        mem = book_memory.resolve("", "p1", now=1000.0)
        with mock.patch.object(book_memory, "_write_json",
                               side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                book_memory.remember(mem, "p1", story="第一页。", now=1001.0)
        # 异常后锁必须可再次获取，后续写入仍能成功
        book_memory.remember(mem, "p1", story="重试成功。", now=1002.0)
        self.assertEqual(book_memory.load("misc:p1").pages[0]["story"],
                         "重试成功。")

    def test_concurrent_writes_no_corruption_or_tmp_leak(self):
        """并发 touch/写盘：唯一 tmp 名 + 锁，不能 corrupt JSON 或遗留 .tmp。"""
        import threading
        mem = book_memory.resolve("", "p1", now=1000.0)
        book_memory.remember(mem, "p1", story="第一页。", now=1001.0)
        book_memory.remember(mem, "p2", story="第二页。", now=1002.0)
        errors = []

        def worker(i):
            try:
                for k in range(25):
                    book_memory.touch("misc:p1", "p1" if k % 2 else "p2",
                                      now=1000.0 + i)
            except Exception as exc:      # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        data = book_memory._read_json(book_memory.memory_path("misc:p1"))
        self.assertIsInstance(data, dict)
        self.assertEqual(data["book_id"], "misc:p1")
        self.assertEqual(list(Path(book_memory.MEMORY_DIR).glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
