"""识字卡命中环（_draw_card_hit）加色不变性回归。

投影只能加光。命中环原先用 SRCALPHA + 普通 blit，环压到亮字形笔画时会
替换（可能变暗）而非叠加。改成预乘 RGB + BLEND_RGB_ADD 后：任何像素只增
不减；淡出靠缩放 RGB（BLEND_RGB_ADD 忽略 alpha）。用桩对象驱动真实方法。
"""
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pygame
from PIL import Image

from app import config as C
from app import main as main_mod
from backend.agents import pinyin_label


def _stub(screen, box=(60, 60, 40, 40), t=0.0):
    return SimpleNamespace(screen=screen, scale=1.0, origin=(0, 0),
                           card_hit=("字", box, t), _card_fit=(1.0, 0.0, 0.0))


class TestCardHitAdditive(unittest.TestCase):
    def test_ring_only_adds_light(self):
        screen = pygame.Surface((200, 200))
        screen.fill((40, 30, 20))           # 非黑底，验证不替换变暗
        before = pygame.surfarray.array3d(screen).copy()
        main_mod.App._draw_card_hit(_stub(screen), now=0.0)
        after = pygame.surfarray.array3d(screen)
        self.assertTrue(np.all(after >= before))   # 加色：绝不变暗
        self.assertTrue(np.any(after > before))    # 确实叠了光

    def test_fade_scales_brightness(self):
        def peak(now):
            screen = pygame.Surface((200, 200))
            screen.fill((0, 0, 0))
            main_mod.App._draw_card_hit(_stub(screen), now=now)
            return int(pygame.surfarray.array3d(screen).max())
        self.assertGreater(peak(0.0), peak(1.1))   # hold=1.2，越接近越淡

    def test_expired_clears_hit(self):
        screen = pygame.Surface((200, 200))
        stub = _stub(screen)
        main_mod.App._draw_card_hit(stub, now=2.0)  # age > hold
        self.assertIsNone(stub.card_hit)


