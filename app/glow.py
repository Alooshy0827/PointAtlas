"""加色发光图元。

投影只能加光，所以渲染一律用"预乘 alpha 的加色贴图"（BLEND_RGB_ADD），
不做普通 alpha 混合——那会在暗底上产生"擦除"效果，与投影物理不符。
"""

import math
from collections import OrderedDict

import numpy as np
import pygame

from . import config as C

# 呼吸光点/进度环半径连续变化，贴图缓存必须有上界，否则整场演示内存只增不减
_CACHE: OrderedDict = OrderedDict()
MAX_CACHE = 256


def _premul(size, rgb, intensity, kind, radius, width):
    """生成预乘 RGB 的贴图（alpha 固定 255，靠 RGB 值做加色权重）。"""
    key = (size, rgb, round(intensity, 3), kind, radius, width)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]

    s = size
    y, x = np.mgrid[0:s, 0:s].astype(np.float32)
    cx = cy = (s - 1) / 2.0
    d = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)

    if kind == "glow":
        a = np.clip(1.0 - d / radius, 0.0, 1.0) ** 2.2
    elif kind == "halo":
        a = np.clip(1.0 - d / radius, 0.0, 1.0) ** 3.0
    elif kind == "ring":
        band = np.abs(d - radius) / max(width, 1e-3)
        a = np.clip(1.0 - band, 0.0, 1.0) ** 1.6
    else:
        a = np.zeros_like(d)

    a = a * intensity
    img = np.zeros((s, s, 3), np.uint8)
    for i, v in enumerate(rgb):
        img[..., i] = np.clip(a * v, 0, 255).astype(np.uint8)

    surf = pygame.image.frombuffer(img.tobytes(), (s, s), "RGB")
    try:
        surf = surf.convert()
    except pygame.error:
        pass  # 未初始化显示时保持原格式，仅用于离线测试
    if len(_CACHE) >= MAX_CACHE:
        _CACHE.popitem(last=False)
    _CACHE[key] = surf
    return surf


def _intensity(level):
    """亮度等级 -> 0~1 加色权重。统一走 config，不在此重定义换算。"""
    return C.level_intensity(level)


def halo(screen, center, radius_px, level="L1", color=C.AMBER):
    i = _intensity(level) * 0.55
    if i <= 0:
        return
    spr = _premul(int(radius_px * 2), color, i, "halo", radius_px, 0)
    screen.blit(spr, (center[0] - radius_px, center[1] - radius_px),
                special_flags=pygame.BLEND_RGB_ADD)


def dot(screen, center, radius_px, level="L3", color=C.WARM_WHITE):
    i = _intensity(level)
    if i <= 0:
        return
    spr = _premul(int(radius_px * 2.5), color, i, "glow", radius_px, 0)
    r = int(radius_px * 1.25)
    screen.blit(spr, (center[0] - r, center[1] - r),
                special_flags=pygame.BLEND_RGB_ADD)


def spark(screen, center, radius_px, intensity, color=C.WARM_WHITE):
    """数值亮度的加色光点（粒子系统用）。

    与 dot 的区别：亮度直接给 0~1，不走五级换算——粒子的淡入淡出/闪烁
    是连续量。调用方须把 intensity 量化到 0.1 档，否则贴图缓存会爆。
    """
    if intensity <= 0 or radius_px <= 0:
        return
    i = min(1.0, float(intensity))
    spr = _premul(int(radius_px * 2.5), color, i, "glow", radius_px, 0)
    r = int(radius_px * 1.25)
    screen.blit(spr, (center[0] - r, center[1] - r),
                special_flags=pygame.BLEND_RGB_ADD)


def ring(screen, center, radius_px, level="L4", color=C.WARM_WHITE, width_px=None):
    i = _intensity(level)
    if i <= 0:
        return
    w = width_px if width_px else max(C.MIN_LINE_PX, radius_px * 0.12)
    pad = int(w * 3 + radius_px * 0.25)
    size = int((radius_px + pad) * 2)
    spr = _premul(size, color, i, "ring", radius_px, w)
    screen.blit(spr, (center[0] - size // 2, center[1] - size // 2),
                special_flags=pygame.BLEND_RGB_ADD)


def line(screen, p0, p1, level="L2", color=C.AMBER, width_px=C.REC_LINE_PX):
    """粗线用多段圆点拼，避免 pygame 抗锯齿线与加色冲突。"""
    i = _intensity(level)
    if i <= 0:
        return
    n = max(2, int(math.dist(p0, p1) / max(1, width_px * 0.4)))
    for k in range(n + 1):
        t = k / n
        x = p0[0] + (p1[0] - p0[0]) * t
        y = p0[1] + (p1[1] - p0[1]) * t
        dot(screen, (int(x), int(y)), width_px * 0.5, level, color)


def path(screen, points, level="L2", color=C.AMBER, width_px=C.REC_LINE_PX, dash_phase=0.0):
    """沿折线画流动虚线。dash_phase 随时间推进即可产生流动感。"""
    if len(points) < 2:
        return
    segs = list(zip(points[:-1], points[1:]))
    acc = 0.0
    dash, gap = 26.0, 16.0
    for a, b in segs:
        L = math.dist(a, b)
        if L < 1e-6:
            continue
        steps = int(L)
        for s in range(steps):
            t = s / max(steps, 1)
            dist = acc + L * t + dash_phase
            if (dist % (dash + gap)) > dash:
                continue
            x = a[0] + (b[0] - a[0]) * t
            y = a[1] + (b[1] - a[1]) * t
            dot(screen, (int(x), int(y)), width_px * 0.5, level, color)
        acc += L


def fade_edges(screen, margin_px=64):
    """画面四周向零渐隐，用于消除投影硬边（当灰面板尺寸不精确时）。"""
    w, h = screen.get_size()
    v = np.ones((h, w), np.float32)
    m = max(1, margin_px)
    ramp = np.linspace(0, 1, m, dtype=np.float32)
    v[:m, :] *= ramp[:, None]
    v[-m:, :] *= ramp[::-1, None]
    v[:, :m] *= ramp[None, :]
    v[:, -m:] *= ramp[::-1][None, :]
    arr = pygame.surfarray.pixels3d(screen)
    arr[:] = (arr * v[..., None]).astype(np.uint8)
    del arr
