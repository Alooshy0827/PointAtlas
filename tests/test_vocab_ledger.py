"""词汇账本：记录 / 调度 / 查询。

锁住的不变量：
1. **卡壳不归零**——一次失误不能把前面学的进度清零（孩子会挫败）。
2. **通过要让间隔变长、卡壳要让间隔变短**，方向不能反。
3. **首次见到不算生字**：账本里没有的字不参与"本页生字提示"，否则满页都是提示。
4. 账本写坏不能拖垮调用方；只收汉字。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.agents import vocab_ledger as V


class _LedgerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._dir, self._path = V.LEDGER_DIR, V.LEDGER_PATH
        V.LEDGER_DIR = Path(self.tmp.name)
        V.LEDGER_PATH = Path(self.tmp.name) / "ledger.json"
        V.reset_cache()

    def tearDown(self):
        V.LEDGER_DIR, V.LEDGER_PATH = self._dir, self._path
        V.reset_cache()
        self.tmp.cleanup()

    def _stage(self, ch):
        return {w["ch"]: w["stage"] for w in V.list_words(limit=500)}.get(ch)


class TestRecord(_LedgerCase):
    def test_touch_creates_word(self):
        V.note_touch("城", page_id="p1", book_id="b1")
        items = V.list_words()
        self.assertEqual(1, len(items))
        self.assertEqual("城", items[0]["ch"])
        self.assertEqual(1, items[0]["touches"])
        self.assertIn("p1", items[0]["pages"])

    def test_only_hanzi(self):
        V.note_touch("A")
        V.note_touch("，")
        V.note_touch("")
        self.assertEqual(0, V.stats()["total"])

    def test_note_text_registers_all_chars(self):
        V.note_text("小满和花花搭城堡", page_id="p1")
        self.assertEqual(7, V.stats()["total"])

    def test_repeat_touch_does_not_duplicate(self):
        V.note_touch("城", page_id="p1")
        V.note_touch("城", page_id="p2")
        items = V.list_words()
        self.assertEqual(1, len(items))
        self.assertEqual(2, items[0]["touches"])
        self.assertEqual(["p1", "p2"], items[0]["pages"])

    def test_persisted_across_reload(self):
        V.note_touch("城", page_id="p1")
        V.reset_cache()
        self.assertEqual(1, V.stats()["total"])


class TestSchedule(_LedgerCase):
    def test_pass_raises_stage_and_stretches_interval(self):
        V.note_touch("城")
        before = V.list_words()[0]
        V.grade("城", passed=True)
        after = V.list_words()[0]
        self.assertEqual(before["stage"] + 1, after["stage"])
        self.assertGreater(after["interval_d"], before["interval_d"])

    def test_fail_lowers_stage_but_never_below_zero(self):
        V.note_touch("城")
        for _ in range(3):
            V.grade("城", passed=False)
        self.assertEqual(0, self._stage("城"), "卡壳不能把 stage 压成负数")

    def test_fail_shortens_interval(self):
        V.note_touch("城")
        for _ in range(3):
            V.grade("城", passed=True)
        high = V.list_words()[0]["interval_d"]
        V.grade("城", passed=False)
        low = V.list_words()[0]["interval_d"]
        self.assertLess(low, high, "卡壳后应该更早复习")

    def test_one_fail_does_not_wipe_progress(self):
        V.note_touch("城")
        for _ in range(4):
            V.grade("城", passed=True)
        peak = self._stage("城")
        V.grade("城", passed=False)
        self.assertEqual(peak - 1, self._stage("城"), "只降一档，不归零")

    def test_stage_capped(self):
        V.note_touch("城")
        for _ in range(12):
            V.grade("城", passed=True)
        self.assertEqual(V.MAX_STAGE, self._stage("城"))

    def test_interval_capped(self):
        V.note_touch("城")
        for _ in range(12):
            V.grade("城", passed=True)
        self.assertLessEqual(V.list_words()[0]["interval_d"], V.MAX_DAYS)


class TestReadAloud(unittest.TestCase):
    setUp = _LedgerCase.setUp
    tearDown = _LedgerCase.tearDown

    def test_missing_chars_count_as_fail(self):
        V.note_read("积木城堡", missing=["城"], passed=False, page_id="p1")
        table = {w["ch"]: w for w in V.list_words(limit=99)}
        self.assertEqual(1, table["城"]["fail_n"])
        self.assertEqual(0, table["城"]["pass_n"])

    def test_passed_read_advances_all_chars(self):
        V.note_read("积木城堡", missing=[], passed=True, page_id="p1")
        for w in V.list_words(limit=99):
            self.assertEqual(1, w["stage"])
            self.assertEqual(1, w["pass_n"])


class TestWeak(unittest.TestCase):
    setUp = _LedgerCase.setUp
    tearDown = _LedgerCase.tearDown

    def test_unknown_chars_not_hinted(self):
        """账本里没有的字不提示——否则每页都会"到处都是生字"。"""
        self.assertEqual([], V.weak_in("小满和花花搭城堡"))

    def test_just_seen_chars_not_hinted(self):
        """只是"这一页有"不算困难：页就绪会把整页字都登记成 stage 0，
        若只看 stage，"本页生字"就等于整页文字，提示全成噪音。"""
        V.note_text("城堡", page_id="p1")       # 只登记，没指过也没卡过
        self.assertEqual([], V.weak_in("积木城堡没有倒"))

    def test_low_stage_chars_are_hinted(self):
        V.note_touch("城", page_id="p1")
        V.note_touch("堡", page_id="p1")
        self.assertEqual(["城", "堡"], V.weak_in("积木城堡没有倒"))

    def test_failed_read_chars_are_hinted(self):
        V.note_read("城堡", missing=["堡"], passed=False, page_id="p1")
        self.assertIn("堡", V.weak_in("积木城堡"))

    def test_mastered_chars_not_hinted(self):
        V.note_touch("城", page_id="p1")
        for _ in range(V.WEAK_STAGE + 2):
            V.grade("城", passed=True)
        self.assertEqual([], V.weak_in("城"))

    def test_hint_count_capped(self):
        for ch in "一二三四五六七八":
            V.note_touch(ch, page_id="p1")
        self.assertLessEqual(len(V.weak_in("一二三四五六七八", limit=3)), 3)


class TestDue(unittest.TestCase):
    setUp = _LedgerCase.setUp
    tearDown = _LedgerCase.tearDown

    def test_new_words_not_due_immediately(self):
        V.note_touch("城")
        self.assertEqual([], V.due())

    def test_due_after_interval(self):
        V.note_touch("城")
        later = V.list_words()[0]["due_at"] + 1
        items = V.due(now=later)
        self.assertEqual(1, len(items))
        self.assertEqual("城", items[0]["ch"])

    def test_due_sorted_by_urgency(self):
        V.note_text("甲乙")
        far = V.list_words()[0]["due_at"] + 10
        V.grade("甲", passed=True)          # 甲 推得更远
        items = V.due(now=far + 86400 * 3)
        self.assertEqual(["乙", "甲"], [i["ch"] for i in items])


class TestResilience(unittest.TestCase):
    setUp = _LedgerCase.setUp
    tearDown = _LedgerCase.tearDown

    def test_corrupt_ledger_does_not_raise(self):
        V.LEDGER_PATH.write_text("{ this is not json", encoding="utf-8")
        V.reset_cache()
        self.assertEqual(0, V.stats()["total"])
        V.note_touch("城")
        self.assertEqual(1, V.stats()["total"])

    def test_write_is_atomic_no_tmp_left(self):
        V.note_touch("城")
        leftovers = list(V.LEDGER_DIR.glob("*.tmp"))
        self.assertEqual([], leftovers)
        data = json.loads(V.LEDGER_PATH.read_text(encoding="utf-8"))
        self.assertIn("城", data["words"])

    def test_stats_shape(self):
        V.note_text("城")
        s = V.stats()
        self.assertIn("by_stage", s)
        self.assertEqual(V.MAX_STAGE + 1, len(s["by_stage"]))
        self.assertEqual(1, s["total"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
