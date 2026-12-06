"""Max 试用模式：额度硬约束、开关状态、开机询问的判定与画面。

严格约束由 backend/max_trial.py 收口：整次运行 1 条视频、时长 ≤5 秒；
这里把它和投影端的开机询问一起锁住，避免以后改坏成"每页都出片"。
"""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from app import config as C
from app import main as main_mod
from app import renderer as renderer_mod
from backend import max_trial


def _reset() -> None:
    max_trial._enabled = False
    max_trial._enabled_at = 0.0
    max_trial._videos_done = 0
    max_trial._video_busy = False


class TestMaxTrialState(unittest.TestCase):
    def setUp(self):
        _reset()
        self.env = mock.patch.dict(
            os.environ,
            {"MAX_API_KEY": "sk-test", "MAX_API_BASE": "https://x.test/"},
            clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        _reset()

    def test_default_off(self):
        self.assertFalse(max_trial.is_on())
        self.assertEqual(max_trial.video_left(), 1)

    def test_enable_without_key_reports_reason(self):
        with mock.patch.dict(os.environ, {"MAX_API_KEY": ""}, clear=False), \
                mock.patch.object(max_trial, "DEEPSEEK_API_KEY", ""):
            res = max_trial.set_enabled(True)
        self.assertFalse(res["enabled"])
        self.assertIn("MAX_API_KEY", res["reason"])

    def test_enable_and_quota_is_one_video(self):
        res = max_trial.set_enabled(True)
        self.assertTrue(res["enabled"])
        self.assertEqual(res["video_left"], 1)

        max_trial.begin_video()
        self.assertEqual(max_trial.video_left(), 0, "在生成中的那条也要占额度")
        max_trial.finish_video(True)
        self.assertEqual(max_trial.video_left(), 0)
        with self.assertRaises(max_trial.VideoQuotaExhausted):
            max_trial.begin_video()

    def test_failed_submit_does_not_burn_quota(self):
        max_trial.set_enabled(True)
        max_trial.begin_video()
        max_trial.finish_video(False)
        self.assertEqual(max_trial.video_left(), 1)
        max_trial.begin_video()          # 还能再来一次
        max_trial.finish_video(True)

    def test_seconds_capped_at_five(self):
        with mock.patch.dict(os.environ, {"MAX_VIDEO_SECONDS": "12"}, clear=False):
            self.assertEqual(max_trial.video_seconds(), 5)
        with mock.patch.dict(os.environ, {"MAX_VIDEO_SECONDS": "3"}, clear=False):
            self.assertEqual(max_trial.video_seconds(), 3)

    def test_status_never_leaks_key(self):
        max_trial.set_enabled(True)
        text = repr(max_trial.status())
        self.assertNotIn("sk-test", text)
        self.assertEqual(max_trial.status()["video_limit"], 1)


class TestGateVoice(unittest.TestCase):
    """开机询问的语音判定：否定优先，"不要"里的"要"不能算同意。"""

    def _app(self):
        calls = []
        app = SimpleNamespace(
            _max_gate="ask",
            _max_gate_t0=10.0,
            _max_gate_left=C.MAX_TRIAL_ASK_S,
            _max_gate_pending=None,
            dwell_fired=False,
            dwell_pos_px=None,
            renderer=SimpleNamespace(max_prompt_hit=lambda pos: None),
            _drop_audio=lambda p: calls.append(("drop", p)),
            _voice_hint=lambda t: calls.append(("hint", t)),
            _say_async=lambda t: calls.append(("say", t)),
            _max_gate_remaining=lambda now: max(
                0.0, C.MAX_TRIAL_ASK_S - (now - 10.0)),
            _max_gate_resolve=lambda now, ok: calls.append(("resolve", ok)))
        return app, calls

    def test_negative_wins(self):
        app, calls = self._app()
        main_mod.App._max_gate_voice(app, "不要", "p", 11.0)
        self.assertEqual([c for c in calls if c[0] == "resolve"],
                         [("resolve", False)])

    def test_positive(self):
        app, calls = self._app()
        main_mod.App._max_gate_voice(app, "我要进去", "p", 11.0)
        self.assertEqual([c for c in calls if c[0] == "resolve"],
                         [("resolve", True)])

    def test_unclear_repeats_the_question(self):
        app, calls = self._app()
        main_mod.App._max_gate_voice(app, "今天天气不错", "p", 11.0)
        self.assertFalse([c for c in calls if c[0] == "resolve"])
        self.assertTrue([c for c in calls if c[0] == "say"])

    def test_short_yes_during_prompt_is_kept(self):
        """孩子听到半句就答“要”：很短且明确，不能被当成回声丢掉。"""
        app, calls = self._app()
        with mock.patch.object(main_mod.voice, "is_playing",
                               return_value=True), \
                mock.patch.object(main_mod.voice, "short_playing",
                                  return_value=False):
            main_mod.App._max_gate_voice(app, "要", "p", 11.0)
        self.assertEqual([c for c in calls if c[0] == "resolve"],
                         [("resolve", True)])

    def test_long_echo_during_prompt_is_dropped(self):
        """提问自己的长句回声不能替孩子作答。"""
        app, calls = self._app()
        with mock.patch.object(main_mod.voice, "is_playing",
                               return_value=True), \
                mock.patch.object(main_mod.voice, "short_playing",
                                  return_value=False):
            main_mod.App._max_gate_voice(
                app, "想进入就说要不想就说不要", "p", 11.0)
        self.assertFalse([c for c in calls if c[0] == "resolve"])
        self.assertFalse([c for c in calls if c[0] == "say"])

    def test_long_echo_after_prompt_does_not_answer(self):
        """提问播完后才送到的整句回声，也不能把询问答成“跳过”。"""
        app, calls = self._app()
        with mock.patch.object(main_mod.voice, "is_playing",
                               return_value=False), \
                mock.patch.object(main_mod.voice, "short_playing",
                                  return_value=False):
            main_mod.App._max_gate_voice(
                app, "要进入Max试用模式吗想进入就说要不想就说不要", "p", 11.0)
        self.assertFalse([c for c in calls if c[0] == "resolve"])
        self.assertTrue([c for c in calls if c[0] == "say"])

    def test_timeout_defaults_to_skip(self):
        app, calls = self._app()
        main_mod.App._max_gate_tick(app, 10.0 + C.MAX_TRIAL_ASK_S + 0.1)
        self.assertEqual([c for c in calls if c[0] == "resolve"],
                         [("resolve", False)])

    def test_finger_on_enter_button_accepts(self):
        app, calls = self._app()
        app.dwell_fired = True
        app.dwell_pos_px = (100.0, 100.0)
        app.renderer = SimpleNamespace(max_prompt_hit=lambda pos: "enter")
        main_mod.App._max_gate_tick(app, 12.0)      # 过了 1.5 s 生效窗口
        self.assertEqual([c for c in calls if c[0] == "resolve"],
                         [("resolve", True)])

    def test_finger_ignored_right_after_prompt(self):
        """开机瞬间手指还在书位上：前 1.5 s 的停留不能替用户点“进入”。"""
        app, calls = self._app()
        app.dwell_fired = True
        app.dwell_pos_px = (100.0, 100.0)
        app.renderer = SimpleNamespace(max_prompt_hit=lambda pos: "enter")
        main_mod.App._max_gate_tick(app, 10.2)
        self.assertFalse([c for c in calls if c[0] == "resolve"])


class TestGateWaitsForPrompt(unittest.TestCase):
    """问题还没播完就切走，会被"开启语/你好呀"冲掉——必须先播完再生效。"""

    def test_resolve_defers_while_prompt_playing(self):
        app = SimpleNamespace(_max_gate="ask", _max_gate_pending=None)
        with mock.patch.object(main_mod.voice, "is_playing", return_value=True), \
                mock.patch.object(main_mod.voice, "short_playing",
                                  return_value=False):
            main_mod.App._max_gate_resolve(app, 10.0, True)
        self.assertEqual(app._max_gate, "ask", "提问没播完不能进入")
        self.assertTrue(app._max_gate_pending)

    def test_pending_applies_once_prompt_ends(self):
        calls = []
        app = SimpleNamespace(
            _max_gate="ask", _max_gate_pending=True,
            _max_gate_t0=10.0, _max_gate_left=10.0,
            _apply_max_gate=lambda now, ok: calls.append(ok))
        with mock.patch.object(main_mod.voice, "is_playing", return_value=False), \
                mock.patch.object(main_mod.voice, "short_playing",
                                  return_value=False):
            main_mod.App._max_gate_tick(app, 12.0)
        self.assertEqual(calls, [True])


class TestBootQuiet(unittest.TestCase):
    """开机第一句没说完前，状态机不能抢话。

    现场日志：欢迎词“你好呀……”说了 0.4 s 就被 S0 发现书后的
    “把书放好，我们一起读！”整句顶掉——用户听到的是半句欢迎 + 一句新提示。
    """

    def test_start_after_boot_marks_quiet(self):
        app = SimpleNamespace(_boot_quiet=False, _finger_calib_start_at=None,
                              _tutorial_start_at=None,
                              _say_async=lambda t: None)
        with mock.patch.object(main_mod.tutorial_mod, "should_finger_calib",
                               return_value=False), \
                mock.patch.object(main_mod.tutorial_mod, "should_auto_start",
                                  return_value=False):
            main_mod.App._start_after_boot(app, 10.0, say_welcome=False)
        self.assertTrue(app._boot_quiet,
                        "开场白期间必须拦住状态机，否则会被下一句顶掉")

    def test_quiet_flag_set_even_when_nothing_is_said(self):
        """教程/手指校准分支不说话：标志也要置上，由主循环在无语音时立刻清掉。"""
        app = SimpleNamespace(_boot_quiet=False, _finger_calib_start_at=None,
                              _tutorial_start_at=None, calib=object(),
                              _say_async=lambda t: None)
        with mock.patch.object(main_mod.tutorial_mod, "should_finger_calib",
                               return_value=True), \
                mock.patch.object(main_mod.tutorial_mod, "should_auto_start",
                                  return_value=False):
            main_mod.App._start_after_boot(app, 10.0)
        self.assertTrue(app._boot_quiet)


class TestMaxPromptScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((C.OUT_W, C.OUT_H))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def _renderer(self):
        return renderer_mod.Renderer(self.screen, (C.OUT_W, C.OUT_H),
                                     (0, 0, C.OUT_W, C.OUT_H), 1.0)

    def test_draws_visible_and_hit_boxes(self):
        r = self._renderer()
        self.screen.fill((0, 0, 0))
        app = SimpleNamespace(_max_gate_left=12.0)
        r.draw_max_prompt(app, 1.0)
        self.assertTrue(pygame.surfarray.array3d(self.screen).any(),
                        "开机询问必须可见")
        rects = r.max_prompt_rects()
        for key, (x, y, w, h) in rects.items():
            with self.subTest(key=key):
                self.assertEqual(r.max_prompt_hit((x + w / 2, y + h / 2)), key)
        skip, enter = rects["skip"], rects["enter"]
        self.assertLessEqual(skip[0] + skip[2], enter[0],
                             "两个按钮不能重叠")
        self.assertEqual(r.max_prompt_hit((0, 0)), None)

    def test_hint_rows_have_room_below_buttons(self):
        """操作提示/倒计时要排在按钮下沿之外，不能压在按钮框上。"""
        r = self._renderer()
        _px, py = r._max_panel_tl()
        bottom = max(y + h for _x, y, _w, h in r.max_prompt_rects().values())
        room = py + r._MAX_PANEL_H - bottom
        self.assertGreaterEqual(
            room, 2 * C.FONT_SIZE_SMALL + 40,
            "按钮下方至少留两行小字的空间，避免字幕与交互框重叠")


if __name__ == "__main__":
    unittest.main()
