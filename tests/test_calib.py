"""四点单应标定：几何正确性 + 白点检测 + 持久化。"""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from app import calib, config as C


class TestHomography(unittest.TestCase):
    def test_identity(self):
        pts = calib.projected_corners()
        calib_result = calib.Calibration.from_points(pts, pts)
        np.testing.assert_allclose(calib_result.matrix, np.eye(3), atol=1e-9)
        self.assertAlmostEqual(calib_result.residual_mm, 0.0, places=6)

    def test_translation_scale(self):
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        dst = src * 1.1 + np.array([30.0, -20.0])
        H = calib.solve_homography(src, dst)
        mapped = calib.apply_homography(H, src)
        np.testing.assert_allclose(mapped, dst, atol=1e-6)
        self.assertLess(calib.reprojection_errors(H, src, dst).max(), 1e-6)

    def test_degenerate(self):
        pts = np.zeros((4, 2))
        with self.assertRaises(ValueError):
            calib.solve_homography(pts, calib.projected_corners())

    def test_order_quad(self):
        pts = np.array([[10, 10], [100, 12], [98, 90], [12, 88]], float)
        shuffled = pts[[2, 0, 3, 1]]
        np.testing.assert_allclose(calib.order_quad(shuffled), pts)

    def test_rotated_corners_survive_any_detection_order(self):
        from itertools import permutations
        from app import page

        corners = np.array([[100, 20], [180, 100], [100, 180], [20, 100]], dtype=float)
        for indices in permutations(range(4)):
            detected = corners[list(indices)]
            for order, dtype in ((calib.order_quad, np.float64), (page.order_quad, np.float32)):
                result = order(detected)
                self.assertEqual(result.dtype, dtype)
                np.testing.assert_array_equal(result, corners)
        mapping = calib.Calibration.from_points(corners, calib.projected_corners())
        np.testing.assert_allclose(mapping.camera_to_frame(corners), calib.projected_corners(), atol=1e-6)


