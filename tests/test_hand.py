"""指尖停留 / 手势保持（纯逻辑）。"""
import unittest

import numpy as np

from app import hand
from app.hand import DwellTracker, GestureHold


class TestDwell(unittest.TestCase):
    def test_trigger_once(self):
        d = DwellTracker(dwell_ms=800, tol_mm=8)
        self.assertFalse(d.update((100.0, 100.0), 0.0).triggered)
        self.assertFalse(d.update((103.0, 102.0), 0.4).triggered)
        self.assertTrue(d.update((104.0, 101.0), 0.81).triggered)
        self.assertFalse(d.update((104.0, 101.0), 1.0).triggered)

    def test_move_resets(self):
        d = DwellTracker(dwell_ms=800, tol_mm=8)
        d.update((0.0, 0.0), 0.0)
        r = d.update((30.0, 0.0), 0.5)
        self.assertFalse(r.triggered)
        self.assertAlmostEqual(r.displacement, 30.0)
        self.assertFalse(d.update((30.0, 0.0), 0.9).triggered)
        self.assertTrue(d.update((31.0, 0.0), 1.31).triggered)

    def test_none_resets(self):
        d = DwellTracker(dwell_ms=800, tol_mm=8)
        d.update((0.0, 0.0), 0.0)
        d.update(None, 0.5)
        self.assertFalse(d.update((0.0, 0.0), 1.0).triggered)

    def test_progress_matches_dwell(self):
        """进度环的数据来源：0 -> 1 线性，满 1 的同一帧触发。"""
        d = DwellTracker(dwell_ms=1200, tol_mm=8)
        self.assertEqual(d.update((10.0, 10.0), 0.0).progress, 0.0)
        self.assertAlmostEqual(d.update((10.0, 10.0), 0.6).progress, 0.5, places=3)
        r = d.update((10.0, 10.0), 1.2)
        self.assertTrue(r.triggered)
        self.assertAlmostEqual(r.progress, 1.0, places=3)

    def test_progress_resets_when_leaving(self):
        d = DwellTracker(dwell_ms=1200, tol_mm=8)
        d.update((0.0, 0.0), 0.0)
        self.assertAlmostEqual(d.update((0.0, 0.0), 0.9).progress, 0.75, places=3)
        self.assertEqual(d.update(None, 0.95).progress, 0.0)
        self.assertEqual(d.update((0.0, 0.0), 1.0).progress, 0.0)

    def test_peek_does_not_reset_or_fire(self):
        """手部检测每 3 帧才跑一次，跳过的帧只能推进进度，不能清零也不能触发。"""
        d = DwellTracker(dwell_ms=1200, tol_mm=8)
        d.update((0.0, 0.0), 0.0)
        r = d.peek(0.6)
        self.assertAlmostEqual(r.progress, 0.5, places=3)
        self.assertFalse(r.triggered)
        r = d.peek(1.3)                 # 已超时，但没喂新样本，先不判触发
        self.assertFalse(r.triggered)
        self.assertAlmostEqual(r.progress, 1.0, places=3)
        # 下一帧真的检测到手指还在原地 → 立刻触发，计时没有被跳帧打断
        self.assertTrue(d.update((1.0, 1.0), 1.33).triggered)

    def test_skip_frames_still_reaches_threshold(self):
        """模拟 60 fps 下每 3 帧才检测一次的手部节奏。"""
        d = DwellTracker(dwell_ms=1200, tol_mm=8)
        fired = False
        for k in range(80):
            now = k / 60.0
            if k % 3 == 0:
                fired = d.update((0.0, 0.0), now).triggered or fired
            else:
                d.peek(now)
        self.assertTrue(fired)

    def test_peek_without_anchor_is_idle(self):
        d = DwellTracker(dwell_ms=1200, tol_mm=8)
        self.assertFalse(d.peek(1.0).active)

    def test_slow_circle_never_fires(self):
        """慢慢画圈：离锚点始终 < 8 mm，但一直在动，不能算停留。

        这是"划了很久也被判成一次点击"的根因——只看位移、不看路程。
        """
        import math
        d = DwellTracker(dwell_ms=1200, tol_mm=8, path_mm=19)
        fired = False
        n = 60
        for k in range(n + 1):
            now = 1.6 * k / n
            ang = 2 * math.pi * 3 * k / n          # 1.6 s 里转 3 圈
            pos = (6.0 * math.cos(ang), 6.0 * math.sin(ang))   # 半径 6 mm
            fired = d.update(pos, now).triggered or fired
        self.assertFalse(fired)

    def test_still_finger_still_fires(self):
        """指尖基本不动（±1.5 mm 抖动）时仍要能触发。"""
        import math
        d = DwellTracker(dwell_ms=1200, tol_mm=8, path_mm=60)
        fired = False
        n = 40
        for k in range(n + 1):
            now = 1.4 * k / n
            jitter = 1.5 * math.sin(6 * now)
            fired = d.update((jitter, jitter * 0.5), now).triggered or fired
        self.assertTrue(fired)


    def test_jittery_still_finger_fires_with_production_path(self):
        """回归：15Hz 逐帧 ±2.5mm 抖动、生产 path_mm=19 时停住仍要触发。

        旧实现把抖动计入累计路程，~0.4s 就撞满 19mm 反复清零，永远指不中。
        """
        import math
        d = DwellTracker(dwell_ms=1200, tol_mm=8, path_mm=19)
        fired = False
        n = 21  # 1.4 s @ 15 Hz
        for k in range(n + 1):
            now = 1.4 * k / n
            jx = 2.5 * math.sin(13 * now) + 1.5 * math.sin(31 * now + 1)
            jy = 2.5 * math.cos(17 * now) + 1.5 * math.sin(29 * now)
            fired = d.update((jx, jy), now).triggered or fired
        self.assertTrue(fired)

    def test_wobbly_hold_fires_with_relaxed_tol(self):
        """回归：孩子指住时指尖慢晃到离锚点 ~10mm（>8 旧容差、<12 新容差）。

        旧 8mm 容差下位移频繁超限反复清零→指不中；放宽到 12mm 后能停住触发。
        用生产默认容差（C.POINT_DWELL_TOL_MM）断言触发，并对照 8mm 不触发。
        """
        import math
        from app import config as C

        def run(tol):
            d = DwellTracker(dwell_ms=1200, tol_mm=tol, path_mm=19)
            fired = False
            n = 21
            for k in range(n + 1):
                now = 1.4 * k / n
                fired = d.update((10.0 * math.sin(1.31 * now), 0.0), now).triggered or fired
            return fired

        self.assertFalse(run(8.0))                 # 旧紧容差：晃到 10mm 就清零
        self.assertTrue(run(C.POINT_DWELL_TOL_MM))  # 生产默认（12mm）：宽容触发


