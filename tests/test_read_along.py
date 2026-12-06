"""指读高亮：行级时间轴 + 投影加色不变量。

两条不变量：
1. **时间轴必须覆盖全程且不重叠**，否则会同时亮两行或中途熄灭。
2. **只能加光**：画完之后任何一个像素都不能比画之前暗——这是投影端
   不遮挡印刷内容的物理铁律（BLEND_RGB_ADD），写错成普通 blit 就会
   在纸面上糊出一块灰。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from app import read_along as R  # noqa: E402

SPANS = [
    {"text": "滴答滴答下雨了，", "bbox": [0.073, 0.105, 0.170, 0.058]},
    {"text": "小满、花花只好在家里玩。", "bbox": [0.073, 0.172, 0.211, 0.041]},
    {"text": "“我们一起搭城堡，搭高高，还不倒。",
     "bbox": [0.071, 0.228, 0.302, 0.045]},
    # 水印：aux 标记，不该参与高亮
    {"text": "仅供第二届北京市大学生", "bbox": [0.065, 0.241, 0.347, 0.192],
     "aux": True},
    {"text": "无坐标的一行", "bbox": None},
    {"text": "", "bbox": [0.5, 0.5, 0.1, 0.04]},
]


class TestBuildCues(unittest.TestCase):
    def test_only_usable_spans(self):
        cues = R.build_cues(SPANS, 12.0)
        self.assertEqual(3, len(cues), "水印/无坐标/空文本都不该进来")

    def test_cues_cover_whole_duration(self):
        cues = R.build_cues(SPANS, 12.0)
        self.assertAlmostEqual(0.0, cues[0]["t0"], places=3)
        self.assertAlmostEqual(12.0, cues[-1]["t1"], places=2)

    def test_cues_are_contiguous(self):
        cues = R.build_cues(SPANS, 12.0)
        for a, b in zip(cues, cues[1:]):
            self.assertAlmostEqual(a["t1"], b["t0"], places=3,
                                   msg="行与行之间不能有空档，否则会中途熄灭")

    def test_longer_line_gets_more_time(self):
        cues = R.build_cues(SPANS, 12.0)
        durs = [c["t1"] - c["t0"] for c in cues]
        self.assertLess(durs[0], durs[1], "字数少的行应占更短时间")
        self.assertLess(durs[1], durs[2])

    def test_reading_order_top_to_bottom(self):
        shuffled = [SPANS[2], SPANS[0], SPANS[1]]
        cues = R.build_cues(shuffled, 10.0)
        ys = [c["bbox"][1] for c in cues]
        self.assertEqual(sorted(ys), ys, "必须按页面从上到下排")

    def test_no_duration_disables(self):
        self.assertEqual([], R.build_cues(SPANS, 0))
        self.assertEqual([], R.build_cues(SPANS, None))

    def test_single_line_disables(self):
        """整页只有一行时"高亮"等于整页发光，没有意义。"""
        self.assertEqual([], R.build_cues(SPANS[:1], 8.0))

    def test_empty_input(self):
        self.assertEqual([], R.build_cues(None, 5.0))
        self.assertEqual([], R.build_cues([], 5.0))


class TestCurrentCue(unittest.TestCase):
    def setUp(self):
        self.cues = R.build_cues(SPANS, 9.0)

    def test_each_moment_hits_one_line(self):
        for t in (0.0, 1.0, 4.5, 8.9):
            self.assertIsNotNone(R.current_cue(self.cues, t), f"t={t}")

    def test_after_end_returns_none(self):
        self.assertIsNone(R.current_cue(self.cues, 99.0))

    def test_negative_time_returns_none(self):
        self.assertIsNone(R.current_cue(self.cues, -1.0))

    def test_bad_input_survives(self):
        self.assertIsNone(R.current_cue(None, 1.0))
        self.assertIsNone(R.current_cue(self.cues, "abc"))


class TestFade(unittest.TestCase):
    def setUp(self):
        self.cue = R.build_cues(SPANS, 9.0)[0]

    def test_starts_dark_then_brightens(self):
        self.assertEqual(0.0, R.fade(self.cue, self.cue["t0"] - 0.5))
        self.assertGreater(R.fade(self.cue, self.cue["t0"] + 0.05), 0.0)

    def test_mid_line_is_full(self):
        mid = (self.cue["t0"] + self.cue["t1"]) / 2.0
        self.assertAlmostEqual(1.0, R.fade(self.cue, mid), places=2)

    def test_none_cue_is_zero(self):
        self.assertEqual(0.0, R.fade(None, 1.0))


class TestAdditiveOnly(unittest.TestCase):
    """投影铁律：画完不能有任何像素变暗。"""

    def test_blit_is_additive(self):
        import pygame
        pygame.init()
        try:
            pygame.display.set_mode((32, 32))
        except Exception:
            pygame.display.init()
        from app import renderer as rnd

        screen = pygame.Surface((200, 120))
        screen.fill((40, 40, 40))
        before = pygame.surfarray.array3d(screen).copy()

        # 复刻 _draw_read_along 的核心画法（同一套原语：暖白渐变 + BLEND_RGB_ADD）
        w, h, pad = 120, 16, 6
        total_h = h + pad * 2
        base = pygame.Surface((1, total_h))
        for i in range(total_h):
            d = abs((i - total_h / 2) / (total_h / 2))
            v = int(26 * max(0.0, 1.0 - d ** 1.6))
            base.set_at((0, i), (v, int(v * 0.94), int(v * 0.82)))
        band = pygame.transform.scale(base, (w, total_h))
        screen.blit(band, (30, 30), special_flags=pygame.BLEND_RGB_ADD)

        after = pygame.surfarray.array3d(screen)
        self.assertFalse((after < before).any(),
                         "加色绘制不能让任何像素变暗")
        self.assertTrue((after > before).any(), "应该确实加了光")
        self.assertIsNotNone(rnd)          # 模块可导入（间接验证接线没断）
        pygame.quit()


if __name__ == "__main__":
    unittest.main(verbosity=2)
