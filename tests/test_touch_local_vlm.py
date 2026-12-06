"""HW-03 稀疏锚点：指尖局部 VLM 与单锚点误答回滚测试。"""
import asyncio
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from app import config as app_config
from app.main import App
from backend import scheduler as sch
from backend.agents import retrieval, vlm_story
from backend.agents.retrieval import PageContent


class TestTouchRegionVLM(unittest.TestCase):
    def test_region_bbox_maps_back_to_page(self):
        call = mock.AsyncMock(return_value={"name": "爸爸", "desc": "爸爸在举重"})

        async def run(path):
            with mock.patch.object(vlm_story, "_call_ollama_vlm", new=call):
                return await vlm_story.recognize_touch_region(
                    path, 0.17, 0.20, characters=[{"name": "爸爸"}, {"name": "儿子"}])

        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "page.jpg"
            Image.new("RGB", (1200, 900), "white").save(image)
            result = asyncio.run(run(image))
        self.assertEqual(call.await_args.kwargs["model"],
                         vlm_story.OLLAMA_TOUCH_FALLBACK_MODEL)
        self.assertEqual(result["model_route"], "low_sharpness")
        self.assertEqual(result["name"], "爸爸")
        self.assertEqual(result["source"], "touch_vlm")
        self.assertAlmostEqual(result["bbox"][2], 0.25)
        self.assertAlmostEqual(result["bbox"][3], 1 / 3)
        self.assertGreaterEqual(result["bbox"][0], 0)
        self.assertLessEqual(result["bbox"][0] + result["bbox"][2], 1)
        self.assertLessEqual(result["bbox"][1] + result["bbox"][3], 1)

    def test_clear_region_uses_preferred_model(self):
        call = mock.AsyncMock(return_value={"name": "气球", "appearance": "粉色"})

        async def run(path):
            with mock.patch.object(vlm_story, "_call_ollama_vlm", new=call):
                return await vlm_story.recognize_touch_region(path, 0.5, 0.5)

        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "page.png"
            arr = np.random.default_rng(0).integers(
                0, 256, (900, 1200, 3), dtype=np.uint8)
            Image.fromarray(arr).save(image)
            result = asyncio.run(run(image))
        self.assertEqual(call.await_args.kwargs["model"],
                         vlm_story.OLLAMA_TOUCH_VLM_MODEL)
        self.assertEqual(result["model_route"], "sharp")
        self.assertGreater(result["sharpness"], vlm_story.VLM_7B_SHARP_MIN)

    def test_zero_threshold_disables_routing(self):
        call = mock.AsyncMock(return_value={"name": "人物"})

        async def run(path):
            with mock.patch.object(vlm_story, "_call_ollama_vlm", new=call):
                return await vlm_story.recognize_touch_region(path, 0.5, 0.5)

        with mock.patch.object(vlm_story, "VLM_7B_SHARP_MIN", 0):
            with tempfile.TemporaryDirectory() as td:
                image = Path(td) / "page.jpg"
                Image.new("RGB", (1200, 900), "white").save(image)
                result = asyncio.run(run(image))
        self.assertEqual(call.await_args.kwargs["model"],
                         vlm_story.OLLAMA_TOUCH_VLM_MODEL)
        self.assertEqual(result["model_route"], "sharp")


class TestTouchVisualFactGuard(unittest.TestCase):
    def test_action_hallucinations_are_not_cached(self):
        self.assertEqual(
            vlm_story._touch_visual_facts(
                "坐在沙发上，穿着红色的上衣和黑色的裤子，头发花白，正在看电视"),
            "穿着红色的上衣和黑色的裤子，头发花白")
        self.assertEqual(
            vlm_story._touch_visual_facts("穿着绿色上衣和红色裤子，正在床上睡觉"),
            "穿着绿色上衣和红色裤子")
        self.assertEqual(vlm_story._touch_visual_facts("骑马的老人"), "")

    def test_plain_visual_facts_survive(self):
        self.assertEqual(vlm_story._touch_visual_facts("紫色的长袍，黑色的头发"),
                         "紫色的长袍，黑色的头发")


