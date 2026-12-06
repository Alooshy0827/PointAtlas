"""投影端交互教程：步骤推进 + 渲染不崩。"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from app import config as C
from app import renderer as renderer_mod
from app import tutorial as tut_mod


class _Machine:
    def __init__(self):
        from app import state
        self.state = state.State.S0


def _app():
    from app import state
    return SimpleNamespace(
        machine=_Machine(), obs=None, dwell_fired=False,
        dwell_pos_px=None, last_tip=None, last_hand_t=0.0,
        _say_async=lambda text: None,
        tutorial=None,
        state=state.State.S0,
    )


class TestTutorial(unittest.TestCase):
    def test_step_progression(self):
        app = _app()
        t = tut_mod.Tutorial()
        app.tutorial = t
        temp = Path(tempfile.mkdtemp()) / ".done"
        with mock.patch.object(tut_mod, "MARKER", temp):
            t.start(0.0)
            self.assertEqual(t.current.key, "welcome")
            t.update(app, 4.1)
            self.assertEqual(t.current.key, "place")
            from types import SimpleNamespace as NS
            app.obs = NS(found=True)
            t.update(app, 5.0)
            self.assertEqual(t.current.key, "listen")
            from app import state
            app.machine.state = state.State.S3
            t.update(app, 6.0)
            self.assertEqual(t.current.key, "point")
            sig = NS(point_press=True)
            t.update(app, 7.0, sig, [])
            self.assertEqual(t.current.key, "turn")
            tr = NS(reason="page.changed")
            t.update(app, 8.0, None, [tr])
            self.assertEqual(t.current.key, "ask")
            tr2 = NS(reason="answer.done")
            t.update(app, 9.0, None, [tr2])
            self.assertEqual(t.current.key, "done")
            self.assertTrue(t.completed)
            self.assertTrue(temp.exists())

    def test_render_all_steps(self):
        pygame.init()
        screen = pygame.display.set_mode((1280, 720))
        r = renderer_mod.Renderer(screen, (1280, 720), (0, 0, 1280, 720),
                                  1280 / C.OUT_W)
        app = _app()
        t = tut_mod.Tutorial()
        app.tutorial = t
        app.tutorial_render = r
        t.start(0.0)
        for i in range(7):
            t.step = i
            r._draw_tutorial(app, 1.0 + i)
        pygame.quit()


if __name__ == "__main__":
    unittest.main()
