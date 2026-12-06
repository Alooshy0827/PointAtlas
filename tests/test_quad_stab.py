"""四角时域稳定（PageTracker._stabilize_quad）回归。

静置绘本实测单帧四角抖动 mean 25px / p95 87px，会污染 warp 与指读命中。
这里验证 EMA 融合降抖、离群保持、持续挪动重新播种、α=1 旁路（回滚开关），
以及 update 接线（obs.quad 走稳定器、书丢失清空稳定器）。合成图，无需相机。
"""
import unittest
from unittest import mock

import numpy as np

from app import config as C
from app import page
from tests.test_page import make_frame


BASE = np.array([[400, 300], [1400, 320], [1380, 800], [420, 780]],
                dtype=np.float64)
SHAPE = (1080, 1920)


def noisy_quad(rng, sigma):
    return BASE + rng.normal(0.0, sigma, BASE.shape)


class TestStabilizeMethod(unittest.TestCase):
    def test_first_frame_seeds_ordered(self):
        pt = page.PageTracker(diff_threshold=0.02)
        out = pt._stabilize_quad(BASE, SHAPE)
        np.testing.assert_allclose(out, page.order_quad(BASE), atol=1e-6)

    def test_ema_reduces_jitter(self):
        pt = page.PageTracker(diff_threshold=0.02)
        rng = np.random.default_rng(7)
        raw, stab = [], []
        for _ in range(200):
            q = noisy_quad(rng, 25.0)
            raw.append(q)
            stab.append(pt._stabilize_quad(q, SHAPE).copy())
        raw = np.stack(raw)
        stab = np.stack(stab)
        # 逐帧位移的标准差表征抖动；EMA 应显著降低
        raw_jit = np.linalg.norm(np.diff(raw, axis=0), axis=2).std()
        stab_jit = np.linalg.norm(np.diff(stab, axis=0), axis=2).std()
        self.assertLess(stab_jit, raw_jit * 0.6)
        # 稳定值仍贴着真书（不会漂走）
        self.assertLess(np.abs(stab.mean(axis=0) - BASE).max(), 40.0)

    def test_gross_outlier_holds(self):
        pt = page.PageTracker(diff_threshold=0.02)
        pt._stabilize_quad(BASE, SHAPE)          # 播种
        spike = BASE.copy()
        spike[1] += [250.0, -180.0]              # 单角大幅误检
        out = pt._stabilize_quad(spike, SHAPE)
        np.testing.assert_allclose(out, page.order_quad(BASE), atol=1e-6)

    def test_sustained_move_reacquires(self):
        pt = page.PageTracker(diff_threshold=0.02)
        pt._stabilize_quad(BASE, SHAPE)
        moved = BASE + np.array([200.0, 120.0])  # 书真被挪动
        out = None
        for _ in range(C.QUAD_STAB_REACQUIRE):
            out = pt._stabilize_quad(moved, SHAPE)
        np.testing.assert_allclose(out, page.order_quad(moved), atol=1e-6)

    def test_alpha_one_bypasses(self):
        pt = page.PageTracker(diff_threshold=0.02)
        rng = np.random.default_rng(3)
        with mock.patch.object(C, "QUAD_STAB_ALPHA", 1.0):
            for _ in range(20):
                q = noisy_quad(rng, 30.0)
                out = pt._stabilize_quad(q, SHAPE)
                np.testing.assert_allclose(out, page.order_quad(q), atol=1e-6)

    def test_alpha_zero_clamped_not_frozen(self):
        pt = page.PageTracker(diff_threshold=0.02)
        pt._stabilize_quad(BASE, SHAPE)          # 播种
        moved = BASE + np.array([60.0, 40.0])    # 阈内小移动，走 EMA 分支
        with mock.patch.object(C, "QUAD_STAB_ALPHA", 0.0):
            out = pt._stabilize_quad(moved, SHAPE)
        # α=0 被夹到 0.05：仍向新位置靠拢，而不是永久冻结在播种值
        self.assertGreater(np.linalg.norm(out - page.order_quad(BASE)), 1.0)

    def test_outlier_disabled_tracks(self):
        pt = page.PageTracker(diff_threshold=0.02)
        pt._stabilize_quad(BASE, SHAPE)
        moved = BASE + np.array([150.0, 90.0])
        with mock.patch.object(C, "QUAD_STAB_OUTLIER_PX", 0.0):
            out = pt._stabilize_quad(moved, SHAPE)
        # 关闭离群保持后，单帧即向新位置 EMA 靠拢（不再原样保持）
        self.assertGreater(np.linalg.norm(out - page.order_quad(BASE)), 10.0)


class TestStabilizeWiring(unittest.TestCase):
    def test_obs_quad_stable_across_frames(self):
        pt = page.PageTracker(diff_threshold=0.02)
        quads = []
        for i in range(12):
            obs = pt.update(make_frame(), now=i * 0.04)
            self.assertTrue(obs.found)
            quads.append(np.asarray(obs.quad, dtype=np.float64))
        q = np.stack(quads)
        # 合成书静止，稳定后逐帧四角几乎不动
        self.assertLess(np.linalg.norm(np.diff(q, axis=0), axis=2).max(), 3.0)

    def test_book_lost_clears_stabilizer(self):
        pt = page.PageTracker(diff_threshold=0.02)
        self.assertTrue(pt.update(make_frame(), now=0.0).found)
        self.assertIsNotNone(pt._stable_quad)
        blank = np.full((1080, 1920, 3), 90, np.uint8)
        self.assertFalse(pt.update(blank, now=0.60).found)  # 超 T_QUAD_HOLD
        self.assertIsNone(pt._stable_quad)
        self.assertEqual(pt._quad_outlier_run, 0)


if __name__ == "__main__":
    unittest.main()