class TestSchedulerTouchRegion(unittest.TestCase):
    def _content(self):
        return PageContent(page_id="p1", scene="整页场景", objects=[],
                           characters=[{"name": "爸爸"}], image_path="page.jpg")

    def test_text_point_teaches_pronunciation(self):
        """指到具体字：先说这里是哪一段，再说这个字念什么。"""
        content = PageContent(
            page_id="p1", scene="整页场景", objects=[], image_path="page.jpg",
            text_spans=[{"text": "小兔子在草地上", "bbox": [0.1, 0.2, 0.6, 0.1]}])
        captured = {}

        def fake_tts(text, path):
            captured["text"] = text
            return str(path)

        with mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False, "description": "整页场景"}), \
             mock.patch.object(vlm_story, "recognize_touch_region",
                               new=mock.AsyncMock(return_value={})), \
             mock.patch("backend.agents.speech.speak_to_file", side_effect=fake_tts):
            asyncio.run(sch.Scheduler().touch_recognize("p1", 0.31, 0.25))
        self.assertIn("这里是", captured["text"])
        self.assertIn("兔", captured["text"])
        self.assertIn("念", captured["text"])

    def test_miss_writes_local_anchor_and_answers(self):
        content = self._content()
        local = {"name": "爸爸", "description": "爸爸在举重",
                 "bbox": [0.0, 0.0, 0.25, 1 / 3]}
        with mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(sch.cache, "put") as put, \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False, "description": "整页场景"}), \
             mock.patch.object(vlm_story, "recognize_touch_region",
                               new=mock.AsyncMock(return_value=local)), \
             mock.patch("backend.agents.speech.speak_to_file"):
            result = asyncio.run(sch.Scheduler().touch_recognize("p1", 0.17, 0.20))
        self.assertTrue(result["matched"])
        self.assertEqual(result["object"], "爸爸")
        self.assertEqual(result["source"], "touch_vlm")
        self.assertEqual(len(content.objects), 1)
        self.assertEqual(content.objects[0]["source"], "touch_vlm")
        put.assert_called_once_with(content)

    def test_empty_local_result_does_not_pollute_cache(self):
        content = self._content()
        local = {"name": "", "description": "这里没看清，再指一次试试",
                 "bbox": [0.0, 0.0, 0.25, 1 / 3]}
        with mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(sch.cache, "put") as put, \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False, "description": "整页场景"}), \
             mock.patch.object(vlm_story, "recognize_touch_region",
                               new=mock.AsyncMock(return_value=local)), \
             mock.patch("backend.agents.speech.speak_to_file"):
            result = asyncio.run(sch.Scheduler().touch_recognize("p1", 0.17, 0.20))
        self.assertFalse(result["matched"])
        self.assertEqual(result["description"], "这里没看清，再指一次试试")
        self.assertEqual(content.objects, [])
        put.assert_not_called()

    def test_local_failure_keeps_cache_fallback(self):
        content = self._content()
        with mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False, "description": "整页场景"}), \
             mock.patch.object(vlm_story, "recognize_touch_region",
                               new=mock.AsyncMock(side_effect=RuntimeError("offline"))), \
             mock.patch("backend.agents.speech.speak_to_file"):
            result = asyncio.run(sch.Scheduler().touch_recognize("p1", 0.17, 0.20))
        self.assertFalse(result["matched"])
        self.assertEqual(result["description"], "整页场景")
        self.assertEqual(result["degraded"], "touch_vlm_unavailable")

    def test_guard_zero_disables_local_vlm(self):
        content = self._content()
        local_call = mock.AsyncMock()
        with mock.patch.object(sch, "TOUCH_LOCAL_VLM", False), \
             mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False, "description": "整页场景"}), \
             mock.patch.object(vlm_story, "recognize_touch_region", new=local_call), \
             mock.patch("backend.agents.speech.speak_to_file"):
            result = asyncio.run(sch.Scheduler().touch_recognize("p1", 0.17, 0.20))
        self.assertFalse(result["matched"])
        local_call.assert_not_awaited()


class TestSingleAnchorNoLongerStealsTouch(unittest.TestCase):
    def _app(self):
        return types.SimpleNamespace(
            objects=[{"name": "杠铃", "desc": "哑铃", "bbox": [0.1, 0.1, 0.1, 0.1]}],
            _last_pick_d=None)

    def test_far_single_anchor_misses_when_local_vlm_enabled(self):
        with mock.patch.object(app_config, "TOUCH_LOCAL_VLM", True):
            hit = App._object_near(self._app(), 0.9, 0.9)
        self.assertIsNone(hit)

    def test_guard_zero_restores_legacy_single_anchor_fallback(self):
        with mock.patch.object(app_config, "TOUCH_LOCAL_VLM", False):
            hit = App._object_near(self._app(), 0.9, 0.9)
        self.assertEqual(hit["name"], "杠铃")


if __name__ == "__main__":
    unittest.main()
