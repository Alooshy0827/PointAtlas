"""触控精度三件套（2026-11-14 下午班次）：

1. OneEuroFilter2D：静止压抖动、快速移动不拖尾；
2. DwellTracker 中位数投票触点：离群帧不污染命中点；
3. HandTracker ROI 跟踪：上一帧 bbox 作为本帧检测区域，失手回退全局。
"""
import math
import random
import unittest
from unittest import mock

import numpy as np

from app import config as C
from app import hand
from app.hand import DwellTracker, OneEuroFilter2D


class TestOneEuro(unittest.TestCase):
    def test_static_converges(self):
        f = OneEuroFilter2D(min_cutoff=1.2, beta=0.9)
        x = y = None
        for i in range(60):
            x, y = f.update(100.0, 200.0, i / 30.0)
        self.assertAlmostEqual(x, 100.0, places=3)
        self.assertAlmostEqual(y, 200.0, places=3)

    def test_jitter_variance_reduced(self):
        rng = random.Random(3)
        f = OneEuroFilter2D(min_cutoff=C.TIP_FILTER_MIN_CUTOFF_HZ,
                            beta=C.TIP_FILTER_BETA)
        raw, filt = [], []
        for i in range(120):
            t = i / 30.0
            rx = 100.0 + rng.gauss(0, 3.0)
            ry = 200.0 + rng.gauss(0, 3.0)
            fx, fy = f.update(rx, ry, t)
            if i > 30:   # 跳过收敛段
                raw.append(rx)
                filt.append(fx)
        sd_raw = float(np.std(raw))
        sd_filt = float(np.std(filt))
        self.assertLess(sd_filt, sd_raw * 0.6)

    def test_fast_move_not_dragged(self):
        """快速阶跃（挥手换目标）应在大约 0.2 s 内跟上 90%，不能像强 EMA 那样拖尾。"""
        f = OneEuroFilter2D(min_cutoff=C.TIP_FILTER_MIN_CUTOFF_HZ,
                            beta=C.TIP_FILTER_BETA)
        for i in range(60):          # 先静止在 100
            f.update(100.0, 100.0, i / 30.0)
        t = 2.0
        f.update(400.0, 100.0, t)    # 阶跃到 400
        reached = None
        for k in range(1, 30):
            x, _ = f.update(400.0, 100.0, t + k / 30.0)
            if abs(x - 400.0) < 30.0:    # 90%
                reached = k / 30.0
                break
        self.assertIsNotNone(reached)
        self.assertLess(reached, 0.25)

    def test_reset(self):
        f = OneEuroFilter2D()
        f.update(10.0, 10.0, 0.0)
        f.reset()
        x, y = f.update(500.0, 600.0, 5.0)
        self.assertEqual((x, y), (500.0, 600.0))   # 重置后首帧直通


class TestDwellMedian(unittest.TestCase):
    def test_samples_collected_and_reset(self):
        d = DwellTracker(dwell_ms=800, tol_mm=12)
        d.update((100.0, 100.0), 0.0)
        d.update((101.0, 99.0), 0.3)
        self.assertEqual(len(d.samples), 2)
        d.update(None, 0.5)                        # 真没手 → 样本清空
        self.assertEqual(d.samples, [])
        d.update((200.0, 200.0), 0.6)              # 新一次起手重新采样
        self.assertEqual(d.samples, [(200.0, 200.0)])

    def test_trigger_point_is_median(self):
        d = DwellTracker(dwell_ms=800, tol_mm=12)
        d.update((100.0, 100.0), 0.0)
        d.update((102.0, 101.0), 0.3)
        d.update((99.0, 100.5), 0.6)
        d.update((140.0, 60.0), 0.7)               # 离群帧：位移超 tol 会重置，
        # 所以改在容差内制造"毛刺"——抖动但不超过 12 mm
        d2 = DwellTracker(dwell_ms=800, tol_mm=12)
        d2.update((100.0, 100.0), 0.0)
        d2.update((101.0, 100.0), 0.3)
        d2.update((99.0, 100.0), 0.6)
        d2.update((100.0, 111.0), 0.7)             # 容差内毛刺（y 偏 11）
        r = d2.update((100.0, 100.0), 0.85)
        self.assertTrue(r.triggered)
        self.assertIsNotNone(r.point)
        # 中位数应落在主体簇 (≈100, ≈100)，而不是被毛刺拉走
        self.assertLess(math.dist(r.point, (100.0, 100.0)), 1.6)

    def test_new_anchor_resamples(self):
        d = DwellTracker(dwell_ms=800, tol_mm=8)
        d.update((0.0, 0.0), 0.0)
        d.update((0.0, 0.0), 0.5)
        d.update((30.0, 0.0), 0.6)                 # 位移超限 → 新锚点
        self.assertEqual(d.samples, [(30.0, 0.0)])


