"""本地儿童书目知识库：检索、页面匹配、元问题直答。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents.book_kb import BookKB, _norm


def _make_kb(rows: list[dict]) -> BookKB:
    tmp = Path(tempfile.mkdtemp()) / "books.jsonl"
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return BookKB(tmp).load()


SAMPLE = [
    {
        "id": "moe:小学1-2:1", "source": "moe", "title": "好饿的毛毛虫",
        "authors": ["艾瑞·卡尔"], "language": "zh", "age_band": "6-7",
        "grade": "小学1-2年级", "subjects": ["文学"], "summary": "毛毛虫吃各种食物后变成蝴蝶。",
    },
    {
        "id": "moe:小学1-2:2", "source": "moe", "title": "团圆",
        "authors": ["余丽琼"], "language": "zh", "age_band": "6-7",
        "grade": "小学1-2年级", "subjects": ["文学"], "summary": "过年时一家人团聚的故事。",
    },
    {
        "id": "openlibrary:OL1W", "source": "openlibrary", "title": "The Very Hungry Caterpillar",
        "authors": ["Eric Carle"], "language": "eng", "age_band": "3-6",
        "subjects": ["picture books", "juvenile fiction"],
    },
    {
        "id": "moe:初中:9", "source": "moe", "title": "三体",
        "authors": ["刘慈欣"], "language": "zh", "age_band": "12-14",
        "grade": "初中", "subjects": ["文学"], "summary": "地球文明与三体文明的接触。",
    },
]


class TestBookKB(unittest.TestCase):
    def setUp(self):
        self.kb = _make_kb(SAMPLE)

    def test_load_and_stats(self):
        self.assertEqual(len(self.kb), 4)
        st = self.kb.stats()
        self.assertTrue(st["enabled"])
        self.assertEqual(st["by_source"]["moe"], 3)

    def test_non_object_line_skipped(self):
        """合法 JSON 但不是对象：跳过该行，其余书目照常可检索。"""
        tmp = Path(tempfile.mkdtemp()) / "books.jsonl"
        lines = [json.dumps(SAMPLE[0], ensure_ascii=False), "[1, 2]", '"x"',
                 "123", "", json.dumps(SAMPLE[1], ensure_ascii=False)]
        tmp.write_text("\n".join(lines), encoding="utf-8")
        kb = BookKB(tmp).load()
        self.assertEqual(len(kb), 2)
        self.assertTrue(kb.search("毛毛虫"))
        self.assertTrue(kb.search("团圆"))

    def test_load_failure_can_retry(self):
        """中途读取失败不能把 KB 永远标记成已加载（否则整个演示都半库）。"""
        tmp = Path(tempfile.mkdtemp()) / "books.jsonl"
        tmp.write_text(json.dumps(SAMPLE[0], ensure_ascii=False) + "\n",
                       encoding="utf-8")
        kb = BookKB(tmp)
        orig_open = Path.open
        state = {"n": 0}

        def flaky(self, *a, **k):
            if self == tmp and state["n"] == 0:
                state["n"] += 1
                raise PermissionError("busy")
            return orig_open(self, *a, **k)

        with mock.patch.object(Path, "open", flaky):
            with self.assertRaises(PermissionError):
                kb.load()
            self.assertFalse(kb.loaded)
            kb.load()
        self.assertEqual(len(kb), 1)

    def test_exact_search_ranks_first(self):
        hits = self.kb.search("好饿的毛毛虫")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "好饿的毛毛虫")
        self.assertGreaterEqual(hits[0]["score"], 99)

    def test_partial_and_fuzzy_search(self):
        self.assertTrue(self.kb.search("毛毛虫"))
        # 少一个字也能靠相似度召回
        titles = [h["title"] for h in self.kb.search("好饿毛毛虫")]
        self.assertIn("好饿的毛毛虫", titles)

    def test_author_search(self):
        hits = self.kb.search("刘慈欣")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "三体")

    def test_age_filter(self):
        hits = self.kb.search("毛毛虫", age=13)
        self.assertNotIn("好饿的毛毛虫", [h["title"] for h in hits])
        hits6 = self.kb.search("毛毛虫", age=6)
        self.assertIn("好饿的毛毛虫", [h["title"] for h in hits6])

    def test_language_filter(self):
        hits = self.kb.search("caterpillar", language="eng")
        self.assertTrue(hits)
        self.assertTrue(all(h["source"] == "openlibrary" for h in hits))

    def test_match_text_finds_title_in_page(self):
        hits = self.kb.match_text("今天我们一起读《好饿的毛毛虫》，看看它吃了什么。")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "好饿的毛毛虫")

    def test_match_text_ignores_short_or_absent(self):
        self.assertEqual(self.kb.match_text(""), [])
        self.assertEqual(self.kb.match_text("小猫"), [])

    def test_context_for_prompt(self):
        ctx = self.kb.context_for_prompt("这一页写着《团圆》")
        self.assertIn("《团圆》", ctx)
        self.assertIn("余丽琼", ctx)
        self.assertEqual(self.kb.context_for_prompt("无关文字"), "")

    def test_answer_meta_author(self):
        r = self.kb.answer_meta("这本书的作者是谁？", "《团圆》")
        self.assertIsNotNone(r)
        self.assertIn("余丽琼", r["text"])
        self.assertEqual(r["source"], "kb")

    def test_answer_meta_age(self):
        r = self.kb.answer_meta("这本书适合几岁看？", "《好饿的毛毛虫》")
        self.assertIsNotNone(r)
        self.assertIn("6-7", r["text"])

    def test_answer_meta_summary(self):
        r = self.kb.answer_meta("这本书讲了什么？", "《三体》")
        self.assertIsNotNone(r)
        self.assertIn("三体文明", r["text"])

    def test_answer_meta_similar(self):
        r = self.kb.answer_meta("还有类似的书吗？", "《团圆》")
        self.assertIsNotNone(r)
        self.assertIn("好饿的毛毛虫", r["text"])

    def test_answer_meta_returns_none_when_unknown(self):
        self.assertIsNone(self.kb.answer_meta("作者是谁？", "一本没有登记的书"))
        self.assertIsNone(self.kb.answer_meta("今天天气怎么样", ""))

    def test_short_title_in_body_text_does_not_hijack_answer(self):
        """正文只是提到"兔子"不能当成书名：否则会抢答成另一本书的简介。"""
        kb = _make_kb([
            {"id": "x:1", "source": "moe", "title": "兔子",
             "authors": ["某作者"], "language": "zh", "age_band": "6-7",
             "summary": "一本和当前页无关的兔子书。"},
        ])
        self.assertIsNone(
            kb.answer_meta("这本书讲了什么？", "草地上有一只小兔子和一只乌龟。"))

    def test_bracketed_short_title_still_answers(self):
        """带书名号出现就是明确在说这本书，短标题也可以回答。"""
        kb = _make_kb([
            {"id": "x:1", "source": "moe", "title": "兔子",
             "authors": ["某作者"], "language": "zh", "age_band": "6-7",
             "summary": "一本兔子书。"},
        ])
        r = kb.answer_meta("这本书讲了什么？", "今天我们一起读《兔子》。")
        self.assertIsNotNone(r)
        self.assertIn("兔子书", r["text"])

    def test_missing_file_is_safe(self):
        kb = BookKB(Path(tempfile.mkdtemp()) / "nope.jsonl").load()
        self.assertEqual(len(kb), 0)
        self.assertEqual(kb.search("任何"), [])
        self.assertEqual(kb.stats()["enabled"], False)
        self.assertIsNone(kb.answer_meta("作者是谁", ""))

    def test_norm(self):
        self.assertEqual(_norm("《好饿的毛毛虫》（精装）"), "好饿的毛毛虫")
        self.assertEqual(_norm("Ｔhe Very Hungry Caterpillar!"), "theveryhungrycaterpillar")


if __name__ == "__main__":
    unittest.main()
