"""书页检测 / 矫正 / 翻页 / 遮挡（合成图，无需相机）。"""
import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from app import config as C
from app import page


def make_frame(page_dark: bool = False) -> np.ndarray:
    """1920×1080 灰桌面上放一本 42×30 cm 的白书。"""
    frame = np.full((1080, 1920, 3), 90, np.uint8)
    w = int(C.BOOK_W * C.CAM_PX_PER_M)
    h = int(C.BOOK_H * C.CAM_PX_PER_M)
    x0 = (1920 - w) // 2
    y0 = (1080 - h) // 2
    cv2.rectangle(frame, (x0, y0), (x0 + w, y0 + h), (245, 245, 245), -1)
    if page_dark:
        # 书页中间画一大块深色插图，外圈仍保留白边，模拟翻到另一页
        cv2.rectangle(frame, (x0 + int(w * 0.15), y0 + int(h * 0.15)),
                      (x0 + int(w * 0.85), y0 + int(h * 0.85)), (35, 35, 35), -1)
    else:
        # 白纸本身没有高频信息，会被 BLUR_LAPVAR_MIN 判成模糊帧；
        # 真实书页有字/图，这里补几行“文字”让合成图更接近实拍。
        for i in range(6):
            y = y0 + int(h * (0.18 + i * 0.11))
            cv2.line(frame, (x0 + int(w * 0.1), y),
                     (x0 + int(w * (0.4 + 0.08 * i)), y), (30, 30, 30), 5)
    return frame


def make_illustrated_frame() -> np.ndarray:
    """满版出血的深色插画书，压在灰垫板上，没有白边。

    对着 P0-1：纸面灰度（≈62）比垫板（88）还暗，亮度掩膜认不出来。
    """
    frame = np.full((1080, 1920, 3), 60, np.uint8)
    pw, ph = int(C.CARD_W * C.CAM_PX_PER_M), int(C.CARD_H * C.CAM_PX_PER_M)
    px0, py0 = (1920 - pw) // 2, (1080 - ph) // 2
    cv2.rectangle(frame, (px0, py0), (px0 + pw, py0 + ph), (88, 88, 88), -1)

    w = int(C.BOOK_W * C.CAM_PX_PER_M)
    h = int(C.BOOK_H * C.CAM_PX_PER_M)
    x0 = (1920 - w) // 2
    y0 = (1080 - h) // 2
    cv2.rectangle(frame, (x0, y0), (x0 + w, y0 + h), (20, 40, 120), -1)
    # 插画里一大块暖色，会整个落进肤色 HSV 区间
    cv2.rectangle(frame, (x0 + 60, y0 + 120), (x0 + w - 60, y0 + h - 120),
                  (40, 90, 210), -1)
    # 加一点内部细节，避免整页纯色被当成"模糊"
    for i in range(8):
        y = y0 + int(h * (0.1 + i * 0.1))
        cv2.line(frame, (x0 + 80, y), (x0 + w - 80, y), (10, 20, 70), 6)
    return frame