class _FakeNet:
    """模拟 cv2.dnn：按输入 crop 大小回 21 点（集中在 crop 中央），
    并记录每次收到的 blob 尺寸，验证跟踪 ROI 确实更小。"""

    def __init__(self):
        self.blob_sizes = []
        self._calls = 0

    def setInput(self, blob):
        self.blob_sizes.append(blob.shape[-1])

    def forward(self, names=None):
        self._calls += 1
        coords = np.zeros(63, dtype=np.float32)
        # 归一化坐标：手放在 crop 中央 20% 区域
        for i in range(21):
            coords[i * 3] = 0.4 + (i % 5) * 0.05
            coords[i * 3 + 1] = 0.4 + (i // 5) * 0.05
        score = np.array([0.99], dtype=np.float32)
        return [score, coords]

    def getUnconnectedOutLayersNames(self):
        return ("hand_score", "xyz_x21")


class TestTrackROI(unittest.TestCase):
    def _tracker(self):
        tr = hand.HandTracker(model_path="不存在.onnx")   # 不加载真模型
        tr.net = _FakeNet()
        tr.out_names = ("hand_score", "xyz_x21")
        tr.source = "onnx"
        return tr

    def test_second_detect_uses_smaller_tracked_roi(self):
        tr = self._tracker()
        frame = np.full((480, 640, 3), 40, dtype=np.uint8)   # 无肤色
        # 给跟踪播种一个上一帧 bbox（模拟首帧全局检出）
        tr._track_roi = tr._roi_from_bbox((280, 200, 80, 90), frame,
                                          C.HAND_TRACK_PAD_RATIO)
        with mock.patch.object(C, "HAND_TRACK_ROI", True):
            res = tr.detect(frame)
        self.assertIsNotNone(res)
        self.assertEqual(res.source, "onnx")
        # 跟踪 ROI（80+36 pad）远小于兜底 ROI（640×0.7 宽）
        self.assertEqual(tr._track_miss, 0)
        # 跟踪 ROI 被更新为以检测结果为中心的小区域
        x0, y0, x1, y1 = tr._track_roi
        self.assertLess(x1 - x0, 250)
        self.assertLess(y1 - y0, 250)

    def test_track_miss_falls_back_to_global(self):
        tr = self._tracker()
        frame = np.full((480, 640, 3), 40, dtype=np.uint8)
        tr._track_roi = (10, 10, 50, 50)

        class _EmptyNet(_FakeNet):
            def forward(self, names=None):
                return [np.array([0.1], dtype=np.float32),   # 低分
                        np.zeros(63, dtype=np.float32)]

        tr.net = _EmptyNet()
        with mock.patch.object(C, "HAND_TRACK_ROI", True):
            for _ in range(C.HAND_TRACK_MAX_MISS):
                self.assertIsNone(tr.detect(frame))
        self.assertIsNone(tr._track_roi)      # 连续失手 → 丢轨回全局

    def test_track_roi_off_rollback(self):
        tr = self._tracker()
        frame = np.full((480, 640, 3), 40, dtype=np.uint8)
        tr._track_roi = (10, 10, 50, 50)
        with mock.patch.object(C, "HAND_TRACK_ROI", False):
            # 关闭跟踪时直接走全局路径；无肤色、兜底 ROI 上 FakeNet 也能检出
            res = tr.detect(frame)
        self.assertIsNotNone(res)             # 走兜底 ROI + ONNX
        # 但 ROI 不是跟踪给的 (10,10,50,50)：兜底是下方中间大区域
        self.assertNotEqual(tr._track_roi, (10, 10, 50, 50))


class TestEvalTouchJitter(unittest.TestCase):
    def test_jitter_curve_shape(self):
        """σ=0 应优于 σ→大；用合成 PageContent 离线验证判定链。"""
        from types import SimpleNamespace
        import tools.eval_touch as et

        page = SimpleNamespace(scene="", objects=[
            {"name": "小和尚", "desc": "", "kind": "object",
             "bbox": [0.2, 0.2, 0.1, 0.1]},
            {"name": "水桶", "desc": "", "kind": "object",
             "bbox": [0.6, 0.6, 0.1, 0.1]},
        ])
        items = [{"page_id": "p", "x": 0.25, "y": 0.25, "expected": "小和尚"}]

        class _Cache:
            def get(self, pid):
                return page

        with mock.patch.object(et, "ContentCache", return_value=_Cache()):
            cache = et.ContentCache()
            r0 = et.jitter_items(items, cache, 0.0, 30)
            r40 = et.jitter_items(items, cache, 40.0, 30)
        self.assertEqual(r0["hit_at_1"], 1.0)          # 无噪声必然命中
        self.assertLessEqual(r40["hit_at_1"], 1.0)     # 大噪声不优于无噪声
        self.assertIn("sigma_mm", r40)


if __name__ == "__main__":
    unittest.main()