class TestPersistence(unittest.TestCase):
    def test_save_load(self):
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        c = calib.Calibration.from_points(src, calib.projected_corners())
        with tempfile.TemporaryDirectory() as d:
            path = c.save(Path(d) / "calib.json")
            loaded = calib.Calibration.load(path)
        self.assertIsNotNone(loaded)
        np.testing.assert_allclose(loaded.matrix, c.matrix, atol=1e-9)
        self.assertTrue(loaded.ok())

    def test_missing(self):
        self.assertIsNone(calib.Calibration.load(Path("definitely_missing.json")))

    def test_invalid_matrix_and_residual_cannot_start_projection(self):
        import json
        valid = dict(src=[], dst=[], H=np.eye(3).tolist(), residual_px=0, residual_mm=0, created=0)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "calib.json"
            for fields in ({"H": [[1], [0, 1], [0, 0, 1]]}, {"H": np.zeros((3, 3)).tolist()},
                           {"H": [["bad"] * 3] * 3}, {"H": np.full((3, 3), np.nan).tolist()},
                           {"residual_mm": "bad"}, {"residual_mm": -1}):
                with self.subTest(fields=fields):
                    path.write_text(json.dumps({**valid, **fields}), encoding="utf-8")
                    self.assertIsNone(calib.Calibration.load(path))

    def test_save_leaves_no_tmp(self):
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        c = calib.Calibration.from_points(src, calib.projected_corners())
        with tempfile.TemporaryDirectory() as d:
            path = c.save(Path(d) / "calib.json")
            leftovers = list(path.parent.glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_interrupted_save_keeps_old_file(self):
        """断电/崩溃场景：新写失败时旧 calib.json 必须仍可加载。"""
        from unittest import mock

        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        old = calib.Calibration.from_points(src, calib.projected_corners())
        new = calib.Calibration.from_points(src * 1.01, calib.projected_corners())
        with tempfile.TemporaryDirectory() as d:
            path = old.save(Path(d) / "calib.json")
            with mock.patch.object(Path, "write_text",
                                   side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    new.save(path)
            loaded = calib.Calibration.load(path)
            leftovers = list(path.parent.glob("*.tmp"))
        self.assertIsNotNone(loaded)
        np.testing.assert_allclose(loaded.matrix, old.matrix, atol=1e-9)
        self.assertEqual(leftovers, [])


class TestWhiteDots(unittest.TestCase):
    def test_find_four_dots(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        pts = [(300, 200), (1600, 250), (1550, 850), (250, 800)]
        for p in pts:
            cv2.circle(frame, p, 18, (255, 255, 255), -1)
        found = calib.find_white_dots(frame)
        self.assertIsNotNone(found)
        self.assertEqual(found.shape, (4, 2))
        # 排序后左上/右下应对应
        self.assertLess(found[0][0], found[1][0])
        self.assertLess(found[0][1], found[3][1])

    def test_too_few(self):
        frame = np.zeros((480, 640, 3), np.uint8)
        cv2.circle(frame, (100, 100), 15, (255, 255, 255), -1)
        self.assertIsNone(calib.find_white_dots(frame))


class TestDrift(unittest.TestCase):
    def test_locate_dots_ignores_bright_page(self):
        """已知大致位置时，白纸/灯带不会被误认成投影白点。"""
        frame = np.full((1080, 1920, 3), 40, np.uint8)
        cv2.rectangle(frame, (300, 300), (1600, 900), (248, 248, 248), -1)
        expect = np.array([[500, 400], [1400, 400], [1400, 800], [500, 800]],
                          float)
        for x, y in expect:
            cv2.circle(frame, (int(x), int(y)), 22, (255, 255, 255), -1,
                       cv2.LINE_AA)
        got = calib.locate_dots(frame, expect)
        self.assertIsNotNone(got)
        self.assertLess(float(np.abs(got - expect).max()), 3.0)

    def test_locate_dots_low_exposure(self):
        """旧相机自动曝光：白点峰值 ~190（不到 200）也必须能定位。"""
        frame = np.full((1080, 1920, 3), 55, np.uint8)
        cv2.rectangle(frame, (620, 360), (1400, 780), (150, 150, 150), -1)
        expect = np.array([[500, 300], [1450, 300], [1450, 850], [500, 850]],
                          float)
        for x, y in expect:
            cv2.circle(frame, (int(x), int(y)), 22, (192, 192, 192), -1,
                       cv2.LINE_AA)
        got = calib.locate_dots(frame, expect)
        self.assertIsNotNone(got)
        self.assertLess(float(np.abs(got - expect).max()), 3.0)

    def test_locate_dots_low_exposure_rejects_flat_scene(self):
        """曝光低且没有白点时不能把书页边缘当成白点。"""
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        cv2.rectangle(frame, (600, 350), (1500, 830), (150, 150, 150), -1)
        for i in range(20):
            cv2.line(frame, (650, 380 + i * 20), (1450, 380 + i * 20),
                     (90, 90, 90), 2)
        expect = np.array([[500, 300], [1450, 300], [1450, 850], [500, 850]],
                          float)
        self.assertIsNone(calib.locate_dots(frame, expect))

    def test_locate_dots_returns_none_without_blob(self):
        frame = np.zeros((480, 640, 3), np.uint8)
        expect = [[100, 100], [300, 100], [300, 300], [100, 300]]
        self.assertIsNone(calib.locate_dots(frame, expect))

    def test_drift_mm_matches_offset(self):
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        cal = calib.Calibration.from_points(src, calib.projected_corners())
        base = calib.projected_corners()
        np.testing.assert_allclose(
            cal.camera_to_frame(cal.frame_to_camera(base)), base, atol=1e-6)
        self.assertAlmostEqual(calib.drift_mm(cal, cal.frame_to_camera(base)), 0.0,
                               places=4)
        # 幅面上整体偏 PX_PER_M * 0.005 → 残差 5 mm（口径与标定残差一致）
        shift_mm = 5.0
        delta = np.array([C.PX_PER_M * shift_mm / 1000.0, 0.0])
        observed = cal.frame_to_camera(base + delta)
        self.assertAlmostEqual(calib.drift_mm(cal, observed), shift_mm, places=3)

    def test_drift_delta_ignores_static_offset(self):
        """静态几何偏差不算漂移；基线之后整体再移 5 mm 才算。"""
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        cal = calib.Calibration.from_points(src, calib.projected_corners())
        base = cal.frame_to_camera(calib.projected_corners())
        offset = np.array([6.0, -4.0])       # 书页弯曲/畸变的固定偏差
        self.assertAlmostEqual(
            calib.drift_delta_mm(cal, base + offset, base + offset), 0.0,
            places=5)
        shift_mm = 5.0
        delta = np.array([C.PX_PER_M * shift_mm / 1000.0, 0.0])
        moved = cal.frame_to_camera(calib.projected_corners() + delta) + offset
        self.assertAlmostEqual(
            calib.drift_delta_mm(cal, moved, base + offset), shift_mm, delta=0.01)


class TestFingerHeight(unittest.TestCase):
    """指尖视差补偿：抬手越高、离光轴越远，测得的位置越往外偏。"""

    def setUp(self):
        pts = calib.projected_corners()
        self.c = calib.Calibration.from_points(pts, pts)   # 恒等单应
        self.axis = self.c.camera_axis_mm()

    def test_axis_point_unchanged(self):
        px = np.array([[C.CAM_W / 2.0, C.CAM_H / 2.0]])
        np.testing.assert_allclose(self.c.finger_to_mm(px)[0], self.axis, atol=1e-6)

    def test_pulled_toward_axis(self):
        px = np.array([[1500.0, C.CAM_H / 2.0]])
        raw = self.c.camera_to_mm(px)[0]
        fixed = self.c.finger_to_mm(px)[0]
        d = raw[0] - self.axis[0]
        # 残差应为 d · h / H，方向指向光轴
        self.assertAlmostEqual(raw[0] - fixed[0], d * C.POINT_HEIGHT_MM / C.CAM_HEIGHT_MM,
                               places=6)
        self.assertGreater(d, 100.0)

    def test_zero_height_is_identity(self):
        px = np.array([[1500.0, 400.0]])
        np.testing.assert_allclose(
            self.c.finger_to_mm(px, height_mm=0.0)[0],
            self.c.camera_to_mm(px)[0], atol=1e-6)

    def test_corner_correction_under_12mm(self):
        """书角离光轴 ≈258 mm，抬 20 mm 的偏差应在一支笔尖量级。"""
        d_mm = 258.0
        shift = d_mm * C.POINT_HEIGHT_MM / C.CAM_HEIGHT_MM
        self.assertLess(shift, 12.0)
        self.assertGreater(shift, 8.0)

    def test_roundtrip(self):
        px = np.array([[1400.0, 700.0]])
        back = self.c.finger_to_camera(px)
        np.testing.assert_allclose(self.c.finger_to_mm(px)[0],
                                   self.c.camera_to_mm(back)[0], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
