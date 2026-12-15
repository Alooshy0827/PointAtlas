"""有界粒子光场：温暖陪伴的视觉趣味，无游戏机制。

三种发射器：
  converge —— 光点从四周汇向书位（S0 没书时提示"把书放上来"）
  burst    —— 目标处一小簇离子光（S4A 指读引导 / miss 柔和重试提示）
  ambient  —— 缓慢漂浮的微光（S6/S7 待机与探索，阅读态不发射）

设计护栏：
  - 只走 glow.spark 加色贴图，投影只加光，不擦除印刷内容。
  - 同屏粒子数有上界（config.PARTICLE_MAX），帧预算可控。
  - 固定种子随机：仿真/回放可复现。
  - 亮度量化到 0.1 档、半径取整像素：贴图缓存键有界，不撑爆 glow._CACHE。
  - 单一回滚开关 POINTATLAS_PARTICLES=0：Renderer 根本不建粒子场。
"""

from __future__ import annotations

import math
import random

from . import config as C
from . import glow


class _Particle:
    __slots__ = ("x", "y", "vx", "vy", "life", "max_life", "radius",
                 "color", "phase", "drag", "tx", "ty", "seek", "sway")

    def __init__(self, x, y, vx, vy, life, radius, color, phase,
                 drag=0.0, tx=None, ty=None, seek=0.0, sway=0.0):
        self.x, self.y = x, y
        self.vx, self.vy = vx, vy
        self.life = self.max_life = life
        self.radius = radius
        self.color = color
        self.phase = phase
        self.drag = drag
        self.tx, self.ty = tx, ty
        self.seek = seek
        self.sway = sway


class ParticleField:
    def __init__(self, seed: int = 7, max_count: int | None = None):
        self.max = max(8, int(max_count if max_count is not None else C.PARTICLE_MAX))
        self._rng = random.Random(seed)
        self.parts: list[_Particle] = []
        self._acc: dict[str, float] = {}

    # ---------- 发射 ----------

    def _add(self, p: _Particle):
        if len(self.parts) >= self.max:
            self.parts.pop(0)  # 满了挤掉最旧的，保证新提示可见且总数有界
        self.parts.append(p)

    def _budget(self, key: str, rate: float, dt: int | float) -> int:
        acc = self._acc.get(key, 0.0) + rate * dt
        n = int(acc)
        self._acc[key] = acc - n
        return n

    def burst(self, x, y, n=14, speed=90.0, color=C.WARM_WHITE,
              life=(0.45, 1.0), radius=(2.0, 4.5)):
        """目标处一簇径向离子光：提示"看这里/再试试"，柔和不刺眼。"""
        for _ in range(n):
            a = self._rng.uniform(0, 2 * math.pi)
            v = self._rng.uniform(0.35, 1.0) * speed
            self._add(_Particle(
                x, y, math.cos(a) * v, math.sin(a) * v,
                self._rng.uniform(*life), self._rng.uniform(*radius),
                color, self._rng.uniform(0, 2 * math.pi), drag=2.2))

    def sparkle(self, x, y, dt, rate=10.0, color=C.AMBER, spread=46.0):
        """目标周围持续的微光闪烁（S4A 停留引导），像萤火虫绕着指尖。"""
        for _ in range(self._budget("sparkle", rate, dt)):
            a = self._rng.uniform(0, 2 * math.pi)
            r = self._rng.uniform(0.4, 1.0) * spread
            self._add(_Particle(
                x + math.cos(a) * r, y + math.sin(a) * r,
                -math.cos(a) * 14, -math.sin(a) * 14,
                self._rng.uniform(0.4, 0.85), self._rng.uniform(1.5, 3.0),
                color, self._rng.uniform(0, 2 * math.pi), sway=4.0))

    def converge(self, rect, w, h, dt, rate=26.0, color=C.AMBER):
        """从画面四周汇向书位：没书时的"把书放上来"粒子提示。"""
        cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        for _ in range(self._budget("converge", rate, dt)):
            side = self._rng.randrange(4)
            if side == 0:
                x, y = self._rng.uniform(0, w), -12.0
            elif side == 1:
                x, y = w + 12.0, self._rng.uniform(0, h)
            elif side == 2:
                x, y = self._rng.uniform(0, w), h + 12.0
            else:
                x, y = -12.0, self._rng.uniform(0, h)
            self._add(_Particle(
                x, y, 0.0, 0.0, self._rng.uniform(2.6, 4.2),
                self._rng.uniform(2.0, 4.0), color,
                self._rng.uniform(0, 2 * math.pi),
                drag=0.6, tx=cx, ty=cy, seek=220.0, sway=6.0))

    def ambient(self, w, h, dt, rate=14.0, color=C.TEAL):
        """缓慢上浮的微光尘：待机/探索氛围，安静不抢戏。"""
        for _ in range(self._budget("ambient", rate, dt)):
            self._add(_Particle(
                self._rng.uniform(0, w), self._rng.uniform(h * 0.25, h + 10),
                self._rng.uniform(-6, 6), self._rng.uniform(-26, -10),
                self._rng.uniform(3.0, 6.0), self._rng.uniform(1.5, 3.5),
                color, self._rng.uniform(0, 2 * math.pi), sway=10.0))

    # ---------- 推进与绘制 ----------

    def clear(self):
        self.parts.clear()
        self._acc.clear()

    def update(self, dt: float):
        dt = min(0.05, max(0.0, dt))
        if dt <= 0:
            return
        alive = []
        for p in self.parts:
            p.life -= dt
            if p.life <= 0:
                continue
            if p.seek > 0 and p.tx is not None:
                dx, dy = p.tx - p.x, p.ty - p.y
                d = math.hypot(dx, dy)
                if d > 24.0:  # 接近目标就收住，避免堆成一亮团
                    p.vx += dx / d * p.seek * dt
                    p.vy += dy / d * p.seek * dt
                else:
                    p.life = min(p.life, 0.45)  # 到位后柔和谢幕
            if p.drag > 0:
                k = max(0.0, 1.0 - p.drag * dt)
                p.vx *= k
                p.vy *= k
            age = p.max_life - p.life
            if p.sway > 0:
                p.x += math.sin(p.phase + age * 2.2) * p.sway * dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            alive.append(p)
        self.parts = alive

    def draw(self, screen, s, scale):
        """s: 幅面→窗口坐标函数；亮度量化 0.1 档，半径取整，缓存键有界。"""
        for p in self.parts:
            age = p.max_life - p.life
            env = math.sin(math.pi * min(1.0, age / p.max_life))
            tw = 0.8 + 0.2 * math.sin(p.phase + age * 7.0)
            q = round(0.55 * env * tw * 10) / 10
            if q <= 0:
                continue
            r = max(1, int(p.radius * scale))
            glow.spark(screen, s((p.x, p.y)), r, q, p.color)