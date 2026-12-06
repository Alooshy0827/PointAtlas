"""页身份 dHash / VLM schema 收敛 / 指物命中。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from backend.agents import retrieval, vlm_story


class TestPageId(unittest.TestCase):
    def test_content_hash_stable_across_compression(self):
        img = np.full((480, 672, 3), 240, np.uint8)
        cv2.circle(img, (200, 200), 80, (30, 30, 30), -1)
        cv2.putText(img, "Hello", (300, 300), cv2.FONT_HERSHEY_SIMPLEX, 2,
                    (0, 0, 0), 4)
        with tempfile.TemporaryDirectory() as d:
            p0 = Path(d) / "a.png"
            p9 = Path(d) / "b.png"
            ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 0])
            p0.write_bytes(buf.tobytes())
            ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 9])
            p9.write_bytes(buf.tobytes())
            self.assertNotEqual(p0.read_bytes(), p9.read_bytes())
            self.assertEqual(retrieval.page_id_from_image(p0),
                             retrieval.page_id_from_image(p9))

    def test_different_pages_differ(self):
        a = np.full((480, 672, 3), 240, np.uint8)
        b = a.copy()
        cv2.rectangle(b, (50, 50), (400, 400), (20, 20, 20), -1)
        with tempfile.TemporaryDirectory() as d:
            pa, pb = Path(d) / "a.png", Path(d) / "b.png"
            cv2.imwrite(str(pa), a)
            cv2.imwrite(str(pb), b)
            self.assertNotEqual(retrieval.page_id_from_image(pa),
                                retrieval.page_id_from_image(pb))


class TestVLMSchema(unittest.TestCase):
    def test_strings_and_thousand_bbox(self):
        data = vlm_story._normalize_vlm_result({
            "text": "早上好",
            "objects": ["小女孩", {"name": "红气球", "desc": "飘着",
                                   "bbox": [100, 200, 300, 400]}],
            "characters": ["妈妈"],
        })
        self.assertEqual(data["objects"][0], {"name": "小女孩", "desc": "", "bbox": None})
        # 1000 坐标系按 xyxy 解释（Qwen2.5-VL 原生格式），收敛成归一化 xywh
        for got, want in zip(data["objects"][1]["bbox"], [0.1, 0.2, 0.2, 0.2]):
            self.assertAlmostEqual(got, want, places=6)
        self.assertEqual(data["characters"][0]["name"], "妈妈")

    def test_invalid_bbox_dropped(self):
        data = vlm_story._normalize_vlm_result({
            "objects": [{"name": "树", "bbox": [0, 0, 0, 10]}]})
        self.assertIsNone(data["objects"][0]["bbox"])


class TestVLMBoxFilter(unittest.TestCase):
    """VLM 只管插画里的物体；文字/整页/重复框都要丢掉。"""

    PATH = "no-such-file.png"        # 让 OCR 分支安全返回空

    def _filter(self, objs):
        return vlm_story._filter_objects(objs, self.PATH)

    def test_drops_text_like_names(self):
        kept = self._filter([
            {"name": "书脊", "desc": "", "bbox": [0.4, 0.7, 0.1, 0.25]},
            {"name": "小和尚", "desc": "", "bbox": [0.1, 0.1, 0.2, 0.2]},
        ])
        self.assertEqual([o["name"] for o in kept], ["小和尚"])

    def test_drops_oversize_and_tiny(self):
        kept = self._filter([
            {"name": "整页", "desc": "", "bbox": [0.0, 0.0, 0.8, 0.7]},
            {"name": "灰尘", "desc": "", "bbox": [0.5, 0.5, 0.01, 0.01]},
            {"name": "恐龙", "desc": "", "bbox": [0.2, 0.2, 0.3, 0.3]},
        ])
        self.assertEqual([o["name"] for o in kept], ["恐龙"])

    def test_dedupes_same_box(self):
        kept = self._filter([
            {"name": "绵羊", "desc": "", "bbox": [0.2, 0.2, 0.3, 0.2]},
            {"name": "箱子", "desc": "", "bbox": [0.205, 0.205, 0.3, 0.2]},
        ])
        self.assertEqual(len(kept), 1)

    def test_keeps_object_without_bbox(self):
        kept = self._filter([{"name": "星星", "desc": "", "bbox": None}])
        self.assertEqual(kept[0]["name"], "星星")


class TestTouch(unittest.TestCase):
    def setUp(self):
        self.content = retrieval.PageContent(
            page_id="x",
            scene="草地上有一棵树",
            objects=[
                {"name": "太阳", "desc": "暖洋洋", "bbox": [0.0, 0.0, 0.2, 0.2]},
                {"name": "树", "desc": "高高的", "bbox": [0.6, 0.6, 0.2, 0.2]},
            ],
        )

    def test_name_wins(self):
        r = retrieval.recognize_touch(self.content, 0.9, 0.9, name="太阳")
        self.assertTrue(r["matched"])
        self.assertEqual(r["object"], "太阳")

    def test_bbox_hit(self):
        r = retrieval.recognize_touch(self.content, 0.65, 0.65)
        self.assertTrue(r["matched"])
        self.assertEqual(r["object"], "树")

    def test_miss_returns_scene(self):
        r = retrieval.recognize_touch(self.content, 0.45, 0.45)
        self.assertFalse(r["matched"])
        self.assertEqual(r["description"], "草地上有一棵树")


class TestTouchRadius(unittest.TestCase):
    """后端兜底命中：重叠取小框，半径收紧到 0.08。"""

    def setUp(self):
        self.content = retrieval.PageContent(page_id="x", scene="草地")

    def test_overlapping_boxes_pick_smallest(self):
        self.content.objects = [
            {"name": "大框", "desc": "", "bbox": [0.0, 0.0, 0.5, 0.5]},
            {"name": "小框", "desc": "", "bbox": [0.10, 0.10, 0.05, 0.05]},
        ]
        r = retrieval.recognize_touch(self.content, 0.12, 0.12)
        self.assertEqual(r["object"], "小框")

    def test_far_center_no_longer_matches(self):
        self.content.objects = [
            {"name": "树", "desc": "", "bbox": [0.6, 0.6, 0.2, 0.2]}]
        self.assertFalse(retrieval.recognize_touch(self.content, 0.45, 0.45)["matched"])

    def test_anchor_name_still_wins(self):
        self.content.objects = [
            {"name": "太阳", "desc": "", "bbox": [0.0, 0.0, 0.2, 0.2]}]
        r = retrieval.recognize_touch(self.content, 0.9, 0.9, name="太阳")
        self.assertEqual(r["source"], "anchor")


class TestVideoQuery(unittest.TestCase):
    def test_video_questions_are_detected(self):
        for q in ("视频里最后谁笑了", "刚才动画里发生了什么",
                  "第3秒小和尚在干嘛", "结尾乌龟怎么了"):
            self.assertTrue(retrieval.wants_video_timeline(q), q)

    def test_static_page_questions_are_not(self):
        for q in ("这页讲什么", "小和尚是谁", "为什么乌龟翻倒了"):
            self.assertFalse(retrieval.wants_video_timeline(q), q)


class TestContentCacheWrite(unittest.TestCase):
    """Windows 上 os.replace 与并发读者相撞时：退避重试，最终失败也不抛。"""

    def _cache(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = retrieval.ContentCache()
        cache.cache_dir = Path(tmp.name)
        return cache

    def test_replace_retries_transient_permission_error(self):
        cache = self._cache()
        real = os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("busy")
            return real(src, dst)

        with mock.patch("os.replace", side_effect=flaky):
            cache.put(retrieval.PageContent(page_id="p", story="x"))
        self.assertEqual(calls["n"], 3)
        self.assertEqual(cache.get("p").story, "x")

    def test_put_gives_up_without_raising_and_keeps_old_cache(self):
        cache = self._cache()
        cache.put(retrieval.PageContent(page_id="p", story="old"))
        with mock.patch("os.replace", side_effect=PermissionError("busy")):
            cache.put(retrieval.PageContent(page_id="p", story="new"))
        self.assertEqual(cache.get("p").story, "old")
        self.assertEqual(list(Path(cache.cache_dir).glob(".*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