class TestDetect(unittest.TestCase):
    def test_find_book(self):
        obs_quad = page._largest_book_contour(cv2.cvtColor(make_frame(), cv2.COLOR_BGR2GRAY))
        self.assertIsNotNone(obs_quad)
        self.assertEqual(obs_quad.shape, (4, 2))
        area = page.quad_area(obs_quad) / (C.CAM_PX_PER_M ** 2)
        self.assertGreater(area, C.BOOK_MIN_AREA_M2)
        self.assertAlmostEqual(area, C.BOOK_W * C.BOOK_H, delta=0.01)

    def test_find_full_bleed_illustration(self):
        """满版深色插画：亮度掩膜认不出整本书，必须靠梯度掩膜接手（P0-1）。

        面积门槛下调后，亮度掩膜可能框到书面内部的亮色插画（比整书小），
        但 _largest_book_contour 跨掩膜取最大者，仍须返回整本书。
        """
        gray = cv2.cvtColor(make_illustrated_frame(), cv2.COLOR_BGR2GRAY)
        bright = page._best_quad(page._mask_bright(gray), gray.shape)
        if bright is not None:
            self.assertLess(page.quad_area(bright) / (C.CAM_PX_PER_M ** 2),
                            C.BOOK_W * C.BOOK_H * 0.9,
                            "亮度掩膜不该独自框出整本深色书")
        quad = page._largest_book_contour(gray)
        self.assertIsNotNone(quad)
        area = page.quad_area(quad) / (C.CAM_PX_PER_M ** 2)
        self.assertAlmostEqual(area, C.BOOK_W * C.BOOK_H, delta=0.02)

    def test_panel_is_not_the_book(self):
        """灰垫板 0.60×0.3375 比书大 1.6 倍，不能被选成书。"""
        gray = cv2.cvtColor(make_illustrated_frame(), cv2.COLOR_BGR2GRAY)
        quad = page._largest_book_contour(gray)
        area = page.quad_area(quad) / (C.CAM_PX_PER_M ** 2)
        self.assertLess(area, C.BOOK_MAX_AREA_M2)

    def test_empty_table(self):
        frame = np.full((1080, 1920, 3), 90, np.uint8)
        self.assertIsNone(page._largest_book_contour(
            cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))

    def test_quad_hold_bridges_single_miss(self):
        """单帧漏检时沿用上一帧四角，超时后判书不见了。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        self.assertTrue(tracker.update(make_frame(), now=0.0).found)
        blank = np.full((1080, 1920, 3), 60, np.uint8)
        self.assertTrue(tracker.update(blank, now=0.10).found)
        self.assertTrue(tracker.update(blank, now=0.29).found)
        self.assertFalse(tracker.update(blank, now=0.60).found)

    def test_tracker_found_and_warp(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        obs = tracker.update(make_frame(), now=0.0)
        self.assertTrue(obs.found)
        self.assertIsNotNone(obs.quad)
        self.assertEqual(obs.warped.shape[:2], (C.BOOK_PX_H, C.BOOK_PX_W))
        self.assertGreater(obs.area_m2, 0.10)
        self.assertIsNone(obs.page_changed)  # 第一帧只建立基准


class TestSmallBookGate(unittest.TestCase):
    """用户授权下调面积门槛以识别小一点的书。

    实测桌上一本摊开的计算机书仅 ≈0.085 m²（约 980×690 px），旧 80% 门槛
    （0.1008 m²）会漏检 -> found↔gone 抖动。新默认 50%（0.063 m²）放行它，
    同时 BOOK_MAX_AREA_M2 与宽高比双闸仍挡住垫板/微小物体。
    """

    def _small_book_frame(self, w_px: int = 980, h_px: int = 690,
                          panel: bool = False) -> np.ndarray:
        """灰桌面上放一本指定像素尺寸的白书（带几行字，避免被判模糊）。"""
        frame = np.full((1080, 1920, 3), 60 if panel else 90, np.uint8)
        if panel:
            cv2.rectangle(frame, (260, 140), (1660, 940), (88, 88, 88), -1)
        x0 = (1920 - w_px) // 2
        y0 = (1080 - h_px) // 2
        cv2.rectangle(frame, (x0, y0), (x0 + w_px, y0 + h_px), (245, 245, 245), -1)
        for i in range(6):
            y = y0 + int(h_px * (0.18 + i * 0.11))
            cv2.line(frame, (x0 + int(w_px * 0.1), y),
                     (x0 + int(w_px * (0.4 + 0.08 * i)), y), (30, 30, 30), 5)
        return frame

    def test_small_book_detected_under_new_default(self):
        gray = cv2.cvtColor(self._small_book_frame(), cv2.COLOR_BGR2GRAY)
        quad = page._largest_book_contour(gray)
        self.assertIsNotNone(quad, "≈0.085 m² 的小书必须被检出（用户授权下调门槛）")
        area = page.quad_area(quad) / (C.CAM_PX_PER_M ** 2)
        self.assertGreater(area, C.BOOK_MIN_AREA_M2)
        self.assertLess(area, C.BOOK_MAX_AREA_M2)

    def test_tracked_book_is_not_replaced_by_gray_panel(self):
        """投影让灰布边缘更显眼时，仍选贴合上一帧的书，而非更大的灰布。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        first = tracker.update(self._small_book_frame(), now=0.0)
        book_area = first.area_m2
        panel_frame = self._small_book_frame(panel=True)
        gray = cv2.cvtColor(panel_frame, cv2.COLOR_BGR2GRAY)
        raw = page._largest_book_contour(gray)
        self.assertAlmostEqual(page.quad_area(raw) / (C.CAM_PX_PER_M ** 2),
                               book_area, delta=0.005,
                               msg="冷启动也不能把已知灰垫板选成书")
        for i in range(1, 25):
            obs = tracker.update(panel_frame, now=i * 0.05)
            self.assertAlmostEqual(obs.area_m2, book_area, delta=0.005)
            self.assertFalse(obs.page_changed)

    def test_gray_panel_alone_is_not_a_book(self):
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        cv2.rectangle(frame, (260, 140), (1660, 940), (88, 88, 88), -1)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.assertIsNone(page._largest_book_contour(gray))

    def test_small_book_failed_old_gate(self):
        """对照：旧 80% 门槛会漏检这本小书，证明这次下调是必要的。"""
        gray = cv2.cvtColor(self._small_book_frame(), cv2.COLOR_BGR2GRAY)
        old = C.BOOK_MIN_AREA_M2
        C.BOOK_MIN_AREA_M2 = C.BOOK_W * C.BOOK_H * 0.8
        try:
            self.assertIsNone(page._largest_book_contour(gray))
        finally:
            C.BOOK_MIN_AREA_M2 = old

    def test_tiny_object_still_rejected(self):
        """远小于书的物体（≈0.016 m²）仍不该被当成书。"""
        gray = cv2.cvtColor(self._small_book_frame(w_px=420, h_px=300),
                            cv2.COLOR_BGR2GRAY)
        self.assertIsNone(page._largest_book_contour(gray))

    def test_default_matches_real_book_ab_threshold(self):
        self.assertAlmostEqual(C.BOOK_MIN_AREA_M2, 0.055, places=6)

    def test_blank_warp_is_not_page_content(self):
        blank = np.full((600, 840, 3), 180, np.uint8)
        self.assertFalse(page.has_page_content(blank))
        cv2.rectangle(blank, (100, 100), (700, 480), (20, 20, 20), 12)
        cv2.line(blank, (120, 200), (680, 360), (240, 240, 240), 10)
        self.assertTrue(page.has_page_content(blank))

    def test_mat_with_long_seam_is_not_page_content(self):
        """灰垫的一条长拼缝能把整幅 std/edge 骗过旧门槛，页心口径必须拒绝。

        现场实测 page_1794809006437.jpg：std 32.7 / edge 0.0027（旧门槛 0.002
        照单全收），页心 edge 只有 0.0021；真实书页页心 edge≈0.041。
        """
        mat = np.full((600, 840, 3), 110, np.uint8)
        cv2.rectangle(mat, (0, 0), (110, 600), (172, 172, 172), -1)   # 左侧亮垫边
        cv2.rectangle(mat, (0, 500), (840, 600), (168, 168, 168), -1)  # 底部亮垫边
        self.assertFalse(page.has_page_content(mat))

    def test_page_text_in_center_still_passes(self):
        """页心真有文字/插画时必须通过，不能为了挡垫子把书也挡掉。"""
        page_img = np.full((600, 840, 3), 190, np.uint8)
        for i in range(6):
            y = 120 + i * 60
            cv2.line(page_img, (120, y), (700, y + 20), (40, 40, 40), 6)
        self.assertTrue(page.has_page_content(page_img))

    def test_projection_canvas_without_book_is_not_a_book(self):
        """无书时投影的 42×30 页画布不能被当成书（现场自激环的根）。

        垫子上没有书，投影仪仍把页框角标和底部提示投在垫子上；旧口径只看
        整幅 edge，角标+提示就能过 0.002，于是"书找到了→档案就绪→书放好啦
        →想去想象"无限循环。页心口径没有内容，必须拒绝。
        """
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        bw = int(C.BOOK_W * C.CAM_PX_PER_M)
        bh = int(C.BOOK_H * C.CAM_PX_PER_M)
        bx, by = (1920 - bw) // 2, (1080 - bh) // 2
        cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), (132, 132, 132), -1)
        seg = 46
        for cx, cy, dx, dy in ((bx, by, 1, 1), (bx + bw, by, -1, 1),
                               (bx, by + bh, 1, -1), (bx + bw, by + bh, -1, -1)):
            cv2.line(frame, (cx, cy), (cx + dx * seg, cy), (210, 210, 210), 5)
            cv2.line(frame, (cx, cy), (cx, cy + dy * seg), (210, 210, 210), 5)
        cv2.putText(frame, "READY", (bx + 180, by + bh - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.4, (220, 220, 220), 3)
        tracker = page.PageTracker(diff_threshold=0.02)
        obs = tracker.update(frame, now=0.0, hand_present=False)
        self.assertFalse(obs.found)

    def test_env_override_honored(self):
        """真机可用 POINTATLAS_BOOK_MIN_AREA_M2 继续微调，无需改代码。"""
        try:
            with mock.patch.dict(os.environ,
                                 {"POINTATLAS_BOOK_MIN_AREA_M2": "0.09"}):
                importlib.reload(C)
                self.assertAlmostEqual(C.BOOK_MIN_AREA_M2, 0.09, places=6)
        finally:
            importlib.reload(C)   # env 已还原 -> 回到默认，避免污染其它用例


class TestOcclusion(unittest.TestCase):
    """P0-2：暖色插画不能被当成手，手伸进来必须被认出来。"""

    def test_warm_illustration_is_not_occlusion(self):
        frame = make_illustrated_frame()
        quad = page._largest_book_contour(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        # 前提：这块暖色确实会落进肤色区间（旧口径 3% 一定误判）
        self.assertGreater(page.skin_ratio(frame), 0.03)
        self.assertLess(page.occlusion_ratio(frame, quad), C.OCCLUSION_OUTSIDE_RATIO)

    def test_hand_reaching_into_page_is_occlusion(self):
        frame = make_illustrated_frame()
        quad = page._largest_book_contour(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        h, w = frame.shape[:2]
        cv2.ellipse(frame, (w // 2, h - 110), (200, 130), 0, 0, 360, (150, 180, 220), -1)
        self.assertGreater(page.occlusion_ratio(frame, quad), C.OCCLUSION_OUTSIDE_RATIO)

    def test_tracker_flags_occlusion_only_without_book_change(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        self.assertFalse(tracker.update(make_illustrated_frame(), now=0.0).occluded)

    def test_hand_at_book_edge_keeps_quad(self):
        """手贴到书边：判遮挡，且四角不被手撑大。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        for i in range(3):
            tracker.update(make_illustrated_frame(), now=i * 0.033)
        frame = make_illustrated_frame()
        h, w = frame.shape[:2]
        cv2.ellipse(frame, (w // 2, h - 110), (200, 130), 0, 0, 360, (150, 180, 220), -1)
        obs = tracker.update(frame, now=0.12)
        self.assertTrue(obs.occluded)
        self.assertTrue(obs.found)
        self.assertGreater(obs.area_m2, C.BOOK_MIN_AREA_M2)
        self.assertLess(obs.area_m2, C.BOOK_MAX_AREA_M2)

    def test_sustained_hand_keeps_book_when_contours_disappear(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        first = tracker.update(make_frame(), now=0.0)
        hand_frame = make_frame()
        cv2.ellipse(hand_frame, (960, 540), (200, 130),
                    0, 0, 360, (150, 180, 220), -1)
        with mock.patch.object(page, "_largest_book_contour", return_value=None):
            for i in range(1, 21):
                obs = tracker.update(hand_frame, now=i * 0.2)
                self.assertTrue(obs.found)
                self.assertTrue(obs.occluded)
                np.testing.assert_array_equal(obs.quad, first.quad)
            self.assertTrue(tracker.update(make_frame(), now=4.2).found)
            self.assertFalse(tracker.update(make_frame(), now=4.7).found)


class TestPageChange(unittest.TestCase):
    def test_projection_change_is_absorbed(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        tracker.absorb(now=0.1)
        for t in (0.1, 0.3, 0.46, 0.8):
            obs = tracker.update(make_frame(page_dark=True), now=t)
            self.assertFalse(obs.page_changed)
        self.assertLess(obs.page_diff, 0.02)

    def test_real_page_turn_after_absorb_still_detected(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        tracker.absorb(now=0.0, duration=0.1)
        tracker.update(make_frame(), now=0.05)
        obs = tracker.update(make_frame(page_dark=True), now=0.2)
        self.assertFalse(obs.page_changed)
        obs = tracker.update(make_frame(page_dark=True), now=0.8)
        self.assertTrue(obs.page_changed)

    def test_change_stable_500ms(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        obs = tracker.update(make_frame(page_dark=True), now=0.1)
        self.assertGreater(obs.page_diff, 0.02)
        self.assertFalse(obs.page_changed)
        obs = tracker.update(make_frame(page_dark=True), now=0.7)
        self.assertTrue(obs.page_changed)

    def test_explicit_off_disables_change(self):
        """显式关掉自适应 = 只输出观测值，不判翻页（L0 对照用）。"""
        tracker = page.PageTracker(diff_threshold=None, adaptive=False)
        self.assertFalse(tracker.enabled)
        tracker.update(make_frame(), now=0.0)
        obs = tracker.update(make_frame(page_dark=True), now=1.0)
        self.assertIsNone(obs.page_changed)
        self.assertIsNotNone(obs.page_diff)

    def test_adaptive_detects_page_turn(self):
        """自适应阈值：一直同页 → 翻页后 0.5 s 内必须判出来。"""
        tracker = page.PageTracker(diff_threshold=None)
        self.assertTrue(tracker.enabled)
        for _ in range(150):          # 预热成"一直同页"的窄分布
            tracker.gate.push(0.004)
        tracker.update(make_frame(), now=0.0)
        changed = False
        for i in range(1, 12):
            obs = tracker.update(make_frame(page_dark=True), now=i * 0.1)
            changed = changed or obs.page_changed is True
        self.assertTrue(changed)

    def test_adaptive_ignores_gradual_lighting(self):
        """整页缓慢变亮（夕照/自动曝光）：单峰漂移不该判翻页。"""
        tracker = page.PageTracker(diff_threshold=None)
        base = make_frame()
        changed = False
        for i in range(45):
            frame = np.clip(base.astype(np.int16) + i, 0, 255).astype(np.uint8)
            obs = tracker.update(frame, now=i * 0.033)
            changed = changed or obs.page_changed is True
        self.assertFalse(changed)

    def test_adaptive_ignores_sweeping_shadow(self):
        """阴影扫过书页：持续 0.4 s 的局部变暗，靠连续帧确认压住。"""
        tracker = page.PageTracker(diff_threshold=None)
        base = make_frame()
        h, w = base.shape[:2]
        tracker.update(base, now=0.0)
        changed = False
        for i in range(12):
            band = base.copy()
            x = int(w * (0.15 + 0.055 * i))
            cv2.rectangle(band, (x, int(h * 0.1)), (x + 260, int(h * 0.9)),
                          (0, 0, 0), -1)
            frame = cv2.addWeighted(band, 0.45, base, 0.55, 0)
            obs = tracker.update(frame, now=i * 0.033)
            changed = changed or obs.page_changed is True
        self.assertFalse(changed)

    def test_adaptive_ignores_hand_at_book_edge(self):
        """手伸进光路（手背压住书边）：判遮挡，签名不刷新，不算翻页。"""
        tracker = page.PageTracker(diff_threshold=None)
        tracker.update(make_illustrated_frame(), now=0.0)
        frame = make_illustrated_frame()
        h, w = frame.shape[:2]
        cv2.ellipse(frame, (w // 2, h - 110), (200, 130), 0, 0, 360,
                    (150, 180, 220), -1)
        obs = tracker.update(frame, now=0.1)
        self.assertTrue(obs.occluded)
        self.assertFalse(bool(obs.page_changed))


class TestInvalidFrameTiming(unittest.TestCase):
    """遮挡/模糊帧不能参与"连续 T_PAGE_STABLE"计时。

    回归 P0 假翻页：旧代码在遮挡/模糊分支直接 return，_change_since 会跨
    遮挡保留；手一离开，恢复的第一张有效帧就凑满 500 ms 立即误报。真机
    trace 58738.752→58741.658 有 35 帧遮挡，恢复首帧即 changed=true。
    """

    @staticmethod
    def _occluded_update(tracker, frame, now, bbox=None):
        """强制一帧判遮挡：只测计时逻辑，不重复测肤色分割的阈值。"""
        mask = np.full(frame.shape[:2], 255, np.uint8)
        h, w = frame.shape[:2]
        hand = bbox if bbox is not None else (w // 2 - 60, h // 2 - 60, 120, 120)
        with mock.patch.object(page, "skin_mask", return_value=mask):
            return tracker.update(frame, now, hand_bbox=hand,
                                  hand_present=True)

    def test_occlusion_resets_change_timer(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)                 # 建立基准
        flip = make_frame(page_dark=True)
        first = tracker.update(flip, now=0.1)                 # 开始计时
        self.assertGreater(first.page_diff, 0.02)
        self.assertFalse(first.page_changed)
        occ = self._occluded_update(tracker, flip, now=0.2)
        self.assertTrue(occ.occluded)
        self.assertFalse(occ.page_changed)
        self.assertIsNone(tracker._change_since)
        # 遮挡持续超过 500 ms 判定期，计时也不能被"补满"
        for t in (0.3, 0.5, 0.7):
            mid = self._occluded_update(tracker, flip, now=t)
            self.assertTrue(mid.occluded)
            self.assertFalse(mid.page_changed)
        resumed = tracker.update(flip, now=0.8)
        self.assertFalse(resumed.page_changed, "恢复首帧不能立即判翻页")
        self.assertAlmostEqual(tracker._change_since, 0.8, places=6)
        self.assertFalse(tracker.update(flip, now=1.2).page_changed)
        self.assertTrue(tracker.update(flip, now=1.31).page_changed)

    def test_edge_hand_allows_page_change(self):
        """手扶在书边时仍要能判翻页：这是实机手扶书阅读的核心回归。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        flip = make_frame(page_dark=True)
        tracker.update(flip, now=0.1)
        first = self._occluded_update(tracker, flip, now=0.2,
                                      bbox=(0, 0, 40, 40))
        self.assertTrue(first.occluded)
        self.assertFalse(first.page_changed)
        last = first
        changed = bool(first.page_changed)
        for t in (0.4, 0.6, 0.75):
            last = self._occluded_update(tracker, flip, now=t,
                                         bbox=(0, 0, 40, 40))
            changed = changed or bool(last.page_changed)
        self.assertTrue(changed)

    def test_blurry_frame_resets_change_timer(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        flip = make_frame(page_dark=True)
        tracker.update(flip, now=0.1)
        with mock.patch.object(page, "blur_score", return_value=0.0):
            soft = tracker.update(flip, now=0.2)
        self.assertTrue(soft.blurry)
        self.assertFalse(soft.page_changed)
        self.assertIsNone(tracker._change_since)
        self.assertFalse(tracker.update(flip, now=0.8).page_changed)
        self.assertTrue(tracker.update(flip, now=1.31).page_changed)

    def test_real_page_turn_after_occlusion_still_detected(self):
        """清计时不等于关闭翻页：遮挡恢复后的真实翻页仍必须能判出来。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        self._occluded_update(tracker, make_frame(), now=0.1)
        self.assertFalse(tracker.update(make_frame(page_dark=True),
                                        now=0.2).page_changed)
        self.assertTrue(tracker.update(make_frame(page_dark=True),
                                       now=0.71).page_changed)

    def test_known_tradeoff_page_turn_inside_absorb_is_swallowed(self):
        """已知限制（不是期望行为）：吸收窗内的真实翻页会被逐帧 _remember 吞掉。

        2.0 s 默认值让这个窗口翻倍，真人复测必须专门验证"窗口内主动翻页"。
        这是 characterization test：若将来实现投影感知/区域掩膜修好这一点，
        本用例应同步改为断言"翻页仍可检出"，而不是删掉。
        """
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        tracker.absorb(now=0.0, duration=2.0)
        flip = make_frame(page_dark=True)
        for t in (0.2, 0.6, 1.0, 1.4, 1.8):
            tracker.update(flip, now=t)
        obs = tracker.update(flip, now=3.0)
        self.assertFalse(obs.page_changed,
                         "窗口结束后基准已是新页，翻页信号确实会丢失")

    def test_absorb_records_diagnostic_state(self):
        """吸收窗口的诊断字段可被逐帧 trace 读取，用于对齐投影变化与帧差。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.absorb(now=5.0, duration=0.4)
        self.assertEqual(tracker.absorb_rev, 1)
        self.assertAlmostEqual(tracker.absorb_last_t, 5.0)
        self.assertAlmostEqual(tracker.absorb_last_dur, 0.4)
        self.assertFalse(tracker.update(make_frame(), now=5.1).page_changed)
        tracker.absorb(now=5.2)
        self.assertEqual(tracker.absorb_rev, 2)
        self.assertAlmostEqual(tracker.absorb_last_dur, C.PAGE_ABSORB_S)


class TestOccludedAbsorbGuard(unittest.TestCase):
    """HW-01 R2 回归（2026-11-15 真机 trace：18 次泄漏）。

    历史缺陷：手贴书边走中央签名路径时，吸收窗内的帧不清 _change_since，
    计时跨窗累积满 500 ms 后在 in_absorb=True（absorb_left 最高 2.85 s）下
    changed=True，投影光效直接打断讲述。2026-11-15 17:15 的修复在遮挡分支
    入口统一吸收（page.update() 遮挡分支首个 now < _absorb_until 检查）。
    本用例锁定该行为；若删除入口检查，第一条会在窗内 accumulated 计时上
    失败。
    """

    @staticmethod
    def _edge_hand_update(tracker, frame, now):
        """手贴书边帧：遮挡为真 + 手在画面 + bbox 中心在书页外。

        书页四边形居中（约 x 557-1363 / y 252-828），bbox 中心 (160, 1025)
        在书页之外：不走"手掌盖住内容"早退，进入中央签名路径。
        """
        mask = np.full(frame.shape[:2], 255, np.uint8)
        hand = (100, 980, 120, 90)
        with mock.patch.object(page, "skin_mask", return_value=mask):
            return tracker.update(frame, now, hand_bbox=hand, hand_present=True)

    def test_center_path_change_timer_reset_inside_absorb(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)                  # 整页基准
        obs = self._edge_hand_update(tracker, make_frame(), now=0.1)
        self.assertTrue(obs.occluded)
        self.assertEqual(tracker.last_center_occlusion, 0.0)   # 确认走了中央路径
        dark = make_frame(page_dark=True)
        tracker.absorb(now=0.2, duration=2.0)
        for t in (0.3, 0.6, 0.9, 1.2, 1.5, 1.8, 2.1):
            obs = self._edge_hand_update(tracker, dark, now=t)
            self.assertTrue(obs.occluded)
            self.assertFalse(bool(obs.page_changed),
                             f"吸收窗内（t={t}）不得判翻页")
            self.assertIsNone(tracker._change_since,
                              f"窗内帧必须清 _change_since（t={t}）")
        # 窗口结束：基准已被逐帧刷成 dark，同帧不再判翻页（与主路径一致
        # 的已知取舍，见 test_known_tradeoff_page_turn_inside_absorb_is_swallowed）
        obs = self._edge_hand_update(tracker, dark, now=2.5)
        self.assertFalse(bool(obs.page_changed))

    def test_center_path_real_turn_after_window(self):
        """门控只挡投影变化，不挡真实翻页：窗口过期后仍须能判出。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)
        self._edge_hand_update(tracker, make_frame(), now=0.1)  # 中央基准
        tracker.absorb(now=0.15, duration=0.2)
        self._edge_hand_update(tracker, make_frame(), now=0.2)  # 窗内同内容帧
        dark = make_frame(page_dark=True)
        obs = self._edge_hand_update(tracker, dark, now=0.5)    # 窗外：开始计时
        self.assertFalse(bool(obs.page_changed))
        obs = self._edge_hand_update(tracker, dark, now=1.2)    # 稳定 500 ms
        self.assertTrue(bool(obs.page_changed))


class TestQuadFreshness(unittest.TestCase):
    """书推走后，手落在旧书区域不能把 found 冻回 True。"""

    def test_hand_does_not_revive_long_gone_book(self):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.update(make_frame(), now=0.0)      # 建立 last_quad / last_quad_t
        blank = np.full((1080, 1920, 3), 60, np.uint8)
        for t in (0.1, 0.4, 0.8):
            obs = tracker.update(blank, now=t)
        self.assertFalse(obs.found, "书已消失超过 T_QUAD_HOLD")
        hand = blank.copy()
        cv2.ellipse(hand, (960, 540), (200, 130), 0, 0, 360,
                    (150, 180, 220), -1)
        with mock.patch.object(page, "_largest_book_contour", return_value=None):
            obs = tracker.update(hand, now=1.0)
        self.assertFalse(obs.found,
                         "旧实现会因 hand_on_last 自续期把探索态误判为书回来了")

    def test_fresh_hand_still_freezes_book(self):
        """护栏不能反向破坏原意：刚丢一帧且手压在书上时仍按遮挡冻结。"""
        tracker = page.PageTracker(diff_threshold=0.02)
        first = tracker.update(make_frame(), now=0.0)
        hand = make_frame()
        cv2.ellipse(hand, (960, 540), (200, 130), 0, 0, 360,
                    (150, 180, 220), -1)
        with mock.patch.object(page, "_largest_book_contour", return_value=None):
            obs = tracker.update(hand, now=0.1)
        self.assertTrue(obs.found)
        self.assertTrue(obs.occluded)
        np.testing.assert_array_equal(obs.quad, first.quad)


class TestThresholdEnv(unittest.TestCase):
    """POINTATLAS_PAGE_DIFF_THRESHOLD 只能由 config 解析一次。"""

    def test_invalid_value_is_ignored_not_fatal(self):
        with mock.patch.dict(os.environ, {"POINTATLAS_PAGE_DIFF_THRESHOLD": "abc"}):
            importlib.reload(C)
            try:
                tracker = page.PageTracker()
                self.assertIsNone(tracker.diff_threshold)
                self.assertIsNotNone(tracker.gate)
            finally:
                importlib.reload(C)

    def test_zero_does_not_turn_every_frame_into_a_page_turn(self):
        with mock.patch.dict(os.environ, {"POINTATLAS_PAGE_DIFF_THRESHOLD": "0"}):
            importlib.reload(C)
            try:
                tracker = page.PageTracker()
                self.assertIsNone(tracker.diff_threshold)
                tracker.update(make_frame(), now=0.0)
                self.assertFalse(
                    bool(tracker.update(make_frame(), now=0.6).page_changed))
            finally:
                importlib.reload(C)


class TestAdaptiveGate(unittest.TestCase):
    def test_unimodal_noise_has_no_threshold(self):
        """一直同页：Otsu 虽然能切一刀，但不满足双峰条件 → 不给阈值。"""
        rng = np.random.default_rng(0)
        gate = page.AdaptivePageGate()
        for v in rng.uniform(0.0, 0.02, 300):
            gate.push(float(v))
        self.assertIsNone(gate.threshold())
        self.assertLess(gate.provisional(), 0.1)

    def test_provisional_not_inflated_by_sustained_flip(self):
        """连续翻页帧不能把临时阈值顶到跳变之上（p90 → p75 回归）。

        旧实现 hi = p90, 返回 max(floor, hi*2, ...)：翻页帧占窗口 12.5%
        时 p90 就是跳变值，阈值变成 2×跳变，diff < thr 会刷新基准，
        真实翻页被永久吞掉（sim_camera full 的"翻页→S2"确定性复现）。
        """
        gate = page.AdaptivePageGate()
        for _ in range(40):
            gate.push(0.003)
        self.assertLess(gate.provisional(), 0.05)
        for _ in range(12):
            gate.push(0.18)
        self.assertLess(gate.provisional(), 0.18,
                        "临时阈值必须仍低于翻页跳变")

    def test_sustained_flip_detected_without_warmup(self):
        """端到端：没有长噪声预热时，持续高帧差也必须判出翻页。"""
        tracker = page.PageTracker(diff_threshold=None)
        tracker.update(make_frame(), now=0.0)
        changed = False
        for i in range(1, 45):
            obs = tracker.update(make_frame(page_dark=True), now=i * 0.02)
            changed = changed or bool(obs.page_changed)
        self.assertTrue(changed, "自适应阈值不能吞掉真实翻页")

    def test_bimodal_splits_noise_and_flip(self):
        rng = np.random.default_rng(1)
        gate = page.AdaptivePageGate()
        for v in rng.uniform(0.0, 0.01, 200):
            gate.push(float(v))
        for v in rng.uniform(0.35, 0.5, 12):
            gate.push(float(v))
        thr = gate.threshold()
        self.assertIsNotNone(thr)
        self.assertGreater(thr, 0.01)
        self.assertLess(thr, 0.35)


class TestGeometry(unittest.TestCase):
    def test_roundtrip(self):
        quad = np.array([[300, 200], [1500, 220], [1480, 900], [320, 880]], np.float32)
        uv = page.camera_to_page(quad, [[800, 500]])[0]
        back = page.page_to_camera(quad, [uv])[0]
        np.testing.assert_allclose(back, [800, 500], atol=1.5)

    def test_skin_and_blur(self):
        skin = np.full((200, 200, 3), (80, 120, 200), np.uint8)
        self.assertGreater(page.skin_ratio(skin), 0.5)
        self.assertGreater(page.skin_ratio(np.zeros((200, 200, 3), np.uint8)), -1)
        self.assertLess(page.skin_ratio(np.zeros((200, 200, 3), np.uint8)), 0.01)

        flat = np.zeros((200, 200, 3), np.uint8)
        self.assertTrue(page.is_blurry(flat))
        checker = (np.indices((200, 200)).sum(axis=0) % 2 * 255).astype(np.uint8)
        checker = cv2.cvtColor(checker, cv2.COLOR_GRAY2BGR)
        self.assertFalse(page.is_blurry(checker))


class TestBlurGateRealLowRes(unittest.TestCase):
    """低清相机实测全幅 lapvar 仅 7~46：旧门限 100 会永久判模糊、永不建档。"""

    def _soft_frame(self):
        f = make_frame()
        for k in (3, 5, 9, 15, 21, 31, 45):
            b = cv2.GaussianBlur(f, (k, k), 0)
            if 20 <= page.blur_score(b) < 100:
                return b
        self.skipTest("无法构造 lapvar 落在 [20,100) 的软帧")

    def test_soft_frame_passes_default_but_failed_old(self):
        soft = self._soft_frame()
        self.assertFalse(page.is_blurry(soft))
        self.assertTrue(page.is_blurry(soft, threshold=100))

    def test_blank_still_blurry(self):
        self.assertTrue(page.is_blurry(np.zeros((200, 200, 3), np.uint8)))

    def test_tracker_soft_frame_not_blurry(self):
        obs = page.PageTracker().update(self._soft_frame(), 0.0)
        self.assertFalse(obs.blurry)
        self.assertIsNotNone(obs.signature)

    def test_tracker_respects_runtime_threshold(self):
        soft = self._soft_frame()
        old = C.BLUR_LAPVAR_MIN
        C.BLUR_LAPVAR_MIN = 100.0
        try:
            self.assertTrue(page.PageTracker().update(soft, 0.0).blurry)
        finally:
            C.BLUR_LAPVAR_MIN = old


class TestPageStore(unittest.TestCase):
    def test_lru_eviction(self):
        store = page.PageStore(capacity=2)
        store.put(page.PageProfile("a"))
        store.put(page.PageProfile("b"))
        store.get("a")                       # a 变成最近使用
        store.put(page.PageProfile("c"))     # 挤掉最旧的 b
        self.assertIsNotNone(store.get("a"))
        self.assertIsNone(store.get("b"))
        self.assertIsNotNone(store.get("c"))

    def test_multi_book_pages_coexist(self):
        """容量按"每本书最近页"预留：换书不会把上一本立刻清空。"""
        store = page.PageStore(capacity=C.PAGE_CACHE_N * C.PAGE_CACHE_BOOKS)
        store.put(page.PageProfile("b1p1", book="book1"))
        store.put(page.PageProfile("b1p2", book="book1"))
        store.put(page.PageProfile("b2p1", book="book2"))
        store.put(page.PageProfile("b2p2", book="book2"))
        books = store.books()
        self.assertEqual(sorted(books), ["book1", "book2"])
        self.assertEqual(len(store), 4)

    def test_hash_stable_and_distinct(self):
        a = np.zeros((200, 300, 3), np.uint8)
        b = np.zeros((200, 300, 3), np.uint8)
        cv2.rectangle(a, (10, 10), (120, 120), (255, 255, 255), -1)
        cv2.rectangle(b, (150, 80), (280, 190), (255, 255, 255), -1)
        ha = page.page_hash(a)
        self.assertEqual(ha, page.page_hash(a.copy()))
        self.assertNotEqual(ha, page.page_hash(b))
        self.assertEqual(len(ha), 16)

    def test_hash_matches_backend_page_id(self):
        """投影端本地 dHash 必须和能力层同口径，否则本地缓存永远不命中。"""
        from backend.agents.retrieval import page_id_from_image

        img = make_frame(page_dark=False)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "p.jpg"
            self.assertTrue(cv2.imwrite(str(path), img))
            self.assertEqual(page.hash_image_file(path),
                             page_id_from_image(path))

    def test_corrupt_file_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.jpg"
            path.write_bytes(b"not an image")
            self.assertIsNone(page.hash_image_file(path))


def make_rich_frame(seed: int = 7) -> np.ndarray:
    """带确定性随机纹理的书页：模拟真实绘本的大量 ORB 特征点。"""
    frame = make_frame()
    w = int(C.BOOK_W * C.CAM_PX_PER_M)
    h = int(C.BOOK_H * C.CAM_PX_PER_M)
    x0 = (1920 - w) // 2
    y0 = (1080 - h) // 2
    rng = np.random.default_rng(seed)
    for _ in range(200):
        x = x0 + int(rng.integers(int(w * 0.06), int(w * 0.90)))
        y = y0 + int(rng.integers(int(h * 0.06), int(h * 0.94)))
        ww = int(rng.integers(4, 26))
        hh = int(rng.integers(3, 8))
        cv2.rectangle(frame, (x, y), (x + ww, y + hh), (30, 30, 30), -1)
    return frame


def book_crop(frame: np.ndarray) -> np.ndarray:
    """取出合成书页区域（轴对齐），作为 ORB 输入。"""
    w = int(C.BOOK_W * C.CAM_PX_PER_M)
    h = int(C.BOOK_H * C.CAM_PX_PER_M)
    x0 = (1920 - w) // 2
    y0 = (1080 - h) // 2
    return frame[y0:y0 + h, x0:x0 + w].copy()


class TestFeatureGuard(unittest.TestCase):
    """ORB 内容复核：同一物理页的光影/失焦漂移必须否决翻页。

    2026-11-15 真人闭环 5 次假翻页实证：同页漂移 ORB 内点 286-495，
    不同页 0-14；dHash 完全重叠（同页 5-16 bit vs 异页 10-22 bit）。
    """

    def _darkened(self, img):
        # 模拟影子/曝光压暗：全局 -60 亮度，结构不变
        return cv2.convertScaleAbs(img, alpha=0.9, beta=-40)

    def test_identical_page_high_inliers(self):
        crop = book_crop(make_rich_frame())
        self.assertGreaterEqual(page.page_feature_inliers(crop, crop.copy()), 40)

    def test_darkened_same_page_high_inliers(self):
        crop = book_crop(make_rich_frame())
        self.assertGreaterEqual(
            page.page_feature_inliers(crop, self._darkened(crop)), 40)

    def test_blurred_same_page_high_inliers(self):
        crop = book_crop(make_rich_frame())
        blurred = cv2.GaussianBlur(crop, (7, 7), 0)
        self.assertGreaterEqual(page.page_feature_inliers(crop, blurred), 40)

    def test_different_page_low_inliers(self):
        a = book_crop(make_rich_frame(seed=7))
        b = book_crop(make_rich_frame(seed=99))
        self.assertLess(page.page_feature_inliers(a, b), 40)

    def _drive(self, tracker, frames, start=5.0):
        out = []
        for i, f in enumerate(frames):
            out.append(tracker.update(f, now=start + i * 0.1))
        return out

    def _no_hash_gate(self):
        # 旁路 dHash 预筛，让决策完全落在 ORB 复核上，做干净的 A/B。
        old = C.PAGE_HASH_MIN_DIFF
        C.PAGE_HASH_MIN_DIFF = 0
        self.addCleanup(setattr, C, "PAGE_HASH_MIN_DIFF", old)

    def test_guard_vetoes_illumination_flip(self):
        """持续压暗（哈希旁路后旧判定必翻页）在新复核下不得翻页。"""
        self._no_hash_gate()
        base = make_rich_frame()
        dark = self._darkened(base)
        tracker = page.PageTracker(diff_threshold=0.02)
        events = self._drive(tracker, [base] * 3 + [dark] * 14)
        self.assertFalse(any(bool(o.page_changed) for o in events),
                         "同页压暗不得判翻页（ORB 复核应否决）")

    def test_guard_off_restores_old_behavior(self):
        """POINTATLAS_PAGE_FEATURE_GUARD=0 时回滚：同一场景旧判定照常触发。"""
        self._no_hash_gate()
        base = make_rich_frame()
        dark = self._darkened(base)
        old = C.PAGE_FEATURE_GUARD
        C.PAGE_FEATURE_GUARD = 0
        self.addCleanup(setattr, C, "PAGE_FEATURE_GUARD", old)
        tracker = page.PageTracker(diff_threshold=0.02)
        events = self._drive(tracker, [base] * 3 + [dark] * 14)
        self.assertTrue(any(bool(o.page_changed) for o in events),
                        "回滚后同页压暗应照旧误翻（证明 A/B 对照有效）")

    def test_real_page_change_still_fires(self):
        """真实换页（内容结构不同）必须照常判出，不能被复核吞掉。"""
        self._no_hash_gate()
        base = make_rich_frame(seed=7)
        other = make_rich_frame(seed=99)
        tracker = page.PageTracker(diff_threshold=0.02)
        events = self._drive(tracker, [base] * 3 + [other] * 14)
        self.assertTrue(any(bool(o.page_changed) for o in events),
                        "真实翻页必须仍然触发")


class TestFeatureGuardRealImages(unittest.TestCase):
    """真机夹具：2026-11-15 真人闭环两次假翻页的现场图。

    v2（161480.5，S4）与 v5（161563.0，S3，指物手影）都是用户没翻页的
    误判：旧 dHash 门差 16/12 bit 会放行，ORB 复核内点 443/286 必须否决。
    """

    FIXTURES = Path(__file__).resolve().parent / "fixtures" / "page_guard"
    PAIRS = [("page_161478.3_ok.png", "page_161480.5_chg.png"),
             ("page_161560.9_ok.png", "page_161563.0_chg.png")]

    def _load(self, name):
        img = cv2.imread(str(self.FIXTURES / name))
        self.assertIsNotNone(img, f"夹具缺失：{name}")
        return img

    def _tracker_with_baseline(self, base_img):
        tracker = page.PageTracker(diff_threshold=0.02)
        tracker.last_warped = base_img
        tracker._last_page_hash = page.page_hash(base_img)
        return tracker

    def test_real_flip_hash_passes_but_orb_vetoes(self):
        for base_name, chg_name in self.PAIRS:
            with self.subTest(pair=(base_name, chg_name)):
                base, chg = self._load(base_name), self._load(chg_name)
                tracker = self._tracker_with_baseline(base)
                # 旧第二闸门（dHash≥6）在现场确实放行了这次假翻页
                self.assertTrue(tracker._hash_far_enough(chg),
                                "真机假翻页应当能穿过旧 dHash 闸门（复现旧缺陷）")
                # 新 ORB 复核必须判同一物理页，从而否决
                self.assertTrue(tracker._feature_same_page(chg),
                                "ORB 复核必须否决真机假翻页")

    def test_real_different_pages_orb_fires(self):
        """真实不同页（同一跨页的左半 vs 右半）ORB 内点必须极低。"""
        spread = self._load("page_161478.3_ok.png")
        h, w = spread.shape[:2]
        left, right = spread[:, :w // 2], spread[:, w // 2:]
        self.assertLess(page.page_feature_inliers(left, right), 40)


if __name__ == "__main__":
    unittest.main()
