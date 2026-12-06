"""自动标定：棋盘格 / ArUco 两条后端在合成相机图上的精度与降级行为。"""
import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np

from app import calib, calib_auto, config as C

CAM_W, CAM_H = C.CAM_W, C.CAM_H


def _true_homography() -> np.ndarray:
    """一条"真实"的相机→画布单应：画布四角落在相机画面内的透视四边形上。"""
    canvas = calib.projected_corners(0.0)
    quad = np.array([[150.0, 60.0], [1770.0, 100.0],
                     [1840.0, 1040.0], [90.0, 1000.0]], dtype=np.float64)
    return calib.solve_homography(quad, canvas)


def _camera_view(canvas_img: np.ndarray, H_cam_to_canvas) -> np.ndarray:
    """按 H 把画布图案反投成"相机拍到的样子"。"""
    M = np.linalg.inv(np.asarray(H_cam_to_canvas, dtype=np.float64))
    return cv2.warpPerspective(canvas_img, M, (CAM_W, CAM_H),
                               flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def _h_error_mm(H1, H2) -> float:
    """两个单应在幅面内的最大差异（毫米）。"""
    pts = np.array([[400.0, 300.0], [1400.0, 300.0],
                    [1500.0, 800.0], [500.0, 800.0]])
    d = calib.apply_homography(H1, pts) - calib.apply_homography(H2, pts)
    return float(np.abs(d).max() / C.PX_PER_M * 1000.0)


class TestPatternGeometry(unittest.TestCase):
    def test_checker_inner_corners(self):
        pts = calib_auto.checker_canvas_points()
        cols, rows = C.CHECKER_SQUARES
        self.assertEqual(len(pts), (cols - 1) * (rows - 1))
        # 行优先：相邻两点间距 = 格边长
        self.assertAlmostEqual(pts[1][0] - pts[0][0], C.CHECKER_SQ_PX, places=6)
        self.assertAlmostEqual(pts[cols - 1][1] - pts[0][1], C.CHECKER_SQ_PX, places=6)
        self.assertTrue((pts >= 0).all() and (pts[:, 0] <= C.OUT_W).all())

    def test_first_corner_is_top_left(self):
        """棋盘格自身无方向信息，定序必须落在"画面里 x+y 最小的角"。"""
        H_true = _true_homography()
        frame = _camera_view(calib_auto.render_pattern(calib_auto.CHECKER), H_true)
        det, canvas = calib_auto.detect_checkerboard(frame)
        cols, rows = C.CHECKER_SQUARES
        np.testing.assert_allclose(canvas[0], calib_auto.checker_canvas_points()[0],
                                   atol=1e-6)
        grid = det.reshape(rows - 1, cols - 1, 2)
        corners = np.array([grid[0, 0], grid[0, -1], grid[-1, 0], grid[-1, -1]])
        self.assertEqual(int(np.argmin(corners[:, 0] + corners[:, 1])), 0)

    def test_aruco_canvas_corners(self):
        quads = calib_auto.aruco_canvas_corners()
        self.assertEqual(sorted(quads), sorted(C.ARUCO_IDS))
        for quad in quads.values():
            self.assertEqual(quad.shape, (4, 2))
            side = np.linalg.norm(quad[1] - quad[0])
            self.assertAlmostEqual(side, C.ARUCO_MARKER_PX, places=6)


class TestCheckerCalibration(unittest.TestCase):
    def setUp(self):
        self.H_true = _true_homography()
        canvas = calib_auto.render_pattern(calib_auto.CHECKER)
        self.frame = _camera_view(canvas, self.H_true)

    def test_recovers_homography(self):
        cal = calib_auto.auto_calibrate(self.frame, calib_auto.CHECKER, fallback=False)
        self.assertIsNotNone(cal)
        self.assertLess(_h_error_mm(cal.matrix, self.H_true), 1.5)
        self.assertLess(cal.residual_mm, C.REPROJ_TOL_MM)
        self.assertTrue(cal.ok())

    def test_calibration_fields_compatible(self):
        cal = calib_auto.auto_calibrate(self.frame, calib_auto.CHECKER, fallback=False)
        self.assertEqual(np.asarray(cal.src).shape, (4, 2))
        self.assertEqual(np.asarray(cal.H).shape, (3, 3))
        # src 是画布四角反算回相机的点，正投影应回到画布四角
        back = cal.camera_to_frame(cal.src)
        np.testing.assert_allclose(back, calib.projected_corners(), atol=1e-6)

    def test_survives_noise_and_blur(self):
        rng = np.random.default_rng(0)
        noisy = self.frame.astype(np.int16) + rng.normal(0, 6, self.frame.shape).astype(np.int16)
        noisy = np.clip(noisy, 0, 255).astype(np.uint8)
        noisy = cv2.GaussianBlur(noisy, (3, 3), 0)
        cal = calib_auto.auto_calibrate(noisy, calib_auto.CHECKER, fallback=False)
        self.assertIsNotNone(cal)
        self.assertLess(_h_error_mm(cal.matrix, self.H_true), 3.0)

    def test_rejects_blank_frame(self):
        blank = np.zeros((CAM_H, CAM_W, 3), np.uint8)
        self.assertIsNone(calib_auto.auto_calibrate(blank, calib_auto.CHECKER,
                                                    fallback=False))


class TestArucoCalibration(unittest.TestCase):
    def setUp(self):
        self.H_true = _true_homography()
        self.canvas = calib_auto.render_pattern(calib_auto.ARUCO)
        self.frame = _camera_view(self.canvas, self.H_true)

    def test_recovers_homography(self):
        cal = calib_auto.auto_calibrate(self.frame, calib_auto.ARUCO, fallback=False)
        self.assertIsNotNone(cal)
        self.assertLess(_h_error_mm(cal.matrix, self.H_true), 2.0)
        self.assertTrue(cal.ok())

    def test_too_few_markers(self):
        """只留一个标记（4 点）不够 8 点条件，直接判失败。"""
        quads = calib_auto.aruco_canvas_corners()
        keep = quads[C.ARUCO_IDS[0]]
        x0, y0 = int(keep[0][0]) - 40, int(keep[0][1]) - 40
        x1, y1 = int(keep[2][0]) + 40, int(keep[2][1]) + 40
        canvas = np.zeros_like(self.canvas)
        canvas[y0:y1, x0:x1] = self.canvas[y0:y1, x0:x1]
        self.assertIsNone(calib_auto.detect_aruco(_camera_view(canvas, self.H_true)))

    def test_blank_frame(self):
        blank = np.zeros((CAM_H, CAM_W, 3), np.uint8)
        self.assertIsNone(calib_auto.detect_aruco(blank))


class TestFallback(unittest.TestCase):
    def test_falls_back_to_manual_four_points(self):
        """没有图案、只有四个白点时，auto_calibrate 应回落手动四点。"""
        frame = np.zeros((CAM_H, CAM_W, 3), np.uint8)
        for p in [(300, 200), (1600, 250), (1550, 850), (250, 800)]:
            cv2.circle(frame, p, 20, (255, 255, 255), -1)
        cal = calib_auto.auto_calibrate(frame, calib_auto.CHECKER)
        self.assertIsNotNone(cal)
        self.assertEqual(np.asarray(cal.src).shape, (4, 2))

    def test_no_fallback_returns_none(self):
        frame = np.zeros((CAM_H, CAM_W, 3), np.uint8)
        self.assertIsNone(calib_auto.auto_calibrate(frame, calib_auto.ARUCO,
                                                    fallback=False))

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            calib_auto.auto_calibrate(np.zeros((10, 10, 3), np.uint8), "sift")


class TestSaveIfBetter(unittest.TestCase):
    @staticmethod
    def _calib(residual_mm: float) -> calib.Calibration:
        pts = calib.projected_corners()
        cal = calib.Calibration.from_points(pts, pts)
        cal.residual_mm = residual_mm
        cal.created = time.time()
        return cal

    def test_keeps_better_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "calib.json"
            self.assertTrue(calib_auto.save_if_better(self._calib(0.5), path))
            self.assertFalse(calib_auto.save_if_better(self._calib(0.9), path))
            self.assertAlmostEqual(calib.Calibration.load(path).residual_mm, 0.5)
            self.assertTrue(calib_auto.save_if_better(self._calib(0.3), path))
            self.assertAlmostEqual(calib.Calibration.load(path).residual_mm, 0.3)


if __name__ == "__main__":
    unittest.main()
