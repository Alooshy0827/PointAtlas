"""探索视频等比适配：绝不拉伸变形，黑边在加色叠加下等于透明。"""
import unittest

import numpy as np

from app import main as main_mod


class TestFitLetterbox(unittest.TestCase):
    def test_square_pillarboxed_not_stretched(self):
        frame = np.full((100, 100, 3), 200, np.uint8)
        out = main_mod.fit_letterbox(frame, (200, 100))
        self.assertEqual(out.shape, (100, 200, 3))
        self.assertTrue((out[:, 50:150] == 200).all())   # 内容居中 100×100
        self.assertTrue((out[:, :50] == 0).all())        # 左黑边
        self.assertTrue((out[:, 150:] == 0).all())       # 右黑边

    def test_exact_aspect_fills_no_bars(self):
        frame = np.full((1080, 1920, 3), 123, np.uint8)
        out = main_mod.fit_letterbox(frame, (1920, 1080))
        self.assertEqual(out.shape, (1080, 1920, 3))
        self.assertTrue((out == 123).all())

    def test_non_16_9_preserves_ratio(self):
        # comfy 默认 640×368（按 16 对齐，并非精确 16:9）：等比缩放后
        # 非黑区域宽高比必须仍等于源比例，而不是被拉成 1920/1080。
        frame = np.full((368, 640, 3), 90, np.uint8)
        out = main_mod.fit_letterbox(frame, (1920, 1080))
        self.assertEqual(out.shape, (1080, 1920, 3))
        cols = np.where(out.any(axis=(0, 2)))[0]
        rows = np.where(out.any(axis=(1, 2)))[0]
        w = cols[-1] - cols[0] + 1
        h = rows[-1] - rows[0] + 1
        self.assertAlmostEqual(w / h, 640 / 368, delta=0.02)


if __name__ == "__main__":
    unittest.main()