class TestSafeAreaLayout(unittest.TestCase):
    def test_measured_insets_define_safe_rect(self):
        stub = SimpleNamespace()
        rect = main_mod.Renderer.safe_rect(stub)
        for got, want in zip(rect, (345.6, 108.0, 1228.8, 907.2)):
            self.assertAlmostEqual(got, want)

    def test_card_fit_stays_inside_safe_rect(self):
        stub = SimpleNamespace()
        stub.safe_rect = lambda: main_mod.Renderer.safe_rect(stub)
        k, x, y = main_mod.Renderer.fit_safe(stub, C.OUT_W, C.OUT_H)
        sx, sy, sw, sh = stub.safe_rect()
        self.assertGreaterEqual(x, sx)
        self.assertGreaterEqual(y, sy)
        self.assertLessEqual(x + C.OUT_W * k, sx + sw)
        self.assertLessEqual(y + C.OUT_H * k, sy + sh)

    def test_safe_area_single_rollback(self):
        stub = SimpleNamespace()
        with mock.patch.object(C, "PROJ_SAFE_AREA_ENABLED", False):
            self.assertEqual(main_mod.Renderer.safe_rect(stub),
                             (0.0, 0.0, float(C.OUT_W), float(C.OUT_H)))

    def test_make_card_lays_out_at_safe_size_without_downscaling(self):
        ann = SimpleNamespace(size=(840, 600), glyphs=[object(), object()],
                              lines=["兔子"], font_size=120)
        raw, converted = mock.Mock(), mock.Mock()
        scaled = mock.Mock()
        scaled.convert.return_value = converted
        stub = SimpleNamespace(
            story="兔子", page_text="", scale=1.0,
            renderer=SimpleNamespace(
                safe_rect=lambda: (100.0, 50.0, 800.0, 600.0),
                card_page_gutter=lambda: 118),
            page_tracker=mock.Mock(), card_hit="旧命中")
        metrics = {"hz_size": 120, "cols": 2}
        with mock.patch.object(pinyin_label, "grid_pages",
                               return_value=([[{"char": "兔", "pinyin": "tù"}],
                                              [{"char": "子", "pinyin": "zi"}]],
                                             metrics)) as grid_pages, \
                mock.patch.object(pinyin_label, "render_grid",
                                  return_value=ann) as render_grid, \
                mock.patch.object(pinyin_label, "compose",
                                  return_value=Image.new("RGB", (840, 600))), \
                mock.patch.object(main_mod.pygame.image, "frombuffer",
                                  return_value=raw), \
                mock.patch.object(main_mod.pygame.transform, "smoothscale",
                                  return_value=scaled) as smoothscale:
            main_mod.App._make_card(stub)
        grid_pages.assert_any_call("兔子", (840, 600))
        grid_pages.assert_any_call("兔子", (840, 600), side_pad=118)
        render_grid.assert_called_once_with([{"char": "兔", "pinyin": "tù"}],
                                            (840, 600), metrics)
        self.assertEqual(smoothscale.call_args.args[1], (840, 600))
        # 卡片加宽 5% 后仍居中：起点左移 20 px
        self.assertEqual(stub._card_fit, (1.0, 80.0, 50.0))
        self.assertIs(stub.card_surf, converted)
        self.assertIs(stub.card_ann, ann)
        self.assertIsNone(stub.card_hit)
        self.assertEqual(stub.card_page_count, 2)
        self.assertEqual(stub.card_page_index, 0)

    def test_make_card_replans_pages_when_buttons_need_room(self):
        """多页卡要给左右翻页按钮让空档：第二次排版必须带 side_pad。"""
        ann = SimpleNamespace(size=(840, 600), glyphs=[object()],
                              lines=["兔子"], font_size=100)
        metrics = {"hz_size": 100, "cols": 2}
        stub = SimpleNamespace(
            story="兔子", page_text="", scale=1.0,
            renderer=SimpleNamespace(
                safe_rect=lambda: (100.0, 50.0, 800.0, 600.0),
                card_page_gutter=lambda: 118),
            page_tracker=mock.Mock(), card_hit=None)
        with mock.patch.object(
                pinyin_label, "grid_pages",
                side_effect=[([[{"char": "兔"}], [{"char": "子"}]], metrics),
                             ([[{"char": "兔"}], [{"char": "子"}]], metrics)],
        ) as grid_pages, \
                mock.patch.object(pinyin_label, "render_grid", return_value=ann), \
                mock.patch.object(pinyin_label, "compose",
                                  return_value=Image.new("RGB", (840, 600))), \
                mock.patch.object(main_mod.pygame.image, "frombuffer",
                                  return_value=mock.Mock()), \
                mock.patch.object(main_mod.pygame.transform, "smoothscale",
                                  return_value=mock.Mock()):
            main_mod.App._make_card(stub)
        self.assertEqual(grid_pages.call_args_list[-1],
                         mock.call("兔子", (840, 600), side_pad=118))

    def test_card_tap_maps_direct_safe_area_coordinates(self):
        seen = []
        ann = SimpleNamespace(glyph_at=lambda x, y: seen.append((x, y)))
        stub = SimpleNamespace(card_ann=ann, card_surf=object(),
                               dwell_fired=True, dwell_pos_px=(740.0, 530.0),
                               _card_fit=(1.0, 345.6, 108.0))
        main_mod.App._card_tap(stub, now=1.0)
        self.assertEqual(len(seen), 1)
        self.assertAlmostEqual(seen[0][0], 394.4)
        self.assertAlmostEqual(seen[0][1], 422.0)

    def test_card_tap_accepts_pinch_edge(self):
        """卡片上捏合/轻点也要能点字：不能只认停留。"""
        seen = []
        ann = SimpleNamespace(glyph_at=lambda x, y: seen.append((x, y)))
        stub = SimpleNamespace(card_ann=ann, card_surf=object(),
                               dwell_fired=False, _card_tap_edge=True,
                               dwell_pos_px=(740.0, 530.0),
                               _card_fit=(1.0, 345.6, 108.0))
        main_mod.App._card_tap(stub, now=1.0)
        self.assertEqual(len(seen), 1)

    def test_hints_can_use_top_and_bottom_clear_bands(self):
        pygame.font.init()
        screen = mock.Mock()
        stub = SimpleNamespace(
            screen=screen, scale=1.0, ox=0, oy=0,
            font=pygame.font.Font(None, 28),
            safe_rect=lambda: (345.6, 108.0, 1228.8, 907.2),
            _wrap_text=lambda text, max_w: [text])
        main_mod.Renderer._text_center(stub, "顶部提示", C.OUT_H * 0.045,
                                       (255, 255, 255))
        main_mod.Renderer._text_center(stub, "底部提示", C.OUT_H * 0.955,
                                       (255, 255, 255))
        top_y = screen.blit.call_args_list[0].args[1][1]
        bottom_y = screen.blit.call_args_list[1].args[1][1]
        self.assertLess(top_y, 108.0)
        self.assertGreater(bottom_y, 108.0 + 907.2)
        self.assertLessEqual(bottom_y + stub.font.get_linesize(),
                             C.OUT_H - C.SAFE_MARGIN_PX)

    def test_hint_change_absorbs_projection_once(self):
        tracker = mock.Mock()
        stub = SimpleNamespace(voice_hint="", voice_hint_t=0.0,
                               page_tracker=tracker)
        main_mod.App._voice_hint(stub, "你好", now=10.0)
        main_mod.App._voice_hint(stub, "你好", now=10.1)
        main_mod.App._voice_hint(stub, "", now=11.0)
        self.assertEqual(tracker.absorb.call_args_list,
                         [mock.call(10.0, duration=C.PAGE_ABSORB_LIGHT_S),
                          mock.call(11.0, duration=C.PAGE_ABSORB_LIGHT_S)])

    def test_automatic_hint_expiry_also_absorbs(self):
        tracker = mock.Mock()
        app = SimpleNamespace(
            page_hint=None, voice_hint="过期提示", voice_hint_t=0.0,
            parent_mode=False, onboard_t=0.0, voice_mode="ptt",
            machine=SimpleNamespace(state=main_mod.state.State.S4),
            page_tracker=tracker, _voice_hint_projected=True,
            _onboard_projected=True)
        now = C.VOICE_ONBOARD_S + 1.0
        main_mod.Renderer._voice_hints(SimpleNamespace(), app, now)
        self.assertEqual(tracker.absorb.call_args_list,
                         [mock.call(now, duration=C.PAGE_ABSORB_LIGHT_S),
                          mock.call(now, duration=C.PAGE_ABSORB_LIGHT_S)])
        self.assertFalse(app._voice_hint_projected)
        self.assertFalse(app._onboard_projected)

    def test_card_hint_visibility_uses_expiry_not_nonempty_text(self):
        app = SimpleNamespace(voice_hint="过期提示", voice_hint_t=10.0)
        hold = C.VOICE_HINT_MS / 1000.0
        self.assertTrue(main_mod.Renderer._voice_hint_visible(app, 10.0 + hold - 0.1))
        self.assertFalse(main_mod.Renderer._voice_hint_visible(app, 10.0 + hold + 0.1))

    def test_hint_visible_until_tts_audio_ends(self):
        """字幕要跟 TTS 走：音频比 4 s 长时，固定停留不能先把字擦掉。"""
        app = SimpleNamespace(voice_hint="这是一条比较长的回答",
                              voice_hint_t=10.0, voice_hint_until=16.0)
        hold = C.VOICE_HINT_MS / 1000.0
        self.assertTrue(main_mod.Renderer._voice_hint_visible(
            app, 10.0 + hold + 1.0))
        self.assertTrue(main_mod.Renderer._voice_hint_visible(app, 15.9))
        self.assertFalse(main_mod.Renderer._voice_hint_visible(app, 16.1))

    def test_hint_follow_audio_extends_deadline(self):
        app = SimpleNamespace(voice_hint="回答", voice_hint_until=0.0)
        with mock.patch.object(main_mod.voice, "duration", return_value=6.0):
            main_mod.App._hint_follow_audio(app, "answer.wav", now=10.0)
        self.assertAlmostEqual(app.voice_hint_until, 16.35, places=6)

    def test_new_hint_drops_previous_audio_extension(self):
        app = SimpleNamespace(voice_hint="旧提示", voice_hint_t=10.0,
                              voice_hint_until=20.0,
                              page_tracker=mock.Mock())
        main_mod.App._voice_hint(app, "新提示", now=11.0)
        self.assertEqual(app.voice_hint_until, 0.0)
        self.assertFalse(main_mod.Renderer._voice_hint_visible(
            app, 11.0 + C.VOICE_HINT_MS / 1000.0 + 0.1))


