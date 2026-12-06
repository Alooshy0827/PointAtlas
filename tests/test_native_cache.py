import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

from backend.agents.native_cache import FrameVisionCache
from backend.agents import object_detail


def full(**updates):
    return {"lines": [{"text": "云杉"}], "regions": [], "scene": [["acorn", .9]],
            "local": [["branch", .6]], "nearby": [], "native_available": True,
            "whole_complete": True, **updates}


class FrameCacheTests(unittest.TestCase):
    def test_two_points_share_observations_but_keep_their_own_crops(self):
        cache = FrameVisionCache()
        first = cache.native(Mock(return_value=full()))
        next_crop = Mock(return_value={"local": [["trunk", .5]], "nearby": []})
        second = cache.native(next_crop)
        self.assertNotIn("local", cache.whole)
        next_crop.assert_called_once_with(True)
        self.assertEqual(first["lines"], second["lines"])
        self.assertNotEqual(first["local"], second["local"])
        self.assertIsNone(FrameVisionCache().whole)

    def test_incomplete_native_pass_retries_on_next_click(self):
        cache = FrameVisionCache()
        native = Mock(side_effect=[full(whole_complete=False), full()])
        cache.native(native)
        self.assertIsNone(cache.whole)
        cache.native(native)
        self.assertEqual([call.args for call in native.call_args_list], [(False,), (False,)])

    def test_overlapping_reads_build_only_one_snapshot(self):
        cache = FrameVisionCache()
        entered, release = Event(), Event()
        calls = []
        def read(local_only):
            calls.append(local_only)
            if not local_only:
                entered.set()
                self.assertTrue(release.wait(timeout=3))
            return full()
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(cache.native, read)
            self.assertTrue(entered.wait(timeout=3))
            second = workers.submit(cache.native, read)
            release.set()
            self.assertEqual(first.result()["scene"], second.result()["scene"])
        self.assertEqual(calls, [False, True])

    def test_empty_ocr_page_is_reused_only_in_its_own_frame(self):
        blank = Mock(return_value=[])
        cache = FrameVisionCache()
        self.assertEqual(cache.ocr(blank), cache.ocr(blank))
        blank.assert_called_once()
        another = FrameVisionCache()
        self.assertEqual(another.ocr(lambda: ["different page"]), ["different page"])

    def test_warm_text_hit_needs_no_image_io_or_roi_process(self):
        cache = FrameVisionCache()
        cache.native(lambda _: full(lines=[{"text": "树皮", "bbox": [.3, .4, .2, .1]}]))
        with patch.object(object_detail, "_visual_data", side_effect=AssertionError("unexpected crop")):
            detail = object_detail._inspect("not-opened.jpg", .4, .45, cache)
        self.assertEqual((detail["method"], detail["label"]), ("ocr", "树皮"))
