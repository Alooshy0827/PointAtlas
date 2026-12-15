"""粒子光场回归：有界/确定/加色/阅读态不打扰。

覆盖 app/particles.py 与 Renderer._draw_particles 的状态门控：
S0 汇聚放书提示、S4A 离子引导、miss 柔和重试、S6/S7 氛围、
S3/S5/S10 清场、视频播放不叠加、POINTATLAS_PARTICLES=0 完全旁路。
"""
import math
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import numpy as np
import pygame

from app import config as C
from app import glow, main as main_mod, particles, state


def _field(max_count=140):
    return particles.ParticleField(seed=7, max_count=max_count)


class TestParticleField(unittest.TestCase):
    def test_cap_enforced(self):
        f = _field(max_count=40)
        f.burst(100, 100, n=500)
        self.assertLessEqual(len(f.parts), 40)

    def test_deterministic_same_seed(self):
        def run():
            f = _field()
            f.burst(200, 200, n=20)
            f.ambient(1920, 1080, dt=0.5, rate=30)
            for _ in range(30):
                f.update(1 / 60)
            return [(round(p.x, 6), round(p.y, 6)) for p in f.parts]
        self.assertEqual(run(), run())

    def test_dead_particles_culled(self):
        f = _field()
        f.burst(100, 100, n=12, life=(0.2, 0.3))
        for _ in range(60):
            f.update(1 / 60)
        self.assertEqual(len(f.parts), 0)

    def test_converge_moves_toward_book(self):
        f = _field()
        rect = (760, 340, 400, 300)
        cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        f.converge(rect, 1920, 1080, dt=1.0, rate=30)
        d0 = min(math.hypot(p.x - cx, p.y - cy) for p in f.parts)
        # 到位的粒子会柔和谢幕，所以看"最近的那颗"是否真的汇到书位
        best = d0
        for _ in range(300):
            f.update(1 / 60)
            if f.parts:
                best = min(best, min(math.hypot(p.x - cx, p.y - cy)
                                     for p in f.parts))
        self.assertLess(best, 80.0)
        self.assertLess(best, d0 * 0.2)

    def test_update_clamps_big_dt(self):
        f = _field()
        f.burst(100, 100, n=5, speed=100)
        x0 = f.parts[0].x
        f.update(10.0)  # 卡帧恢复不能瞬移
        self.assertLess(abs(f.parts[0].x - x0), 100 * 0.05 + 1)

    def test_draw_intensity_quantized_and_bounded(self):
        f = _field()
        f.burst(100, 100, n=30)
        f.ambient(400, 300, dt=1.0, rate=40)
        seen = []
        screen = pygame.Surface((400, 300))
        with mock.patch.object(glow, "spark",
                               side_effect=lambda *a, **k: seen.append(a[3])):
            for _ in range(90):
                f.update(1 / 60)
                f.draw(screen, lambda p: (int(p[0]), int(p[1])), 1.0)
        self.assertTrue(seen)
        for i in seen:
            self.assertGreater(i, 0)
            self.assertLessEqual(i, 0.6)
            self.assertAlmostEqual(i * 10, round(i * 10), places=6)

    def test_draw_only_adds_light(self):
        f = _field()
        f.burst(100, 100, n=24)
        f.update(0.2)
        screen = pygame.Surface((200, 200))
        screen.fill((40, 30, 20))
        before = pygame.surfarray.array3d(screen).copy()
        f.draw(screen, lambda p: (int(p[0]), int(p[1])), 1.0)
        after = pygame.surfarray.array3d(screen)
        self.assertTrue(np.all(after >= before))
        self.assertTrue(np.any(after > before))

    def test_clear(self):
        f = _field()
        f.burst(100, 100, n=10)
        f.clear()
        self.assertEqual(len(f.parts), 0)