class TestCardPaging(unittest.TestCase):
    """一页放不下时的翻页按钮与页切换。"""

    @staticmethod
    def _renderer():
        stub = SimpleNamespace(
            safe_rect=lambda: (345.6, 108.0, 1228.8, 907.2))
        stub.card_page_rects = lambda: main_mod.Renderer.card_page_rects(stub)
        return stub

    def test_page_buttons_live_inside_safe_area(self):
        rects = main_mod.Renderer.card_page_rects(self._renderer())
        sx, sy, sw, sh = 345.6, 108.0, 1228.8, 907.2
        for x, y, w, h in rects.values():
            self.assertGreaterEqual(x, sx)
            self.assertLessEqual(x + w, sx + sw)
            self.assertGreaterEqual(y, sy)
            self.assertLessEqual(y + h, sy + sh)

    def test_button_hit_and_miss(self):
        r = self._renderer()
        rects = main_mod.Renderer.card_page_rects(r)
        for key, (x, y, w, h) in rects.items():
            self.assertEqual(
                main_mod.Renderer.card_page_hit(r, (x + w / 2, y + h / 2)),
                key)
        self.assertIsNone(
            main_mod.Renderer.card_page_hit(r, (345.6 + 1228.8 / 2, 300.0)))

    def test_turn_page_updates_index_and_hint(self):
        stub = SimpleNamespace(
            _card_pages=[[{"char": "甲"}], [{"char": "乙"}]],
            card_page_count=2, card_page_index=0,
            _card_page_off=(10.0, 20.0),
            machine=SimpleNamespace(last_active=0.0),
            voice_hint="", voice_hint_t=0.0,
            _voice_hint=lambda msg: setattr(stub, "voice_hint", msg),
            page_tracker=mock.Mock(), _card_focus=None, card_hit=None)
        ann, surf = SimpleNamespace(glyphs=[]), object()
        with mock.patch.object(main_mod.App, "_card_render_page",
                               return_value=(ann, surf)):
            self.assertTrue(main_mod.App._card_turn_page(stub, 1, now=3.0))
            self.assertEqual(stub.card_page_index, 1)
            self.assertEqual(stub.voice_hint, "第 2/2 页")
            self.assertEqual(stub._card_fit, (1.0, 10.0, 20.0))
            # 已在最后一页：不再动，交给调用方提示"已经是最后一页"
            self.assertFalse(main_mod.App._card_turn_page(stub, 1, now=4.0))

    def test_single_page_card_does_not_turn(self):
        stub = SimpleNamespace(_card_pages=[[{"char": "甲"}]],
                               card_page_count=1, card_page_index=0)
        self.assertFalse(main_mod.App._card_turn_page(stub, 1, now=1.0))

    def test_tap_on_button_turns_page_instead_of_reading_glyph(self):
        seen = []
        ann = SimpleNamespace(glyph_at=lambda x, y: seen.append((x, y)),
                              glyphs=[])
        stub = SimpleNamespace(
            card_ann=ann, card_surf=object(), _card_fit=(1.0, 0.0, 0.0),
            card_page_count=3, card_page_index=1,
            _card_pages=[[], [], []], _card_page_off=(0.0, 0.0),
            dwell_fired=True, _card_tap_edge=False,
            dwell_pos_px=(60.0, 560.0), _card_focus=None, _card_read_last=None,
            renderer=SimpleNamespace(card_page_hit=lambda pos: "next"),
            machine=SimpleNamespace(last_active=0.0),
            voice_hint="", _voice_hint=lambda msg: None)
        with mock.patch.object(main_mod.App, "_card_render_page",
                               return_value=(ann, object())):
            main_mod.App._card_tap(stub, now=1.0)
        self.assertEqual(seen, [])          # 点在按钮上不能顺手读一个字
        self.assertEqual(stub.card_page_index, 2)


