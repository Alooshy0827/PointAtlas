"""生词本：去重累计、非汉字过滤、排序、上限淘汰、损坏重建与持久化。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import vocab


class TestVocab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_path = vocab.VOCAB_PATH
        self._old_max = vocab.MAX_WORDS
        vocab.VOCAB_PATH = Path(self.tmp.name) / "vocab.json"

    def tearDown(self):
        vocab.VOCAB_PATH = self._old_path
        vocab.MAX_WORDS = self._old_max
        self.tmp.cleanup()

    def test_add_and_dedup(self):
        vocab.add("你", now=1000.0)
        e = vocab.add("你", now=2000.0)
        self.assertEqual(e["count"], 2)
        self.assertEqual(len(vocab.load()), 1)
        self.assertEqual(e["first_seen"], 1000.0)
        self.assertEqual(e["last_seen"], 2000.0)

    def test_non_cjk_ignored(self):
        for ch in ("，", "", "a", "1", "  "):
            self.assertIsNone(vocab.add(ch))
        self.assertEqual(vocab.load(), {})

    def test_pinyin_and_page_context(self):
        e = vocab.add("好", pinyin="hǎo", page_id="p10", now=1000.0)
        self.assertEqual(e["pinyin"], "hǎo")
        self.assertEqual(e["page_id"], "p10")
        # 再次点读补上拼音/页码
        e2 = vocab.add("好", pinyin="hao3", page_id="p11", now=2000.0)
        self.assertEqual(e2["pinyin"], "hao3")
        self.assertEqual(e2["page_id"], "p11")

    def test_words_sorted_by_count_then_recency(self):
        vocab.add("甲", now=1000.0)
        for _ in range(3):
            vocab.add("乙", now=1000.0)
        for _ in range(2):
            vocab.add("丙", now=1000.0)
        self.assertEqual([w["char"] for w in vocab.words()], ["乙", "丙", "甲"])

    def test_cap_evicts_oldest(self):
        vocab.MAX_WORDS = 3
        for i, ch in enumerate("甲乙丙丁戊"):
            vocab.add(ch, now=1000.0 + i)
        data = vocab.load()
        self.assertEqual(len(data), 3)
        self.assertNotIn("甲", data)
        self.assertNotIn("乙", data)
        self.assertIn("戊", data)

    def test_corrupt_file_rebuilds(self):
        vocab.VOCAB_PATH.write_text("{ not json", encoding="utf-8")
        e = vocab.add("你", now=1000.0)
        self.assertEqual(e["count"], 1)
        self.assertEqual(len(vocab.load()), 1)

    def test_structurally_weird_entry_does_not_crash(self):
        # 手改/半写坏的文件：值不是 dict、缺 char 字段时只丢坏条目，
        # 不能让点字朗读在 entry.get 上崩掉。
        vocab.VOCAB_PATH.write_text(
            '{"你": 1, "好": {"count": 2}, "读": {"char": "读", "count": 1}}',
            encoding="utf-8")
        self.assertEqual(vocab.load(), {"读": {"char": "读", "count": 1}})
        e = vocab.add("你", now=1000.0)
        self.assertEqual(e["count"], 1)
        self.assertIn("读", vocab.load())

    def test_persistence_across_read(self):
        vocab.add("读", pinyin="dú", now=1000.0)
        # 直接从磁盘重读，确认落盘
        self.assertIn("读", vocab.load())
        self.assertEqual(vocab.words()[0]["pinyin"], "dú")

    def test_transient_replace_conflict_retries(self):
        """后端读报告时 replace 会瞬时被独占：退避后应写入成功。"""
        orig = Path.replace
        calls = {"n": 0}

        def flaky(self, target):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("sharing violation")
            return orig(self, target)

        with mock.patch.object(Path, "replace", flaky):
            e = vocab.add("桥", now=1000.0)
        self.assertEqual(e["count"], 1)
        self.assertIn("桥", vocab.load())
        self.assertEqual(calls["n"], 3)
        self.assertEqual(list(vocab.VOCAB_PATH.parent.glob("*.tmp")), [])

    def test_persistent_conflict_does_not_break_tap(self):
        vocab.add("桥", now=1000.0)
        before = vocab.VOCAB_PATH.read_text(encoding="utf-8")
        with mock.patch.object(Path, "replace",
                               side_effect=PermissionError("busy")):
            e = vocab.add("桥", now=2000.0)   # 不该抛
        self.assertEqual(e["count"], 2)
        self.assertEqual(vocab.VOCAB_PATH.read_text(encoding="utf-8"), before)
        self.assertEqual(list(vocab.VOCAB_PATH.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()