"""手检测漏帧宽限：验证 _build_signals 在偶发 hand=None 时不清零停留。

生产里手检测只在"书检出 且 ~10Hz"的帧跑；那帧若 hand=None 就 update(None)
清零，攒满的进度永远兑不成触发（门控实测 3 次停住只触发 1 次）。修复后：
宽限内按 peek 推进、不清零，持续漏检才复位。与相机单帧丢帧同一理念。

不构造完整 App（pygame/相机太重），只用桩对象驱动真实的 App._build_signals。
状态取 S1，跳过 S4A/S3/S5 的音频与锚点分支，只测停留信号。
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from app import config as C
from app import hand, state
from app import main as main_mod


def _calib():
    return SimpleNamespace(
        finger_to_mm=lambda pts: [(float(p[0]), float(p[1])) for p in pts])


def _stub():
    return SimpleNamespace(
        _camera_ok=True,
        obs=SimpleNamespace(found=True, area_ratio=0.1, occluded=False,
                            page_changed=False, quad=None),
        _page_ready_once=False, _page_same_once=False,
        machine=SimpleNamespace(state=state.State.S1, paused=False),
        _lesson_on=False, _explore_ready=False,
        calib_drift_mm=0.0, calib=_calib(),
        dwell=hand.DwellTracker(dwell_ms=1200, tol_mm=8, path_mm=19),
        last_pos_mm=None, last_hand_t=0.0,
        dwell_fired=False, dwell_progress=0.0, dwell_pos_px=None,
        occlude_since=None,
        _occ_run=0, _occ_clear=0,
        _story_started=False, _story_no_audio_t=None,
        _answer_started=False, _answer_no_audio_t=None,
        _ptt_voice_once=False,
    )


def _feed(app, now, tip):
    """喂一帧手检测结果（tip=None 表示这帧没检出手），同步 last_hand_t。"""
    # gesture="point"：只认食指伸出（扶书手/手掌不算指物），与 hand_mp 规则一致
    hr = None if tip is None else SimpleNamespace(tip=tip, gesture="point")
    if tip is not None:
        app.last_hand_t = now
    return main_mod.App._build_signals(app, now, hr, None, hand_checked=True)


class TestHandMissGrace(unittest.TestCase):
    def test_brief_miss_keeps_dwell_and_still_fires(self):
        app = _stub()
        _feed(app, 0.0, (100.0, 100.0))
        _feed(app, 0.7, (100.0, 100.0))
        # 1.0s 这帧漏检（距上次检出手 0.3s < 宽限 0.35s）：不清零、不触发
        s = _feed(app, 1.0, None)
        self.assertFalse(s.point_dwell)
        self.assertGreater(app.dwell_progress, 0.5)
        self.assertIsNotNone(app.dwell.anchor)
        # 下一帧手又检出了，停住已满 1.2s → 兑现触发
        s = _feed(app, 1.3, (100.0, 100.0))
        self.assertTrue(s.point_dwell)

    def test_sustained_miss_resets(self):
        app = _stub()
        _feed(app, 0.0, (100.0, 100.0))
        _feed(app, 0.7, (100.0, 100.0))
        # 1.5s 仍漏检（距上次 0.8s > 宽限）：当真没手，复位
        s = _feed(app, 1.5, None)
        self.assertFalse(s.point_dwell)
        self.assertEqual(app.dwell_progress, 0.0)
        self.assertIsNone(app.dwell.anchor)

    def test_grace_zero_rollback_resets_on_miss(self):
        app = _stub()
        with mock.patch.object(C, "HAND_MISS_GRACE_S", 0.0):
            _feed(app, 0.0, (100.0, 100.0))
            _feed(app, 0.7, (100.0, 100.0))
            s = _feed(app, 1.0, None)   # 宽限=0 → 漏帧即清零（旧行为）
            self.assertFalse(s.point_dwell)
            self.assertEqual(app.dwell_progress, 0.0)
            self.assertIsNone(app.dwell.anchor)


if __name__ == "__main__":
    unittest.main()