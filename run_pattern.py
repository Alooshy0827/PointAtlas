"""把测试图案投到指定显示器。

用法：
    python run_pattern.py --list
    python run_pattern.py --mode grid  --display 1
    python run_pattern.py --mode levels --display 1
    python run_pattern.py --mode ring  --display 1
    python run_pattern.py --mode lines --display 1
按 ESC 或 Q 退出。
"""

import argparse
import math
import sys
import time

import pygame

from app import config as C
from app import display, glow


def _font(size):
    for name in ("microsoftyahei", "simhei", "arial"):
        try:
            f = pygame.font.SysFont(name, size)
            if f:
                return f
        except Exception:
            pass
    return pygame.font.Font(None, size)


def draw_grid(screen, size):
    w, h = size
    px = C.PX_PER_M
    fw, fh = int(C.FRAME_W * px), int(C.FRAME_H * px)
    ox, oy = (w - fw) // 2, (h - fh) // 2
    f = _font(28)

    # 幅面边界：四角短标 + 细边
    pygame.draw.rect(screen, (70, 60, 40), (ox, oy, fw, fh), 1)
    t = 60
    for cx, cy, dx, dy in ((ox, oy, 1, 1), (ox + fw, oy, -1, 1),
                           (ox, oy + fh, 1, -1), (ox + fw, oy + fh, -1, -1)):
        pygame.draw.line(screen, (255, 212, 137), (cx, cy), (cx + dx * t, cy), 3)
        pygame.draw.line(screen, (255, 212, 137), (cx, cy), (cx, cy + dy * t), 3)

    # 10 cm 网格
    for i in range(1, int(C.FRAME_W * 10)):
        x = ox + int(i * 0.1 * px)
        pygame.draw.line(screen, (34, 30, 22), (x, oy), (x, oy + fh), 1)
    for j in range(1, int(C.FRAME_H * 10)):
        y = oy + int(j * 0.1 * px)
        pygame.draw.line(screen, (34, 30, 22), (ox, y), (ox + fw, y), 1)

    # 中心十字
    cx, cy = ox + fw // 2, oy + fh // 2
    pygame.draw.line(screen, (120, 180, 255), (cx - 80, cy), (cx + 80, cy), 2)
    pygame.draw.line(screen, (120, 180, 255), (cx, cy - 80), (cx, cy + 80), 2)

    # 摊开书 42x30 的框
    bw, bh = int(C.BOOK_W * px), int(C.BOOK_H * px)
    bx, by = (w - bw) // 2, (h - bh) // 2
    pygame.draw.rect(screen, (60, 140, 120), (bx, by, bw, bh), 2)
    screen.blit(f.render(f"book {C.BOOK_W*100:.0f}x{C.BOOK_H*100:.0f}cm",
                         True, (110, 200, 180)), (bx + 10, by + 8))

    screen.blit(f.render(f"frame {C.FRAME_W*100:.0f}x{C.FRAME_H*100:.1f}cm  "
                         f"{fw}x{fh}px  {C.PX_PER_M:.0f}px/m",
                         True, (200, 180, 140)), (ox + 10, oy + fh - 44))


def draw_levels(screen, size):
    w, h = size
    f = _font(34)
    names = ["L0", "L1", "L2", "L3", "L4"]
    bh = h // len(names)
    for i, n in enumerate(names):
        v = int(255 * C.LEVELS[n] / C.LEVELS["L4"])
        v = min(255, int(v ** 0.85))
        pygame.draw.rect(screen, (v, int(v * 0.96), int(v * 0.86)),
                         (0, i * bh, w, bh - 2))
        tc = (0, 0, 0) if v > 140 else (200, 200, 200)
        screen.blit(f.render(f"{n}  {C.LEVELS[n]} lx", True, tc),
                    (40, i * bh + bh // 2 - 18))


def draw_lines(screen, size):
    w, h = size
    f = _font(26)
    widths = [2, 4, 6, 8, 10, 14, 20]
    y = 120
    for wd in widths:
        for level, col in (("L2", C.AMBER), ("L3", C.WARM_WHITE)):
            glow.line(screen, (200, y), (w - 200, y), level, col, wd)
            screen.blit(f.render(f"{wd}px {level}", True, (150, 140, 120)), (w - 180, y - 14))
            y += 90
    screen.blit(f.render("line width test @ 1920x1080", True, (180, 170, 150)), (200, 50))


def draw_ring(screen, size, t):
    w, h = size
    cx, cy = w // 2, h // 2
    r = 60 + 20 * math.sin(t * 1.6)
    glow.halo(screen, (cx, cy), int(r * 1.9), "L1", C.AMBER)
    glow.ring(screen, (cx, cy), int(r), "L4", C.WARM_WHITE, max(3, int(r * 0.1)))
    glow.dot(screen, (cx - 260, cy), 22, "L3", C.AMBER)
    glow.dot(screen, (cx + 260, cy), 22, "L2", C.TEAL)
    pts = [(120, h - 200), (w // 2 - 100, h - 320), (w // 2 + 120, h - 260), (w - 120, h - 380)]
    glow.path(screen, pts, "L2", C.AMBER, 6, dash_phase=(t * 160) % 400)


MODES = {"grid": draw_grid, "levels": draw_levels, "lines": draw_lines}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--mode", default="grid", choices=list(MODES) + ["ring"])
    ap.add_argument("--display", type=int, default=1)
    ap.add_argument("--fade", type=int, default=0, help="边缘渐隐宽度(px)")
    a = ap.parse_args()

    if a.list:
        print("显示器：")
        display.print_monitors()
        return 0

    screen, size = display.open_on_monitor(a.display)
    print(f"[pattern] {a.mode} on display {a.display} {size}")

    t0 = time.perf_counter()
    clock = pygame.time.Clock()
    running = True
    while running:
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN and e.key in (pygame.K_ESCAPE, pygame.K_q):
                running = False
        screen.fill((0, 0, 0))
        t = time.perf_counter() - t0
        if a.mode == "ring":
            draw_ring(screen, size, t)
        else:
            MODES[a.mode](screen, size)
        if a.fade:
            glow.fade_edges(screen, a.fade)
        pygame.display.flip()
        clock.tick(60)

    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
