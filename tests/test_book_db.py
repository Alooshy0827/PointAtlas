"""SQLite + FTS5 整书索引存储：离线单元测试（不依赖正式 data/）。

每个用例使用临时数据库；POINTATLAS_DB=sqlite 强制走数据库分支，
另有一个用例验证 POINTATLAS_DB=json 时整层关闭。
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import book_db


def _manifest() -> dict:
    return {
        "schema_version": 1,
        "book_id": "book1",
        "title": "积木城堡",
        "source_language": "zh",
        "input_sha256": "a" * 64,
        "source_pdf": "source.pdf",
        "render_sig": "pymupdf-dpi150-rgb",
        "page_count": 2,
        "body_page_count": 1,
        "created": 1794673784.6244612,
        "updated": 1794673784.6244612,
        "pages": [
            {
                "page_id": "p1", "pdf_page_number": 1, "page_kind": "cover",
                "image_path": "pages/001.png", "width": 100, "height": 100,
                "story_text": "一起搭积木城堡",
                "narration_text": "一起搭积木城堡",
                "source_text_full": "一起搭积木城堡",
                "text_spans": [{"text": "积木城堡",
                                "bbox": [0.1, 0.2, 0.3, 0.1], "source": "ocr"}],
            },
            {
                "page_id": "p2", "pdf_page_number": 2, "page_kind": "story",
                "image_path": "pages/002.png", "width": 100, "height": 100,
                "story_text": "The castle is big.",
                "narration_text": "The castle is big.",
                "source_text_full": "The castle is big.",
                "text_spans": [{"text": "The castle is big.",
                                "bbox": [0.2, 0.3, 0.4, 0.1], "source": "ocr"}],
            },
        ],
    }


def _index() -> dict:
    return {
        "index_version": "v3",
        "book_id": "book1",
        "render_id": "r1",
        "asset_sha256": "b" * 64,
        "scenes": [
            {"scene_id": "s001", "page_ids": ["p1"], "start_ms": 0,
             "end_ms": 3500, "caption": "积木城堡",
             "keywords": ["积木", "城堡"], "page_text": "一起搭积木城堡",
             "kind": "cover"},
            {"scene_id": "s002", "page_ids": ["p2"], "start_ms": 3500,
             "end_ms": 8000, "caption": "The castle is big.",
             "keywords": ["castle"], "page_text": "The castle is big.",
             "kind": "story"},
        ],
        "entities": [
            {"entity_id": "ent:积木城堡", "name": "积木城堡",
             "aliases": ["积木", "城堡"], "desc": "小朋友搭的积木城堡",
             "page_id": "p1", "kind": "object",
             "visible": [{"shot_id": "s001", "start_ms": 0, "end_ms": 3500,
                          "bbox_xywh_norm": [0.1, 0.2, 0.3, 0.1],
                          "source_bbox": [0.05, 0.2, 0.4, 0.1]}]},
            {"entity_id": "ent:castle", "name": "castle",
             "aliases": ["Castle"], "desc": "a big castle",
             "page_id": "p2", "kind": "object", "visible": []},
        ],
        "texts": [
            {"text": "我们一起搭积木城堡",
             "bbox_xywh_norm": [0.1, 0.2, 0.3, 0.1],
             "start_ms": 3500, "end_ms": 8000, "scene_id": "s002",
             "page_id": "p2", "source": "ocr"},
            {"text": "The castle is big.",
             "bbox_xywh_norm": [0.2, 0.3, 0.4, 0.1],
             "start_ms": 3500, "end_ms": 8000, "scene_id": "s002",
             "page_id": "p2", "source": "ocr"},
        ],
    }


class TestBookDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._env = {k: os.environ.get(k)
                     for k in ("POINTATLAS_DB_PATH", "POINTATLAS_DB", "POINTATLAS_DB_STRICT")}
        os.environ["POINTATLAS_DB_PATH"] = str(Path(self.tmp.name) / "pointatlas.sqlite3")
        os.environ["POINTATLAS_DB"] = "sqlite"
        os.environ.pop("POINTATLAS_DB_STRICT", None)
        book_db.close()

    def tearDown(self):
        book_db.close()
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_manifest_roundtrip(self):
        manifest = _manifest()
        self.assertTrue(book_db.init())
        self.assertTrue(book_db.upsert_manifest(manifest))
        self.assertEqual(book_db.load_manifest("book1"), manifest)
        self.assertIsNone(book_db.load_manifest("不存在"))
        rows = book_db.stats()["rows"]
        self.assertEqual(rows["books"], 1)
        self.assertEqual(rows["pages"], 2)

    def test_index_upsert_and_stats(self):
        self.assertTrue(book_db.upsert_manifest(_manifest()))
        self.assertTrue(book_db.upsert_index("book1", _index(), video_id="vid1"))
        st = book_db.stats()
        self.assertTrue(st["ok"])
        self.assertEqual(st["rows"]["scenes"], 2)
        self.assertEqual(st["rows"]["entities"], 2)
        self.assertEqual(st["rows"]["entity_visible"], 1)
        self.assertEqual(st["rows"]["texts"], 2)
        self.assertGreater(st["db_bytes"], 0)
        self.assertIn(st["fts_tokenizer"], ("trigram", "unicode61", ""))

    def test_search_text_chinese(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        hits = book_db.search_text("book1", "积木城堡")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["text"], "我们一起搭积木城堡")
        self.assertEqual(hits[0]["start_ms"], 3500)
        self.assertEqual(hits[0]["end_ms"], 8000)
        self.assertEqual(hits[0]["bbox_xywh_norm"], [0.1, 0.2, 0.3, 0.1])
        # 两字中文短词在 trigram 下没有索引项，走 LIKE 兜底
        self.assertTrue(book_db.search_text("book1", "积木"))
        self.assertEqual(book_db.search_text("book1", "   "), [])

    def test_search_text_like_fallback(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        key = str(book_db.db_path())
        with mock.patch.dict(book_db._fts_state, {key: ""}):   # 模拟 FTS 不可用
            hits = book_db.search_text("book1", "积木城堡")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["text"], "我们一起搭积木城堡")
        # LIKE 通配符必须被转义，不能全表命中
        self.assertEqual(book_db.search_text("book1", "%"), [])

    def test_search_text_english(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        hits = book_db.search_text("book1", "castle")
        self.assertTrue(hits)
        self.assertTrue(any(h["text"] == "The castle is big." for h in hits))
        self.assertTrue(book_db.search_text("book1", "CASTLE"))
        self.assertEqual(book_db.search_text("book1", "dragon"), [])

    def test_search_entities(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        hits = book_db.search_entities("book1", "城堡")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["entity_id"], "ent:积木城堡")
        self.assertIn("积木", hits[0]["aliases"])
        self.assertTrue(book_db.search_entities("book1", "castl"))
        self.assertEqual(book_db.search_entities("book1", ""), [])

    def test_repeat_upsert_no_duplicates(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index(), video_id="vid1")
        book_db.upsert_index("book1", _index(), video_id="vid1")
        rows = book_db.stats()["rows"]
        self.assertEqual(rows["books"], 1)
        self.assertEqual(rows["pages"], 2)
        self.assertEqual(rows["scenes"], 2)
        self.assertEqual(rows["entities"], 2)
        self.assertEqual(rows["entity_visible"], 1)
        self.assertEqual(rows["texts"], 2)
        self.assertEqual(len(book_db.search_text("book1", "积木城堡")), 1)

    def test_clear(self):
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        self.assertTrue(book_db.clear("book1"))
        rows = book_db.stats()["rows"]
        self.assertTrue(all(count == 0 for count in rows.values()))
        self.assertIsNone(book_db.load_manifest("book1"))
        # 全库清理后 FTS 也要清空，再写入仍可检索
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        self.assertTrue(book_db.clear())
        self.assertTrue(all(count == 0
                            for count in book_db.stats()["rows"].values()))
        book_db.upsert_index("book1", _index())
        self.assertTrue(book_db.search_text("book1", "积木城堡"))

    def test_fts_degrade_unicode61_and_like(self):
        """本机不支持 trigram 时降级 unicode61；中文靠 LIKE 兜底仍可检索。"""
        with mock.patch.object(book_db, "_detect_tokenizer", return_value="unicode61"):
            self.assertTrue(book_db.init())
        self.assertEqual(book_db.status()["fts_tokenizer"], "unicode61")
        book_db.upsert_manifest(_manifest())
        book_db.upsert_index("book1", _index())
        self.assertTrue(book_db.search_text("book1", "积木城堡"))
        self.assertTrue(book_db.search_text("book1", "castle"))

    def test_json_mode_disabled(self):
        with mock.patch.dict(os.environ, {"POINTATLAS_DB": "json"}):
            self.assertEqual(book_db.mode(), "json")
            self.assertFalse(book_db.available())
            self.assertFalse(book_db.upsert_manifest(_manifest()))
            self.assertFalse(book_db.upsert_index("book1", _index()))
            self.assertIsNone(book_db.load_manifest("book1"))
            self.assertEqual(book_db.search_text("book1", "积木"), [])
            self.assertEqual(book_db.search_entities("book1", "城堡"), [])
            self.assertFalse(book_db.stats()["ok"])
        self.assertTrue(book_db.available())

    def test_strict_raises(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(ValueError):
                book_db.upsert_manifest({"pages": []}, strict=True)
        # 非 strict 只返回 False，不打断调用方
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(book_db.upsert_manifest({"pages": []}))


if __name__ == "__main__":
    unittest.main()
