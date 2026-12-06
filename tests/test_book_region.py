"""书页矫正的可信度保护：不能把整页 PDF 裁成一个小物件。"""
import unittest

import cv2
import numpy as np

from backend.agents import book_region


class TestBookRegion(unittest.TestCase):
    def test_tiny_object_does_not_replace_page(self):
        img = np.full((1200, 800, 3), 255, np.uint8)
        cv2.rectangle(img, (150, 800), (500, 1100), (30, 30, 30), -1)
        out = book_region.detect_book_page(img)
        self.assertEqual(out.shape[:2], img.shape[:2])

    def test_flat_page_without_edges_returns_original(self):
        img = np.full((1200, 800, 3), 245, np.uint8)
        out = book_region.detect_book_page(img)
        self.assertEqual(out.shape[:2], img.shape[:2])

    def test_photo_like_page_is_cropped(self):
        img = np.full((1400, 1000, 3), 20, np.uint8)
        cv2.rectangle(img, (150, 150), (850, 1250), (250, 250, 250), -1)
        out = book_region.detect_book_page(img)
        h, w = out.shape[:2]
        self.assertGreater(w, 600)
        self.assertGreater(h, 1000)
        self.assertLess(w, 1000)

    def test_plausible_quad_rejects_thin_strip(self):
        shape = (1600, 1300, 3)
        strip = np.array([[0, 800], [1300, 800], [1300, 860], [0, 860]],
                         dtype=np.float32)
        self.assertFalse(book_region._plausible_quad(strip, shape))

    def test_plausible_quad_rejects_illustration_band(self):
        shape = (1600, 1300, 3)
        band = np.array([[80, 300], [1180, 300], [1180, 800], [80, 800]],
                        dtype=np.float32)
        self.assertFalse(book_region._plausible_quad(band, shape))

    def test_plausible_quad_accepts_book_page(self):
        shape = (1600, 1300, 3)
        page = np.array([[200, 150], [1100, 150], [1100, 1450], [200, 1450]],
                        dtype=np.float32)
        self.assertTrue(book_region._plausible_quad(page, shape))


if __name__ == "__main__":
    unittest.main()
