"""视觉层动画离线测试：只验证可绘制、时间轴边界与回滚开关。"""
import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from app import config as C
from app import renderer as renderer_mod
from app import state
from app import ui_anim


class TestUILayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((640, 360))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def test_boot_draws_and_ends(self):
        ui = ui_anim.UILayer(0.5, (0, 0))
        self.screen.fill((0, 0, 0))
        ui.boot(self.screen, 0.0, 2.4)
        ui.boot(self.screen, 1.2, 2.4)
        self.assertTrue(pygame.surfarray.array3d(self.screen).any(),
                        "开机动画中间帧必须可见")
        before = pygame.surfarray.array3d(self.screen).copy()
        ui.boot(self.screen, 3.0, 2.4)       # 结束后不再绘制
        self.assertTrue((pygame.surfarray.array3d(self.screen) == before).all())

    def test_standby_and_loading(self):
        ui = ui_anim.UILayer(0.5, (0, 0))
        for t in (0.0, 0.7, 2.1):
            ui.standby(self.screen, (80, 60, 480, 240), t)
            ui.loading(self.screen, t, "正在翻开新的一页")
        self.assertTrue(C.UI_ANIM)
        self.assertGreater(C.UI_BOOT_S, 0)


class TestBottomSubtitle(unittest.TestCase):
    """底部字幕必须整块落在书页安全区下方，不能再折行盖住书。"""

    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((640, 360))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def _renderer(self):
        r = renderer_mod.Renderer.__new__(renderer_mod.Renderer)
        r.screen = mock.Mock()
        r.scale = 1.0
        r.ox, r.oy = 0, 0
        r._fonts = {}
        r.font = r._get_font(C.FONT_SIZE_HINT)
        return r

    def _draw(self, text):
        r = self._renderer()
        r._bottom_line(text, (255, 255, 255), 255)
        surf, pos = r.screen.blit.call_args.args
        return r, surf, pos

    def test_short_subtitle_sits_below_book(self):
        r, surf, pos = self._draw("新一页准备好了。")
        _bx, by, _bw, bh = r.book_rect()
        self.assertGreater(pos[1], by + bh)
        self.assertLessEqual(pos[1] + surf.get_height(), C.OUT_H - 2)
        self.assertEqual(r.screen.blit.call_count, 1)
        self.assertLessEqual(surf.get_height(),
                             r._get_font(C.FONT_SIZE_HINT).get_linesize())

    def test_long_subtitle_stays_single_line(self):
        r, surf, pos = self._draw("这一页还没准备好，" * 12)
        self.assertEqual(r.screen.blit.call_count, 1)
        self.assertLessEqual(surf.get_height(),
                             r._get_font(C.FONT_SIZE_BODY).get_linesize())
        _bx, by, _bw, bh = r.book_rect()
        self.assertGreater(pos[1], by + bh)


class TestNoPageLoadingAnimation(unittest.TestCase):
    """页请求等待期间不再投影任何"正在找这一页"动画。"""

    def test_pending_request_draws_no_loading_animation(self):
        from types import SimpleNamespace

        r = renderer_mod.Renderer.__new__(renderer_mod.Renderer)
        r.screen = mock.Mock()
        r.scale, r.ox, r.oy = 1.0, 0, 0
        app = SimpleNamespace(pending_since=0.0, occlude_since=None,
                              fail_t=None, calib_drift_mm=None)
        renderer_mod.Renderer._overlay_status(r, app, 5.0)
        r.screen.blit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
