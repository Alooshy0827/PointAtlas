"""DriftMonitor 运行时漂移自检：start/tick 必须能用真实 Calibration 跑通。

回归 bug：DriftMonitor.start/tick 曾把模块函数 calib.projected_corners()
当成 Calibration 实例方法调用（calib.projected_corners()，calib 是实例），
每 10 min 的定时自检一触发就 AttributeError 崩掉整个投影 app。短测试跑不到
10 min 所以从未暴露。这里用真实标定实例直接覆盖 start/tick 两条路径。
"""
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import unittest

import cv2
import numpy as np

from app import calib, config as C
from app import main as main_mod


class _FakeCamera:
    def __init__(self, frame):
        self._frame = frame

    def read(self):
        return (self._frame is not None, self._frame, None)


def _identity_calib():
    pts = calib.projected_corners()
    return calib.Calibration.from_points(pts, pts)


def _frame_with_dots(expected):
    frame = np.zeros((C.CAM_H, C.CAM_W, 3), np.uint8)
    for x, y in np.asarray(expected).reshape(-1, 2):
        cv2.circle(frame, (int(round(x)), int(round(y))),
                   int(C.CALIB_DOT_R_PX), (255, 255, 255), -1, cv2.LINE_AA)
    return frame


class TestDriftMonitor(unittest.TestCase):
    def setUp(self):
        self.cal = _identity_calib()
        self.mon = main_mod.DriftMonitor(period=600.0)

    def _measure(self, frame, now=1000.0):
        """跑一次完整自检；返回测量值（首次会是 None=建立基线）。"""
        self.mon.start(now=now, calib=self.cal)
        return self.mon.tick(now=now + C.CALIB_DRIFT_HOLD_S + 0.05,
                             camera=_FakeCamera(frame), calib=self.cal)

    def test_start_builds_canvas_without_crash(self):
        # 崩溃回归：start 内部必须用模块函数 projected_corners()，不是实例方法
        self.mon.start(now=1000.0, calib=self.cal)
        self.assertTrue(self.mon.active)
        self.assertIsNotNone(self.mon._surf)

    def test_tick_returns_none_during_hold(self):
        self.mon.start(now=1000.0, calib=self.cal)
        mm = self.mon.tick(now=1000.0, camera=_FakeCamera(None), calib=self.cal)
        self.assertIsNone(mm)
        self.assertTrue(self.mon.active)

    def test_first_check_records_baseline_without_alarm(self):
        """首检只记录基线：幅面角的静态偏差（书页弯曲/畸变）不算故障。"""
        expected = self.cal.frame_to_camera(calib.projected_corners())
        frame = _frame_with_dots(expected)
        mm = self._measure(frame)
        self.assertIsNone(mm)
        self.assertIsNotNone(self.mon.baseline_cam)
        self.assertFalse(self.mon.active)   # 测完自动停并重新排期

    def test_tick_measures_near_zero_change_after_baseline(self):
        expected = self.cal.frame_to_camera(calib.projected_corners())
        frame = _frame_with_dots(expected)
        self._measure(frame, now=1000.0)
        mm = self._measure(frame, now=2000.0)
        self.assertIsNotNone(mm)
        self.assertLess(mm, 1.0)

    def test_static_offset_does_not_trip_alarm(self):
        """白点整体偏 6 px（真机静态偏差）时，基线与复测都偏，变化量为 0。"""
        base = calib.projected_corners()
        expected = self.cal.frame_to_camera(base)
        expected = expected + np.array([6.0, 6.0])
        frame = _frame_with_dots(expected)
        self.assertIsNone(self._measure(frame, now=1000.0))
        mm = self._measure(frame, now=2000.0)
        self.assertIsNotNone(mm)
        self.assertLess(mm, 1.0)

    def test_tick_detects_shift_as_drift(self):
        base = calib.projected_corners()
        delta = np.array([C.PX_PER_M * 5.0 / 1000.0, 0.0])
        expected = self.cal.frame_to_camera(base)
        self._measure(_frame_with_dots(expected), now=1000.0)
        shifted = self.cal.frame_to_camera(base + delta)
        frame = _frame_with_dots(shifted)
        mm = self._measure(frame, now=2000.0)
        self.assertIsNotNone(mm)
        self.assertAlmostEqual(mm, 5.0, delta=0.5)

    def test_new_calibration_resets_baseline(self):
        expected = self.cal.frame_to_camera(calib.projected_corners())
        self._measure(_frame_with_dots(expected), now=1000.0)
        self.assertIsNotNone(self.mon.baseline_cam)
        self.mon.reset()
        self.assertIsNone(self.mon.baseline_cam)


if __name__ == "__main__":
    unittest.main()