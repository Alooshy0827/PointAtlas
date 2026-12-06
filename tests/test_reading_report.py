"""阅读报告：聚合书轨迹/问答/生词，窗口过滤，损坏跳过，MD+JSON 落盘。"""
import json
import tempfile
import unittest
from pathlib import Path

from backend.agents import book_memory, dialogue, reading_report, vocab

BASE = 1_000_000.0


class TestReadingReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._old = (book_memory.MEMORY_DIR, dialogue.SESSION_ROOT,
                     vocab.VOCAB_PATH, reading_report.REPORTS_DIR)
        book_memory.MEMORY_DIR = root / "books"
        dialogue.SESSION_ROOT = root / "sessions"
        vocab.VOCAB_PATH = root / "vocab.json"
        reading_report.REPORTS_DIR = root / "reports"
        book_memory.MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        (book_memory.MEMORY_DIR, dialogue.SESSION_ROOT,
         vocab.VOCAB_PATH, reading_report.REPORTS_DIR) = self._old
        self.tmp.cleanup()

    def _book(self, book_id, title, pages, characters=None):
        mem = book_memory.BookMemory(book_id=book_id, title=title,
                                     pages=pages, characters=characters or [])
        book_memory.save(mem)

    def _page(self, idx, pid, first, last, summary="摘要"):
        return {"page_id": pid, "index": idx, "summary": summary,
                "first_seen": first, "last_seen": last}

    def test_empty_report(self):
        r = reading_report.build_report(now=BASE)
        self.assertEqual(r["totals"]["books"], 0)
        self.assertEqual(r["totals"]["pages"], 0)
        md = reading_report.render_markdown(r)
        self.assertIn("没有阅读轨迹", md)
        self.assertIn("统计口径", md)

    def test_books_and_pages(self):
        self._book("kb:a", "三个和尚",
                   [self._page(1, "p1", BASE, BASE + 10),
                    self._page(2, "p2", BASE + 20, BASE + 30)],
                   characters=[{"name": "小和尚"}])
        self._book("kb:b", "小王子", [self._page(1, "p3", BASE + 40, BASE + 50)])
        r = reading_report.build_report(now=BASE + 100)
        self.assertEqual(r["totals"]["books"], 2)
        self.assertEqual(r["totals"]["pages"], 3)
        md = reading_report.render_markdown(r)
        self.assertIn("三个和尚", md)
        self.assertIn("小和尚", md)

    def test_since_window_filters_pages(self):
        self._book("kb:a", "书",
                   [self._page(1, "old", BASE - 500, BASE - 400),
                    self._page(2, "new", BASE + 10, BASE + 20)])
        r = reading_report.build_report(since=BASE, now=BASE + 100)
        self.assertEqual(r["totals"]["pages"], 1)
        self.assertEqual(r["books"][0]["pages"][0]["page_id"], "new")

    def test_duration_span(self):
        self._book("kb:a", "书",
                   [self._page(1, "p1", BASE, BASE + 60),
                    self._page(2, "p2", BASE + 120, BASE + 300)])
        r = reading_report.build_report(now=BASE + 400)
        self.assertEqual(r["totals"]["duration_s"], 300.0)
        self.assertEqual(r["totals"]["duration_min"], 5.0)

    def test_qa_count_and_samples(self):
        dialogue.append("default", kind="page", answer="一整页故事")
        dialogue.append("default", kind="qa", query="他在干嘛", answer="在扶乌龟")
        dialogue.append("default", kind="qa", query="然后呢", answer="回家了")
        r = reading_report.build_report(now=BASE)
        self.assertEqual(r["totals"]["qa"], 2)
        self.assertEqual(r["totals"]["page_turns"], 1)
        self.assertEqual([q["query"] for q in r["qa_samples"]],
                         ["他在干嘛", "然后呢"])

    def test_tips_aggregated_and_dedup(self):
        dialogue.append("default", kind="page", page_id="p1",
                        answer="故事一", parent_tip="问问孩子小和尚为什么这样做")
        dialogue.append("default", kind="page", page_id="p2",
                        answer="故事二", parent_tip="问问孩子小和尚为什么这样做")
        dialogue.append("default", kind="page", page_id="p3",
                        answer="故事三", parent_tip="一起找找画面里的乌龟")
        dialogue.append("default", kind="qa", query="他在干嘛", answer="在扶乌龟")
        r = reading_report.build_report(now=BASE)
        self.assertEqual([t["tip"] for t in r["tips"]],
                         ["问问孩子小和尚为什么这样做", "一起找找画面里的乌龟"])
        md = reading_report.render_markdown(r)
        self.assertIn("伴读小贴士", md)
        self.assertIn("一起找找画面里的乌龟", md)

    def test_tips_empty_section(self):
        dialogue.append("default", kind="page", page_id="p1", answer="故事")
        r = reading_report.build_report(now=BASE)
        self.assertEqual(r["tips"], [])
        md = reading_report.render_markdown(r)
        self.assertIn("没有伴读小贴士", md)

    def test_vocab_folded_in(self):
        vocab.add("和", pinyin="hé", now=BASE)
        vocab.add("尚", pinyin="shàng", now=BASE)
        vocab.add("和", pinyin="hé", now=BASE + 1)
        r = reading_report.build_report(now=BASE + 10)
        self.assertEqual(r["totals"]["words"], 2)
        self.assertEqual(r["vocab"][0]["char"], "和")
        self.assertEqual(r["vocab"][0]["count"], 2)
        md = reading_report.render_markdown(r)
        self.assertIn("生词本", md)
        self.assertIn("hé", md)

    def test_corrupt_book_skipped(self):
        (book_memory.MEMORY_DIR / "broken.json").write_text("{ bad", encoding="utf-8")
        self._book("kb:a", "书", [self._page(1, "p1", BASE, BASE + 10)])
        r = reading_report.build_report(now=BASE + 100)
        self.assertEqual(r["totals"]["books"], 1)

    def test_last_pointer_ignored(self):
        (book_memory.MEMORY_DIR / "_last.json").write_text(
            json.dumps({"book_id": "kb:a", "updated_at": BASE}), encoding="utf-8")
        r = reading_report.build_report(now=BASE)
        self.assertEqual(r["totals"]["books"], 0)

    def test_write_report_files(self):
        self._book("kb:a", "书", [self._page(1, "p1", BASE, BASE + 10)])
        vocab.add("字", pinyin="zì", now=BASE)
        res = reading_report.generate()
        jp, mp = Path(res["json"]), Path(res["md"])
        self.assertTrue(jp.exists() and mp.exists())
        data = json.loads(jp.read_text(encoding="utf-8"))
        self.assertEqual(data["totals"]["books"], 1)
        md = mp.read_text(encoding="utf-8")
        self.assertIn("# PointAtlas 阅读报告", md)
        self.assertIn("AI 生成", md)

    def test_report_endpoint_write_local(self):
        from fastapi.testclient import TestClient
        from backend.main import app
        self._book("kb:a", "书", [self._page(1, "p1", BASE, BASE + 10)])
        vocab.add("字", pinyin="zì", now=BASE)
        r = TestClient(app).get("/api/report", params={"write": 1})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["report"]["totals"]["books"], 1)
        self.assertTrue(Path(body["json"]).exists())
        self.assertTrue(Path(body["md"]).exists())

    def test_review_present_even_when_empty(self):
        r = reading_report.build_report(now=BASE)
        self.assertIn("review", r)
        rv = r["review"]
        self.assertEqual(rv["weak_chars"], [])
        self.assertEqual(rv["once_pages"], [])
        self.assertTrue(rv["suggestions"])
        md = reading_report.render_markdown(r)
        self.assertIn("回顾与查漏补缺", md)
        self.assertIn("还没有可回顾的轨迹", md)

    def test_review_weak_and_solid_chars(self):
        vocab.add("一", pinyin="yī", now=BASE)              # count 1 → weak
        for i in range(3):
            vocab.add("二", pinyin="èr", now=BASE + i)      # count 3 → solid
        for i in range(2):
            vocab.add("三", pinyin="sān", now=BASE + i)     # count 2 → neither
        rv = reading_report.build_report(now=BASE + 10)["review"]
        self.assertEqual([c["char"] for c in rv["weak_chars"]], ["一"])
        self.assertEqual([c["char"] for c in rv["solid_chars"]], ["二"])
        md = reading_report.render_markdown(
            reading_report.build_report(now=BASE + 10))
        self.assertIn("只点读过一次的字", md)
        self.assertIn("反复练过的字", md)

    def test_review_once_vs_revisit_pages(self):
        self._book("kb:a", "三个和尚",
                   [self._page(1, "p1", BASE, BASE),          # once
                    self._page(2, "p2", BASE, BASE + 50)])    # revisit
        rv = reading_report.build_report(now=BASE + 100)["review"]
        self.assertEqual([p["page_id"] for p in rv["once_pages"]], ["p1"])
        self.assertEqual([p["page_id"] for p in rv["revisit_pages"]], ["p2"])
        self.assertEqual(rv["once_pages"][0]["book"], "三个和尚")
        md = reading_report.render_markdown(
            reading_report.build_report(now=BASE + 100))
        self.assertIn("只读过一遍的页", md)
        self.assertIn("翻回去重读过的页", md)

    def test_review_revisit_epsilon(self):
        self._book("kb:a", "书", [self._page(1, "p1", BASE, BASE + 0.5)])
        rv = reading_report.build_report(now=BASE + 10)["review"]
        self.assertEqual(len(rv["once_pages"]), 1)
        self.assertEqual(rv["revisit_pages"], [])

    def test_review_suggestions_no_gamification(self):
        vocab.add("一", now=BASE)
        self._book("kb:a", "书", [self._page(1, "p1", BASE, BASE)])
        rv = reading_report.build_report(now=BASE + 10)["review"]
        joined = " ".join(rv["suggestions"])
        for term in ("积分", "排名", "关卡", "得分", "分数", "勋章", "徽章",
                     "升级", "score", "level", "badge"):
            self.assertNotIn(term, joined)

    def test_review_limits(self):
        for i in range(reading_report.REVIEW_CHAR_LIMIT + 5):
            vocab.add(chr(0x4E00 + i), now=BASE)
        pages = [self._page(i + 1, f"p{i}", BASE, BASE)
                 for i in range(reading_report.REVIEW_PAGE_LIMIT + 5)]
        self._book("kb:a", "书", pages)
        rv = reading_report.build_report(now=BASE + 10)["review"]
        self.assertEqual(len(rv["weak_chars"]), reading_report.REVIEW_CHAR_LIMIT)
        self.assertEqual(len(rv["once_pages"]), reading_report.REVIEW_PAGE_LIMIT)


if __name__ == "__main__":
    unittest.main()