class TestProjectionFadeAbsorb(unittest.TestCase):
    """提示淡出期间必须覆盖吸收：alpha 每帧都在改变书页上的光。

    旧代码只在 visible 布尔跳变时吸收一次，语音提示最后 0.6 s / onboard
    最后 3 s 的逐帧淡出会先攒满 500 ms 判定期，形成假的 page.changed。
    现在用「固定截止 = 淡出结束 + 短尾」的短窗口，逐帧调用不会把窗口
    越推越远（那会吞掉随后 1~2 s 的正常翻页，见 sim_camera full 回归）。
    """

    @staticmethod
    def _renderer():
        # 只驱动 _voice_hints 的吸收逻辑，文字绘制用桩替掉
        return SimpleNamespace(_text_center=lambda *a, **k: None,
                               _bottom_line=lambda *a, **k: None)

    @staticmethod
    def _app(tracker, *, hint="", hint_t=0.0, onboard_t=-100.0,
             hint_projected=False, onboard_projected=False):
        """onboard_t=-100 让开机引导恒不可见，隔离被测的语音提示淡出。"""
        return SimpleNamespace(
            page_hint=None, voice_hint=hint, voice_hint_t=hint_t,
            parent_mode=False, onboard_t=onboard_t, voice_mode="ptt",
            machine=SimpleNamespace(state=main_mod.state.State.S4),
            page_tracker=tracker, _voice_hint_projected=hint_projected,
            _onboard_projected=onboard_projected)

    def test_hint_fade_absorbs_every_frame_with_fixed_deadline(self):
        tracker = mock.Mock()
        hold = C.VOICE_HINT_MS / 1000.0
        app = self._app(tracker, hint="提示", hint_t=10.0, hint_projected=True)
        with mock.patch.object(C, "PROJ_FADE_ABSORB_S", None), \
                mock.patch.object(C, "PAGE_ABSORB_LIGHT_S", 0.7):
            t1 = 10.0 + hold - 0.3          # 淡出中段
            main_mod.Renderer._voice_hints(self._renderer(), app, t1)
            t2 = t1 + 0.1
            main_mod.Renderer._voice_hints(self._renderer(), app, t2)
        calls = tracker.absorb.call_args_list
        self.assertEqual(len(calls), 2)
        fade_end = 10.0 + hold
        for call, t in zip(calls, (t1, t2)):
            self.assertAlmostEqual(call.args[0], t, places=6)
            # 截止时间固定为 fade_end + 0.7，剩余时长随时间递减
            self.assertAlmostEqual(call.kwargs["duration"],
                                   fade_end + 0.7 - t, places=6)

    def test_full_alpha_hint_does_not_keep_absorbing(self):
        """alpha 满值、画面不变时不续期，避免把整段提示都变成翻页盲区。"""
        tracker = mock.Mock()
        app = self._app(tracker, hint="提示", hint_t=10.0, hint_projected=True)
        with mock.patch.object(C, "PROJ_FADE_ABSORB_S", None):
            main_mod.Renderer._voice_hints(self._renderer(), app, 10.1)
        tracker.absorb.assert_not_called()

    def test_onboard_fade_absorbs(self):
        tracker = mock.Mock()
        app = self._app(tracker, onboard_t=0.0, onboard_projected=True)
        now = C.VOICE_ONBOARD_S - 1.0       # 淡出中段
        with mock.patch.object(C, "PROJ_FADE_ABSORB_S", None), \
                mock.patch.object(C, "PAGE_ABSORB_LIGHT_S", 0.7):
            main_mod.Renderer._voice_hints(self._renderer(), app, now)
        call = tracker.absorb.call_args_list
        self.assertEqual(len(call), 1)
        self.assertAlmostEqual(call[0].args[0], now, places=6)
        self.assertAlmostEqual(call[0].kwargs["duration"],
                               C.VOICE_ONBOARD_S + 0.7 - now, places=6)

    def test_fade_absorb_duration_is_configurable(self):
        """单一开关：真机可收窄淡出尾巴，降低真实翻页被吞的概率。"""
        tracker = mock.Mock()
        hold = C.VOICE_HINT_MS / 1000.0
        app = self._app(tracker, hint="提示", hint_t=10.0, hint_projected=True)
        t = 10.0 + hold - 0.3
        with mock.patch.object(C, "PROJ_FADE_ABSORB_S", 0.25):
            main_mod.Renderer._voice_hints(self._renderer(), app, t)
        call = tracker.absorb.call_args
        self.assertAlmostEqual(call.args[0], t, places=6)
        self.assertAlmostEqual(call.kwargs["duration"],
                               10.0 + hold + 0.25 - t, places=6)


