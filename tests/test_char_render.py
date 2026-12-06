"""角色活化的渲染层与状态机集成测试（SDL dummy，无相机/投影仪）。

为什么需要这一层：char_anim 的纯函数测试只能证明"指令对"，不能证明
renderer 真的把光画到了屏幕上、且只在阅读态画。这里用离屏 Surface
逐像素断言加色效果，把"接线"也锁死。

覆盖：
  1. 无 char_anim / 非阅读态 / 开关关闭 → 一个像素都不加
  2. S4A/S5 有 char_anim → 屏幕出现加色（且只增不减）
  3. 登场粒子只放一次（同一角色重复指不重复喷）
  4. _activate_char：角色匹配才登记、无 bbox 也登记但不出光、
     同名再指不重放登场、非角色对象不登记
  5. _update_char_anim：离开阅读态收光、静默超时收光
"""
from __future__ import annotations

import os
import types
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import numpy as np  # noqa: E402
import pygame  # noqa: E402

from app import char_anim, config as C, main as main_mod, state  # noqa: E402


def _renderer():
    pygame.font.init()
    screen = pygame.Surface((C.OUT_W, C.OUT_H))
    return main_mod.Renderer(screen, (C.OUT_W, C.OUT_H),
                             (0, 0, C.OUT_W, C.OUT_H), 1.0)


def _app(st, ch=None, burst_key=None):
    app = SimpleNamespace(machine=SimpleNamespace(state=st),
                          obs=None, calib=None, char_anim=ch)
    if burst_key is not None:
        app._char_burst_key = burst_key
    return app


def _lit_pixels(screen) -> int:
    arr = pygame.surfarray.array3d(screen)
    return int(np.count_nonzero(arr.sum(axis=2)))


class TestCharRenderGating(unittest.TestCase):
    def setUp(self):
        # 默认开关是关的（生产默认），测试要显式打开才测得到绘制路径
        self.patch = mock.patch.object(C, "CHARACTER_ANIM", True)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.r = _renderer()
        self.ch = char_anim.CharState(
            name="小鱼", bbox=(0.10, 0.40, 0.20, 0.15),
            entered_at=0.0, speaking=True)

    def test_no_state_draws_nothing(self):
        app = _app(state.State.S4A)
        self.r._draw_character(app, 1.0)
        self.assertEqual(0, _lit_pixels(self.r.screen))

    def test_non_reading_state_draws_nothing(self):
        app = _app(state.State.S6, self.ch)
        self.r._draw_character(app, 1.0)
        self.assertEqual(0, _lit_pixels(self.r.screen))

    def test_switch_off_draws_nothing(self):
        app = _app(state.State.S4A, self.ch)
        with mock.patch.object(C, "CHARACTER_ANIM", False):
            self.r._draw_character(app, 1.0)
        self.assertEqual(0, _lit_pixels(self.r.screen))

    def test_reading_state_adds_light(self):
        app = _app(state.State.S5, self.ch)
        self.r._draw_character(app, 1.0)
        self.assertGreater(_lit_pixels(self.r.screen), 0)

    def test_light_is_additive_only(self):
        app = _app(state.State.S4A, self.ch)
        before = pygame.surfarray.array3d(self.r.screen).copy()
        self.r._draw_character(app, 1.0)
        after = pygame.surfarray.array3d(self.r.screen)
        self.assertTrue(np.all(after >= before), "加色不能变暗任何像素")
        self.assertTrue(np.any(after > before))

    def test_entry_burst_fires_once_per_entry(self):
        app = _app(state.State.S4A, self.ch)
        self.r._draw_character(app, 0.1)
        first = len(self.r.particles.parts)
        self.assertGreater(first, 0)
        self.r._draw_character(app, 0.2)
        self.assertEqual(first, len(self.r.particles.parts),
                         "同一次登场不应重复喷粒子")
        # 重新登场（entered_at 变化）→ 允许再喷一次
        app2 = _app(state.State.S4A, char_anim.CharState(
            name="小鱼", bbox=(0.10, 0.40, 0.20, 0.15),
            entered_at=5.0, speaking=True), burst_key=app._char_burst_key)
        self.r._draw_character(app2, 5.1)
        self.assertGreater(len(self.r.particles.parts), first)

    def test_bbox_missing_draws_nothing(self):
        app = _app(state.State.S4A, char_anim.CharState(
            name="小鱼", bbox=None, entered_at=0.0, speaking=True))
        self.r._draw_character(app, 1.0)
        self.assertEqual(0, _lit_pixels(self.r.screen))


