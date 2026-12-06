"""C02–C05：整本 PDF 导入、分镜、有声合成、时轴与动态索引。

用合成 PDF / 合成页图 + 假页理解/假 TTS 跑通离线链路；真实模型与 GPU
出片仍标 needs-model，不在此测试中冒充。
"""
import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from backend import book_store, media_state
from backend import book_pipeline
from backend.agents import (book_import, book_storyboard, book_video,
                            video_targets)
from backend.agents import video_qa
from backend.agents.retrieval import PageContent


def _make_pdf(path: Path, pages: int = 4):
    import pymupdf
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=400, height=600)
        if i == 0:
            page.insert_text((40, 60), "My Little Book")
        elif i == pages - 1:
            page.draw_rect(pymupdf.Rect(60, 200, 340, 400), color=(0, 0, 0))
        else:
            page.insert_text((40, 60), f"Page {i}: the rabbit walks in the forest.")
    doc.save(str(path))
    doc.close()


def _make_image(path: Path, color=200):
    img = np.full((240, 320, 3), color, dtype=np.uint8)
    cv2.rectangle(img, (60, 60), (180, 180), (30, 120, 220), -1)
    cv2.imwrite(str(path), img)


class TestBookImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._patches = [
            mock.patch.object(book_store, "BOOKS_IMPORT_DIR",
                              self.root / "imported"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.tmp.cleanup()

    def test_import_fixed_order_text_and_stable_ids(self):
        pdf = self.root / "EnglishBook.pdf"
        _make_pdf(pdf, pages=4)
        m1 = book_import.import_pdf(pdf, ocr_fallback=False, title="Test Book")
        self.assertEqual(m1["page_count"], 4)
        self.assertEqual([p["pdf_page_number"] for p in m1["pages"]],
                         [1, 2, 3, 4])
        self.assertEqual(m1["pages"][0]["page_kind"], "cover")
        self.assertEqual(m1["source_language"], "en")
        self.assertIn("rabbit", m1["pages"][1]["source_text_full"])
        self.assertTrue(m1["pages"][1]["text_spans"])
        # 复导入：同一输入/渲染配置 → 同一 page_id（不按完成顺序）
        m2 = book_import.import_pdf(pdf, ocr_fallback=False, title="Test Book")
        self.assertEqual([p["page_id"] for p in m1["pages"]],
                         [p["page_id"] for p in m2["pages"]])
        self.assertEqual(m1["input_sha256"], m2["input_sha256"])


class TestStoryboard(unittest.TestCase):
    def _manifest(self, n=5):
        return {"book_id": "b1", "source_language": "zh",
                "pages": [{"page_id": f"p{i}", "page_kind": "body",
                           "source_text_full": "小熊在森林里散步。"}
                          for i in range(n)]}

    def test_covers_all_body_pages_and_clamps_duration(self):
        manifest = self._manifest(5)
        contents = {}
        for i in range(5):
            contents[f"p{i}"] = PageContent(
                page_id=f"p{i}", story="小熊在森林里散步，遇见了小兔子。",
                objects=[{"name": "小熊", "bbox": [0.1, 0.2, 0.3, 0.4]}],
                text_spans=[{"text": "小熊", "bbox": [0.1, 0.2, 0.2, 0.1]}])
        plan = book_storyboard.build_plan(manifest, contents, revision="r1")
        self.assertEqual(plan["coverage"]["missing"], [])
        self.assertEqual(len(plan["shots"]), 5)
        self.assertGreaterEqual(plan["target_duration_s"], 100)
        self.assertLessEqual(plan["target_duration_s"], 180)
        self.assertTrue(all(s["source_page_ids"] for s in plan["shots"]))


class TestBookPipeline(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.books = self.root / "books_out"
        self._patches = [
            mock.patch.object(book_store, "BOOKS_IMPORT_DIR",
                              self.root / "imported"),
            mock.patch.object(book_store, "JOBS_DIR", self.root / "jobs"),
            mock.patch.object(book_pipeline, "BOOK_VIDEO_DIR", self.books),
            mock.patch.object(book_video, "BOOK_VIDEO_W", 320),
            mock.patch.object(book_video, "BOOK_VIDEO_H", 240),
            mock.patch.object(book_video, "BOOK_VIDEO_MIN_W", 320),
            mock.patch.object(book_video, "BOOK_VIDEO_MIN_H", 240),
            mock.patch.object(book_video, "BOOK_VIDEO_FPS", 24),
            mock.patch.object(book_video, "BOOK_VIDEO_MIN_S", 8.0),
            mock.patch.object(book_video, "BOOK_VIDEO_MAX_S", 30.0),
            mock.patch.object(book_storyboard, "BOOK_VIDEO_MIN_S", 8.0),
            mock.patch.object(book_storyboard, "BOOK_VIDEO_MAX_S", 30.0),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.tmp.cleanup()

    def _manifest(self):
        pages = []
        for i in range(4):
            img = self.root / f"p{i}.png"
            _make_image(img, 190 + i * 8)
            pages.append({
                "page_id": f"bp{i}", "pdf_page_number": i + 1,
                "page_kind": "cover" if i == 0 else "body",
                "image_path": str(img), "image_sha256": f"sha{i}",
                "source_text_full": "The rabbit walks in the forest.",
                "text_spans": [{"text": "rabbit",
                                "bbox": [0.2, 0.2, 0.2, 0.1]}],
            })
        return {"book_id": "book_test", "title": "Test",
                "source_language": "en", "input_sha256": "input_sha",
                "schema_version": 1, "pages": pages}

    def _tts(self, text, path):
        import soundfile as sf
        sr = 16000
        data = (0.05 * np.sin(2 * np.pi * 440 *
                              np.arange(sr * 3) / sr)).astype("float32")
        sf.write(str(path), data, sr)
        return str(path)

    async def test_pipeline_ready_with_timeline_and_index(self):
        manifest = self._manifest()
        contents = {}
        for p in manifest["pages"]:
            contents[p["page_id"]] = PageContent(
                page_id=p["page_id"], story="The rabbit walks in the forest.",
                scene="a rabbit in the forest",
                objects=[{"name": "rabbit", "bbox": [0.2, 0.2, 0.2, 0.2]}],
                content_revision="rev")
        p = book_pipeline.BookPipeline(
            page_runner=lambda image, pid, bid: contents[pid],
            video_runner=lambda pid: None,
            tts_runner=self._tts)
        job = book_store.create_job("book_test", revision="rev",
                                    idempotency_key="k1")
        done = await p.run(job["job_id"], manifest)
        self.assertEqual(done["state"], "ready", done.get("errors"))
        current = book_store.load_current("book_test")
        self.assertIsNotNone(current)
        video = Path(current["video_path"])
        self.assertTrue(video.is_file())
        info = book_video.probe(video)
        self.assertTrue(info["has_audio"])
        self.assertGreaterEqual(info["duration_s"], 8)
        self.assertTrue(current["media_ready"])
        self.assertTrue(current["interaction_ready"])
        index = video_targets.load(current["index_path"])
        self.assertEqual(index["render_id"], current["render_id"])
        self.assertEqual(index["asset_sha256"], current["asset_sha256"])
        self.assertTrue(index["scenes"])
        self.assertTrue(index["entities"])
        self.assertTrue(media_state.is_published_video(video))
        timeline = json.loads(
            Path(current["timeline_path"]).read_text(encoding="utf-8"))
        segs = timeline["timeline"]
        self.assertEqual(len(segs), 4)
        self.assertEqual(segs[0]["start_ms"], 0)
        for a, b in zip(segs, segs[1:]):
            self.assertEqual(a["end_ms"], b["start_ms"],
                             "时轴必须连续，seek 落点按成片实际时间")
        self.assertAlmostEqual(segs[-1]["end_ms"] / 1000.0,
                               info["duration_s"], delta=0.5)

    async def test_missing_image_is_not_reported_ready(self):
        manifest = self._manifest()
        manifest["pages"][1]["image_path"] = str(self.root / "missing.png")
        contents = {p["page_id"]: PageContent(page_id=p["page_id"],
                                               story="The rabbit walks.")
                    for p in manifest["pages"]}
        p = book_pipeline.BookPipeline(
            page_runner=lambda image, pid, bid: contents[pid],
            video_runner=lambda pid: None,
            tts_runner=self._tts)
        job = book_store.create_job("book_bad", revision="rev")
        done = await p.run(job["job_id"], manifest)
        self.assertIn(done["state"], ("failed", "incomplete"))
        self.assertIsNone(book_store.load_current("book_bad"))


if __name__ == "__main__":
    unittest.main()