class TestPageDiagFields(unittest.TestCase):
    """逐帧 trace 必须能对齐投影变化、吸收窗与连续计时。"""

    def test_trace_records_absorb_and_projection_state(self):
        tracker = mock.Mock()
        tracker._absorb_until = 12.5
        tracker._change_since = 11.9
        tracker.absorb_last_t = 11.5
        tracker.absorb_rev = 3
        tracker.page_threshold = 0.012
        fp = io.StringIO()
        app = SimpleNamespace(
            _page_diag_fp=fp, _page_diag_last_img=0.0,
            _page_diag_dir=None, page_tracker=tracker,
            machine=SimpleNamespace(state=main_mod.state.State.S10),
            voice_hint="", voice_hint_t=0.0, onboard_t=0.0,
            card_surf=None, card_shown_t=11.0, card_hidden_t=10.0)
        obs = SimpleNamespace(found=True, page_diff=0.03, page_changed=True,
                              occluded=False, blurry=False, area_m2=0.1,
                              quad=None, warped=None)
        main_mod.App._page_diag(app, obs, 12.0)
        rec = json.loads(fp.getvalue().strip())
        self.assertTrue(rec["in_absorb"])
        self.assertAlmostEqual(rec["absorb_left"], 0.5)
        self.assertEqual(rec["absorb_rev"], 3)
        self.assertAlmostEqual(rec["absorb_age"], 0.5)
        self.assertAlmostEqual(rec["change_age"], 0.1)
        self.assertFalse(rec["hint_visible"])
        self.assertFalse(rec["onboard_visible"])
        self.assertFalse(rec["card"])
        self.assertAlmostEqual(rec["card_age"], 1.0)
        self.assertAlmostEqual(rec["card_hidden_age"], 2.0)
        # 诊断只记状态，不记儿童 ASR 原文或提示文案
        self.assertNotIn("text", rec)
        self.assertNotIn("voice_hint", rec)