class TestGestureHold(unittest.TestCase):
    def test_hold(self):
        g = GestureHold(hold_ms=500)
        self.assertIsNone(g.update("right", 0.0))
        self.assertIsNone(g.update("right", 0.3))
        self.assertEqual(g.update("right", 0.51), "right")
        self.assertIsNone(g.update("left", 0.6))
        self.assertEqual(g.update("left", 1.2), "left")
        self.assertIsNone(g.update(None, 1.3))


class TestOnnxOutputs(unittest.TestCase):
    def test_split_coords_and_score_by_name(self):
        coords = np.zeros((1, 63), dtype=np.float32)
        coords[0, 0] = 0.5
        outs = [np.array([[0.9]], np.float32),
                np.array([[0.0]], np.float32),
                coords]
        xy, score = hand._split_onnx_outputs(
            outs, ("hand_score", "handedness", "xyz_x21"))
        self.assertAlmostEqual(score, 0.9, places=4)
        self.assertEqual(xy.size, 63)
        self.assertAlmostEqual(float(xy[0]), 0.5, places=4)

    def test_coords_found_without_names(self):
        xy, score = hand._split_onnx_outputs([np.zeros((1, 63), np.float32)])
        self.assertIsNotNone(xy)
        self.assertIsNone(score)

    def test_fallback_roi_is_bottom_center(self):
        frame = np.zeros((480, 640, 3), np.uint8)
        x0, y0, x1, y1 = hand._fallback_roi(frame)
        self.assertEqual((x0, y0, x1, y1), (96, 192, 544, 480))


if __name__ == "__main__":
    unittest.main()