class TestSpark(unittest.TestCase):
    def test_zero_intensity_noop(self):
        screen = pygame.Surface((60, 60))
        before = pygame.surfarray.array3d(screen).copy()
        glow.spark(screen, (30, 30), 5, 0.0)
        glow.spark(screen, (30, 30), 0, 0.5)
        self.assertTrue(np.array_equal(pygame.surfarray.array3d(screen), before))

    def test_additive_on_nonblack(self):
        screen = pygame.Surface((60, 60))
        screen.fill((90, 80, 70))
        before = pygame.surfarray.array3d(screen).copy()
        glow.spark(screen, (30, 30), 6, 0.5, C.AMBER)
        after = pygame.surfarray.array3d(screen)
        self.assertTrue(np.all(after >= before))
        self.assertTrue(np.any(after > before))


def _renderer():
    pygame.font.init()
    screen = pygame.Surface((C.OUT_W, C.OUT_H))
    return main_mod.Renderer(screen, (C.OUT_W, C.OUT_H),
                             (0, 0, C.OUT_W, C.OUT_H), 1.0)


def _app(st, anchor=False):
    return SimpleNamespace(
        machine=SimpleNamespace(state=st),
        anchor=anchor, anchor_uv=(0.5, 0.5) if anchor else None,
        obs=None, calib=None)


class TestRendererGating(unittest.TestCase):
    def test_s0_emits_converge(self):
        r = _renderer()
        app = _app(state.State.S0)
        for i in range(30):
            r._draw_particles(app, state.State.S0, 1 / 60, False)
        self.assertGreater(len(r.particles.parts), 0)

    def test_reading_states_no_emission_and_clear(self):
        r = _renderer()
        app = _app(state.State.S0)
        for _ in range(20):
            r._draw_particles(app, state.State.S0, 1 / 60, False)
        self.assertGreater(len(r.particles.parts), 0)
        for st in (state.State.S3, state.State.S5, state.State.S10):
            r._draw_particles(app, st, 1 / 60, False)
            self.assertEqual(len(r.particles.parts), 0)
            for _ in range(30):
                r._draw_particles(app, st, 1 / 60, False)
            self.assertEqual(len(r.particles.parts), 0)

    def test_s4_anchor_burst_and_sparkle(self):
        r = _renderer()
        app = _app(state.State.S4A, anchor=True)
        r._draw_particles(app, state.State.S4, 1 / 60, False)  # 前一态
        r._draw_particles(app, state.State.S4A, 1 / 60, False)
        n_burst = len(r.particles.parts)
        self.assertGreaterEqual(n_burst, 10)
        for _ in range(30):
            r._draw_particles(app, state.State.S4A, 1 / 60, False)
        self.assertGreater(len(r.particles.parts), 0)

    def test_miss_soft_burst(self):
        r = _renderer()
        app = _app(state.State.S4A, anchor=True)
        r._draw_particles(app, state.State.S4A, 1 / 60, False)
        r.particles.clear()
        r._draw_particles(app, state.State.S4, 1 / 60, False)  # S4A→S4 = miss
        self.assertGreater(len(r.particles.parts), 0)
        self.assertTrue(all(p.color == C.TEAL for p in r.particles.parts))

    def test_s7_video_no_particles(self):
        r = _renderer()
        app = _app(state.State.S7)
        for _ in range(60):
            r._draw_particles(app, state.State.S7, 1 / 60, True)
        self.assertEqual(len(r.particles.parts), 0)

    def test_s6_s7_ambient(self):
        r = _renderer()
        for st in (state.State.S6, state.State.S7):
            r.particles.clear()
            app = _app(st)
            for _ in range(60):
                r._draw_particles(app, st, 1 / 60, False)
            self.assertGreater(len(r.particles.parts), 0)

    def test_rollback_switch_disables(self):
        with mock.patch.object(C, "PARTICLES_ENABLED", False):
            r = _renderer()
        self.assertIsNone(r.particles)
        app = _app(state.State.S0)
        r._draw_particles(app, state.State.S0, 1 / 60, False)  # 不崩即旁路


if __name__ == "__main__":
    unittest.main()