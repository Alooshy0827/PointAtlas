"""多帧选帧和 OCR 增强的离线回归。"""
import unittest

import cv2
import numpy as np

from tools import frame_fusion
from backend.agents import ocr_enhance


class TestFrameFusion(unittest.TestCase):
    def test_select_best_prefers_sharp(self):
        sharp = np.zeros((120, 160, 3), np.uint8)
        cv2.putText(sharp, "A", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 2,
                    (255, 255, 255), 3)
        blur = cv2.GaussianBlur(sharp, (31, 31), 0)
        out = frame_fusion.select_best([(0.0, blur), (0.1, sharp)])
        self.assertIs(out, sharp)

    def test_median_fusion_keeps_shape(self):
        a = np.full((10, 10, 3), 10, np.uint8)
        b = np.full((10, 10, 3), 20, np.uint8)
        c = np.full((10, 10, 3), 30, np.uint8)
        out = frame_fusion.median_fusion([(0, a), (1, b), (2, c)])
        self.assertEqual(out.shape, a.shape)
        self.assertTrue(np.all(out == 20))


class TestOcrEnhance(unittest.TestCase):
    def test_info_has_switch(self):
        info = ocr_enhance.info()
        self.assertIn("sr_mode", info)
        self.assertIn("enhance", info)

    def test_iou(self):
        a = [(0, 0), (10, 0), (10, 10), (0, 10)]
        b = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertAlmostEqual(ocr_enhance._iou(a, b), 1.0)

    def test_crop_rect_clamped(self):
        box = [(0, 0), (500, 0), (500, 500), (0, 500)]
        x, y, w, h = ocr_enhance._crop_rect(box, (100, 100, 3))
        self.assertEqual((x, y), (0, 0))
        self.assertLessEqual(w, 100)
        self.assertLessEqual(h, 100)


if __name__ == "__main__":
    unittest.main()
