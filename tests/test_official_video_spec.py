"""官方视频硬指标（FAQ A26 + A39）与两段验收工具口径一致性。

- A26：整本绘本视频 100–200 秒 / ≥1280×720 / ≥24fps
- A39：交互视频 ≤5 分钟、绘本视频 ≤3 分钟，两段分别计时 → 保守取 100–180 秒
- 14B 单页采样（330k 像素 / 512×640）是中间产物，不受本文件约束
依据：docs/官方资料/01_完整总结/03_FAQ_42条全量原文.md:106,148
"""
from __future__ import annotations

import unittest
from unittest import mock

from backend import config
from backend.agents import book_video
from tools import check_book_artifact


class TestOfficialVideoSpec(unittest.TestCase):
    def test_delivery_spec_meets_official_minimum(self):
        self.assertGreaterEqual(config.BOOK_VIDEO_W, 1280)
        self.assertGreaterEqual(config.BOOK_VIDEO_H, 720)
        self.assertGreaterEqual(config.BOOK_VIDEO_FPS, 24)
        self.assertGreaterEqual(config.BOOK_VIDEO_MIN_S, 100)
        self.assertLessEqual(config.BOOK_VIDEO_MAX_S, 180)
        self.assertGreaterEqual(config.BOOK_VIDEO_MAX_S, config.BOOK_VIDEO_MIN_S)

    def test_validate_artifact_rejects_sub_720p(self):
        info = {"duration_s": 120, "width": 640, "height": 480,
                "fps": 24, "has_audio": True}
        res = book_video.validate_artifact(info, {})
        self.assertFalse(res["ok"])
        self.assertTrue(any("分辨率" in p for p in res["problems"]))

    def test_validate_artifact_rejects_low_fps(self):
        info = {"duration_s": 120, "width": 1280, "height": 720,
                "fps": 20, "has_audio": True}
        res = book_video.validate_artifact(info, {})
        self.assertFalse(res["ok"])
        self.assertTrue(any("帧率" in p for p in res["problems"]))

    def test_sampling_stays_within_vram_budget(self):
        import numpy as np
        from unittest import mock
        from backend.agents import video_comfy_workflow as wf
        self.assertLessEqual(wf.WAN14_TARGET_PX, 330_000)
        self.assertGreaterEqual(wf.WAN14_FRAMES_FAST, 17)
        # target_px 必须真的可覆盖：换目标像素要改变尺寸，默认参数等于模块常量效果
        fake_page = np.zeros((800, 640, 3), np.uint8)
        with mock.patch("cv2.imread", return_value=fake_page):
            small = wf.video_size_for("page.jpg", target_px=200_000)
            large = wf.video_size_for("page.jpg", target_px=330_000)
            default = wf.video_size_for("page.jpg")
        self.assertLess(small[0] * small[1], large[0] * large[1])
        self.assertEqual(large, default)
        self.assertEqual(large[0] % 16, 0)
        self.assertEqual(large[1] % 16, 0)

    def test_check_tool_shares_config_constants(self):
        """验收工具不得再自带一份硬编码数字：改常量后结论必须跟着变。"""
        info = {"duration_s": 190, "width": 1280, "height": 720,
                "fps": 24, "has_audio": True}
        with mock.patch.object(book_video, "probe", return_value=info), \
             mock.patch.object(book_video, "BOOK_VIDEO_MAX_S", 250), \
             mock.patch.object(book_video, "BOOK_VIDEO_MIN_S", 100), \
             mock.patch.object(book_video, "BOOK_VIDEO_MIN_W", 1280), \
             mock.patch.object(book_video, "BOOK_VIDEO_MIN_H", 720), \
             mock.patch.object(book_video, "BOOK_VIDEO_FPS", 24), \
             mock.patch.object(check_book_artifact.video_targets, "load",
                               return_value=None), \
             mock.patch.object(check_book_artifact, "_sha", return_value="x"):
            res = check_book_artifact.check({"video_path": __file__})
        self.assertFalse(any("时长" in p for p in res["problems"]),
                         f"验收工具仍在用硬编码上限：{res['problems']}")


if __name__ == "__main__":
    unittest.main()