class TestLayeredAbsorb(unittest.TestCase):
    """同状态 transition 不得续期吸收窗；卡片开/收才用长窗口。"""

    @staticmethod
    def _stub(tracker):
        return SimpleNamespace(
            page_tracker=tracker, _read_since=None, _lesson_on=False,
            _explore_ready=False, open_question="",
            machine=SimpleNamespace(state=main_mod.state.State.S4),
            video=SimpleNamespace(paused=False), chime=None,
            args=SimpleNamespace(no_audio=True))

    @staticmethod
    def _tr(src, dst, reason):
        return SimpleNamespace(src=src, dst=dst, reason=reason,
                               actions=[], at=0.0)

    def test_same_state_transition_does_not_absorb(self):
        """camera.lost / occlusion.start 这类每帧重复边沿不能续期窗口。"""
        tracker = mock.Mock()
        S = main_mod.state.State
        main_mod.App._handle_actions(
            self._stub(tracker),
            [self._tr(S.S4, S.S4, "camera.lost")], now=1.0)
        tracker.absorb.assert_not_called()

    def test_normal_state_change_uses_short_window(self):
        tracker = mock.Mock()
        S = main_mod.state.State
        main_mod.App._handle_actions(
            self._stub(tracker),
            [self._tr(S.S5, S.S4, "answer.done")], now=1.0)
        tracker.absorb.assert_called_once_with(
            1.0, duration=C.PAGE_ABSORB_LIGHT_S)

    def test_card_transition_uses_long_window(self):
        """识字卡整屏加光仍需覆盖相机晚脉冲（真机 A/B 的 +1.9 s）。"""
        tracker = mock.Mock()
        S = main_mod.state.State
        main_mod.App._handle_actions(
            self._stub(tracker),
            [self._tr(S.S4, S.S10, "lesson.start")], now=1.0)
        tracker.absorb.assert_called_once_with(1.0, duration=C.PAGE_ABSORB_S)


if __name__ == "__main__":
    unittest.main()