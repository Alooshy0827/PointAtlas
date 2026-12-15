"""统一视觉层：开机、待机、加载中三套动画（温暖纸书风格）。

设计口径：
- 只叠加半透明/加色图元，不覆盖书页印刷内容；文字只落在安全区。
- 全部由时间驱动、无外部素材，POINTATLAS_UI_ANIM=0 时整体关闭。
- 本模块只做绘制，状态/时间由 Renderer 传入，便于离线测试。
"""
from __future__ import annotations

import math

import numpy as np
import pygame

from . import config as C

PAPER = (247, 239, 223)
INK = (58, 46, 34)
AMBER = (255, 212, 137)
AMBER_DEEP = (255, 184, 77)
TEAL = (140, 226, 214)


def _ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def _ease_in_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 0.5 - 0.5 * math.cos(math.pi * x)


def _alpha(surf: pygame.Surface, a: int) -> pygame.Surface:
    surf.set_alpha(max(0, min(255, int(a))))
    return surf


class UILayer:
    """开机 / 待机 / 加载三种叠加层；无状态，可重复绘制。"""

    def __init__(self, scale: float, origin):
        self.scale = max(0.2, float(scale))
        self.ox, self.oy = float(origin[0]), float(origin[1])
        self._fonts: dict[int, pygame.font.Font] = {}
        self._scratch: pygame.Surface | None = None

    def _layer(self, screen) -> pygame.Surface:
        """复用一个全屏透明层，避免每帧/每个图元反复分配（60fps 关键）。"""
        size = screen.get_size()
        if self._scratch is None or self._scratch.get_size() != size:
            self._scratch = pygame.Surface(size, pygame.SRCALPHA)
        self._scratch.fill((0, 0, 0, 0))
        return self._scratch

    # ---------- 基础 ----------
    def _font(self, px: int):
        f = self._fonts.get(px)
        if f is None:
            try:
                f = pygame.font.SysFont("microsoftyahei", max(12, px))
            except Exception:
                f = pygame.font.Font(None, max(12, px + 2))
            self._fonts[px] = f
        return f

    def _pt(self, x: float, y: float):
        return int(self.ox + x * self.scale), int(self.oy + y * self.scale)

    def _radial(self, radius: int, color, strength: float) -> pygame.Surface:
        """低分辨率径向渐变再放大：逐像素算 alpha，避免同心圆叠成实心盘。"""
        n = 64
        yy, xx = np.ogrid[-1:1:n * 1j, -1:1:n * 1j]
        dist = np.sqrt(xx * xx + yy * yy)
        alpha = np.clip(1.0 - dist, 0.0, 1.0) ** 2 * 255.0 * strength
        rgba = np.zeros((n, n, 4), dtype=np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = color
        rgba[..., 3] = alpha.astype(np.uint8)
        surf = pygame.image.frombuffer(rgba.tobytes(), (n, n), "RGBA")
        size = max(2, int(radius * 2 * self.scale))
        return pygame.transform.smoothscale(surf, (size, size))

    @staticmethod
    def _text(screen, font, text, center, color, alpha=255):
        if not text:
            return
        surf = font.render(text, True, color)
        _alpha(surf, alpha)
        screen.blit(surf, (int(center[0] - surf.get_width() / 2),
                           int(center[1] - surf.get_height() / 2)))

    # ---------- 开机 ----------
    def boot(self, screen, t: float, duration: float = 2.4):
        """0–2.4s：光点聚拢 → 书本轮廓展开 → 标题/副标题 → 淡出。"""
        if t < 0 or t > duration:
            return
        # 收尾淡出
        fade = 1.0 if t < duration - 0.45 else max(
            0.0, (duration - t) / 0.45)
        cx, cy = C.OUT_W / 2, C.OUT_H * 0.47
        # 1) 中心暖光（压低亮度，让文字成为主角）
        grow = _ease_out(t / 1.2)
        glow = self._radial(int((50 + 150 * grow)), AMBER, 0.34 * fade)
        gx, gy = self._pt(cx, cy)
        screen.blit(glow, (gx - glow.get_width() // 2,
                           gy - glow.get_height() // 2))
        # 2) 书本两页：从左/右向中间收拢；纸面用普通 alpha，只有描边加光
        p = _ease_out((t - 0.25) / 1.0)
        if p > 0:
            w = 300 * self.scale
            h = 186 * self.scale
            gap = (1.0 - p) * 120 * self.scale
            layer = self._layer(screen)
            for side in (-1, 1):
                x = gx + side * (gap + w * 0.55) - w * 0.5
                rect = pygame.Rect(int(x), int(gy - h * 0.5),
                                   int(w * 0.94), int(h))
                pygame.draw.rect(layer, (*PAPER, int(38 * fade)), rect,
                                 border_radius=max(2, int(6 * self.scale)))
                pygame.draw.rect(layer, (*AMBER, int(165 * fade)), rect,
                                 max(1, int(2 * self.scale)),
                                 border_radius=max(2, int(6 * self.scale)))
            screen.blit(layer, (0, 0))
            # 书脊单独加光，避免整块发白
            spine = pygame.Surface((max(1, int(2 * self.scale)), int(h)),
                                   pygame.SRCALPHA)
            spine.fill((*AMBER_DEEP, int(200 * fade)))
            screen.blit(spine, (gx - 1, int(gy - h / 2)),
                        special_flags=pygame.BLEND_RGB_ADD)
        # 3) 标题与副标题：放在光晕上方/下方，避开书页
        ta = int(255 * fade * _ease_in_out((t - 0.55) / 0.7))
        self._text(screen, self._font(int(56 * self.scale)), "指间万象",
                   (gx, gy - 156 * self.scale), PAPER, ta)
        sa = int(230 * fade * _ease_in_out((t - 1.0) / 0.7))
        self._text(screen, self._font(int(max(24, 28 * self.scale))),
                   "知乎黑客松 S3 · 湾区共创季", (gx, gy + 150 * self.scale),
                   PAPER, sa)

    # ---------- 待机 ----------
    def standby(self, screen, rect, t: float):
        """S0：书位呼吸框 + 缓慢漂浮的萤火，不打扰放书。"""
        x, y, w, h = rect
        breathe = 0.5 + 0.5 * math.sin(2 * math.pi * t / 4.2)
        # 四角短光段（比整框更像纸书页角）
        seg = 34 * self.scale
        alpha = int(70 + 70 * breathe)
        layer = self._layer(screen)
        for sx, sy, dx, dy in ((x, y, 1, 1), (x + w, y, -1, 1),
                               (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
            p1 = self._pt(sx, sy)
            p2 = self._pt(sx + dx * (seg / max(self.scale, 1e-6)), sy)
            p3 = self._pt(sx, sy + dy * (seg / max(self.scale, 1e-6)))
            pygame.draw.line(layer, (*AMBER, alpha), p1, p2,
                             max(1, int(2 * self.scale)))
            pygame.draw.line(layer, (*AMBER, alpha), p1, p3,
                             max(1, int(2 * self.scale)))
        for i in range(7):
            ph = (t * 0.18 + i / 7.0) % 1.0
            fx = x + w * (0.08 + 0.84 * ((i * 0.37) % 1.0)) \
                + 12 * math.sin(t * 0.7 + i)
            fy = y + h * (1.0 - ph) + 10 * math.cos(t * 0.5 + i * 1.7)
            r = int((2.0 + 1.6 * math.sin(t * 2 + i)) * self.scale)
            a = int(90 * (0.4 + 0.6 * math.sin(math.pi * ph)))
            if r <= 0 or a <= 0:
                continue
            pygame.draw.circle(layer, (*TEAL, a), self._pt(fx, fy), r)
        screen.blit(layer, (0, 0), special_flags=pygame.BLEND_RGB_ADD)

    # ---------- 加载中 ----------
    def loading(self, screen, t: float, text: str = "",
                anchor=None):
        """翻页加载：三张纸页依次翻起 + 呼吸文字。"""
        cx, cy = anchor if anchor else (C.OUT_W / 2, C.OUT_H * 0.80)
        gx, gy = self._pt(cx, cy)
        s = self.scale
        layer = self._layer(screen)
        # 底部柔光，保证文字在亮书页上也读得清
        glow = self._radial(int(110 * s), AMBER, 0.18)
        screen.blit(glow, (gx - glow.get_width() // 2,
                           gy - glow.get_height() // 2))
        # 纸张：三页依次向左翻起；只画描边 + 很淡的纸面
        for i in range(3):
            ph = (t * 0.9 + i / 3.0) % 1.0
            lift = math.sin(math.pi * ph)
            w = (62 + 14 * lift) * s
            h = (44 + 8 * lift) * s
            skew = 10 * lift * s
            pts = [(gx - w, gy + h * 0.5 - lift * 12 * s),
                   (gx + w, gy + h * 0.5 - lift * 12 * s - skew),
                   (gx + w, gy - h * 0.5 - lift * 12 * s - skew),
                   (gx - w, gy - h * 0.5 - lift * 12 * s)]
            a = int(30 + 90 * (1 - ph) * lift)
            pygame.draw.polygon(layer, (*PAPER, a), pts, 0)
            pygame.draw.polygon(layer, (*AMBER, int(150 + 70 * lift)), pts,
                                max(1, int(1.5 * s)))
        screen.blit(layer, (0, 0))
        # 文字 + 三点省略（字号按投影可读性，不小于 28px）
        dots = "." * (1 + int(t * 2.5) % 3)
        label = (text or "正在翻开新的一页") + dots
        self._text(screen, self._font(int(max(28, 30 * s))), label,
                   (gx, gy + 58 * s), PAPER,
                   int(190 + 40 * math.sin(t * 3.0)))
