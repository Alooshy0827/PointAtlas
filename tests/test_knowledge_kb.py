"""本地儿童知识库：古诗、童谣、百科检索与直答。"""
import json
import tempfile
import unittest
from pathlib import Path

from backend.agents.knowledge_kb import KnowledgeKB


def _make() -> KnowledgeKB:
    root = Path(tempfile.mkdtemp())
    poems = [
        {"id": "poem:1", "kind": "poem", "title": "静夜思", "author": "李白",
         "text": ["床前明月光，疑是地上霜。", "举头望明月，低头思故乡。"],
         "age_band": "6-9", "tags": ["月亮", "思乡"], "source": "test"},
        {"id": "poem:2", "kind": "poem", "title": "春晓", "author": "孟浩然",
         "text": ["春眠不觉晓，处处闻啼鸟。"],
         "age_band": "6-9", "tags": ["春天"], "source": "test"},
    ]
    rhymes = [
        {"id": "rhyme:1", "kind": "rhyme", "title": "小老鼠上灯台",
         "text": ["小老鼠，上灯台，偷油吃，下不来。"],
         "age_band": "3-6", "tags": ["动物", "押韵"], "source": "test"},
    ]
    facts = [
        {"id": "fact:1", "kind": "fact",
         "question": "天空为什么是蓝色的？",
         "text": ["阳光里的蓝光被空气散射得最多，所以天空看起来是蓝色。"],
         "age_band": "6-9", "tags": ["自然", "天空"], "source": "test"},
    ]
    for name, rows in (("poems.jsonl", poems), ("rhymes.jsonl", rhymes),
                       ("facts.jsonl", facts), ("stories.jsonl", [])):
        with (root / name).open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return KnowledgeKB(root).load()


class TestKnowledgeKB(unittest.TestCase):
    def setUp(self):
        self.kb = _make()

    def test_bad_json_line_types_do_not_break_load(self):
        """合法 JSON 但不是对象/字段类型错：跳过该行，其余条目照常可用。"""
        root = Path(tempfile.mkdtemp())
        (root / "poems.jsonl").write_text(
            '[1, 2]\n"诗句"\n'
            + json.dumps({"id": "poem:1", "title": "静夜思",
                          "text": "床前明月光", "tags": 3},
                         ensure_ascii=False) + "\n",
            encoding="utf-8")
        kb = KnowledgeKB(root).load()
        self.assertEqual(len(kb), 1)
        hits = kb.search("静夜思", kind="poem")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["text"], [])   # 字符串不再被逐字拆开

    def test_stats(self):
        st = self.kb.stats()
        self.assertTrue(st["enabled"])
        self.assertEqual(st["by_kind"]["poem"], 2)
        self.assertEqual(st["by_kind"]["rhyme"], 1)
        self.assertEqual(st["by_kind"]["fact"], 1)

    def test_search_poem(self):
        hits = self.kb.search("静夜思", kind="poem")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "静夜思")

    def test_answer_poem_by_title(self):
        r = self.kb.answer("背一首静夜思")
        self.assertIsNotNone(r)
        self.assertEqual(r["kind"], "poem")
        self.assertIn("床前明月光", r["text"])

    def test_answer_poem_by_author(self):
        r = self.kb.answer("李白写过什么诗")
        self.assertIsNotNone(r)
        self.assertIn("静夜思", r["text"])

    def test_answer_rhyme(self):
        r = self.kb.answer("唱个童谣吧")
        self.assertIsNotNone(r)
        self.assertEqual(r["kind"], "rhyme")
        self.assertIn("小老鼠", r["text"])

    def test_answer_fact(self):
        r = self.kb.answer("为什么天空是蓝色的")
        self.assertIsNotNone(r)
        self.assertEqual(r["kind"], "fact")
        self.assertIn("散射", r["text"])

    def test_answer_unknown_returns_none(self):
        self.assertIsNone(self.kb.answer("今天天气怎么样"))

    def test_empty_kb_is_safe(self):
        kb = KnowledgeKB(Path(tempfile.mkdtemp()) / "nope").load()
        self.assertEqual(len(kb), 0)
        self.assertIsNone(kb.answer("背首古诗"))
        self.assertEqual(kb.search("诗"), [])
        self.assertFalse(kb.stats()["enabled"])


if __name__ == "__main__":
    unittest.main()