def _bare_app(**kw):
    tracker = SimpleNamespace(calls=[])
    tracker.absorb = lambda now, duration=None: tracker.calls.append(
        (now, duration))
    app = SimpleNamespace(
        characters=[{"name": "小和尚", "desc": "一个挑水的小男孩"}],
        char_anim=None, _char_burst_key=None, _char_live_t=0.0,
        _say_inflight=0, _answer_started=False,
        machine=SimpleNamespace(state=state.State.S4A),
        page_tracker=tracker)
    app._absorb_char_light = types.MethodType(
        main_mod.App._absorb_char_light, app)
    app._clear_char_anim = types.MethodType(
        main_mod.App._clear_char_anim, app)
    app._char_object = types.MethodType(main_mod.App._char_object, app)
    # staticmethod：直接从类取到底层函数，不能再绑 self
    app._bbox_tuple = main_mod.App._bbox_tuple
    for k, v in kw.items():
        setattr(app, k, v)
    return app


class TestActivateChar(unittest.TestCase):
    def setUp(self):
        self.patch = mock.patch.object(C, "CHARACTER_ALIVE", True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _activate(self, app, obj, now=1.0):
        main_mod.App._activate_char(app, obj, now)

    def test_non_character_not_activated(self):
        app = _bare_app()
        self._activate(app, {"name": "水桶", "bbox": [0.1, 0.1, 0.1, 0.1]})
        self.assertIsNone(app.char_anim)

    def test_character_activated_with_bbox(self):
        app = _bare_app()
        self._activate(app, {"name": "小和尚", "bbox": [0.2, 0.3, 0.1, 0.2]})
        self.assertIsNotNone(app.char_anim)
        self.assertEqual("小和尚", app.char_anim.name)
        self.assertEqual((0.2, 0.3, 0.1, 0.2), app.char_anim.bbox)
        # 登场边沿必须开吸收窗：否则书页上的新光会被当成翻页
        self.assertEqual(1, len(app.page_tracker.calls))

    def test_character_without_bbox_still_registered(self):
        """借不到坐标：登记但不画（语音/音色照常），绝不猜一个位置打光。"""
        app = _bare_app()
        self._activate(app, {"name": "小和尚", "desc": "在挑水"})
        self.assertIsNotNone(app.char_anim)
        self.assertIsNone(app.char_anim.bbox)
        self.assertEqual([], char_anim.build_char_commands(app.char_anim, 1.0))

    def test_repeat_point_same_char_keeps_entered_at(self):
        app = _bare_app()
        obj = {"name": "小和尚", "bbox": [0.2, 0.3, 0.1, 0.2]}
        self._activate(app, obj, now=1.0)
        first = app.char_anim.entered_at
        self._activate(app, obj, now=3.0)
        self.assertEqual(first, app.char_anim.entered_at, "同一角色不重放登场")

    def test_switch_off_never_activates(self):
        app = _bare_app()
        with mock.patch.object(C, "CHARACTER_ALIVE", False):
            self._activate(app, {"name": "小和尚", "bbox": [0.2, 0.3, 0.1, 0.2]})
        self.assertIsNone(app.char_anim)


class TestUpdateCharAnim(unittest.TestCase):
    def setUp(self):
        self.patch = mock.patch.object(C, "CHARACTER_ALIVE", True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _update(self, app, now):
        main_mod.App._update_char_anim(app, now)

    def test_leaving_reading_state_clears(self):
        app = _bare_app(char_anim=char_anim.CharState(
            name="小鱼", bbox=(0.1, 0.4, 0.2, 0.15), entered_at=0.0))
        app.machine = SimpleNamespace(state=state.State.S7)
        self._update(app, 1.0)
        self.assertIsNone(app.char_anim)
        # 回归：收光也必须开吸收窗。曾因依赖 self.char_anim 取键而永远不触发。
        self.assertEqual(1, len(app.page_tracker.calls))

    def test_clear_is_idempotent_no_extra_absorb(self):
        app = _bare_app(char_anim=char_anim.CharState(
            name="小鱼", bbox=(0.1, 0.4, 0.2, 0.15), entered_at=0.0))
        app.machine = SimpleNamespace(state=state.State.S7)
        self._update(app, 1.0)
        self._update(app, 1.1)
        self.assertEqual(1, len(app.page_tracker.calls), "收光只开一次窗口")

    def test_silent_timeout_clears(self):
        app = _bare_app(char_anim=char_anim.CharState(
            name="小鱼", bbox=(0.1, 0.4, 0.2, 0.15), entered_at=0.0))
        self._update(app, C.CHAR_ANIM_HOLD_S + 1.0)
        self.assertIsNone(app.char_anim)

    def test_speaking_marks_state(self):
        app = _bare_app(char_anim=char_anim.CharState(
            name="小鱼", bbox=(0.1, 0.4, 0.2, 0.15), entered_at=0.0))
        app._say_inflight = 1
        self._update(app, 1.0)
        self.assertTrue(app.char_anim.speaking)
        app._say_inflight = 0
        self._update(app, 1.2)
        self.assertFalse(app.char_anim.speaking)


class TestAutoChar(unittest.TestCase):
    """新页就绪时自动点亮第一个可定位角色（讲述态"活起来"）。"""

    def setUp(self):
        self.patches = [
            mock.patch.object(C, "CHARACTER_ALIVE", True),
            mock.patch.object(C, "CHARACTER_ANIM", True),
            mock.patch.object(C, "CHARACTER_STORY_GLOW", True),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def test_lights_first_locatable_character(self):
        app = _bare_app()
        app.objects = [
            {"name": "大树", "bbox": [0.0, 0.0, 0.2, 0.2]},
            {"name": "小和尚", "bbox": [0.4, 0.3, 0.1, 0.2]},
        ]
        main_mod.App._auto_char(app, now=2.0)
        self.assertIsNotNone(app.char_anim)
        self.assertEqual("小和尚", app.char_anim.name)
        self.assertFalse(app.char_anim.speaking, "讲述态不动口型")

    def test_skips_character_without_bbox(self):
        app = _bare_app()
        app.characters = [{"name": "小鱼"}, {"name": "小和尚"}]
        app.objects = [{"name": "小和尚", "desc": "在挑水"}]  # 无 bbox
        main_mod.App._auto_char(app, now=2.0)
        self.assertIsNone(app.char_anim, "借不到坐标就不画")

    def test_story_glow_switch_off(self):
        app = _bare_app()
        app.objects = [{"name": "小和尚", "bbox": [0.4, 0.3, 0.1, 0.2]}]
        with mock.patch.object(C, "CHARACTER_STORY_GLOW", False):
            main_mod.App._auto_char(app, now=2.0)
        self.assertIsNone(app.char_anim)

    def test_contains_match_bridges_vlm_naming(self):
        """VLM 独立生成 characters 与 objects，名字常不一致（"小乌龟"/"绿色小乌龟"）。"""
        app = _bare_app()
        app.characters = [{"name": "小乌龟"}]
        app.objects = [{"name": "绿色小乌龟", "bbox": [0.2, 0.2, 0.1, 0.1]}]
        main_mod.App._auto_char(app, now=2.0)
        self.assertIsNotNone(app.char_anim)
        self.assertEqual("小乌龟", app.char_anim.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
