"""离线渲染 UI 动画关键帧，供人工/多模态走查（不打开投影窗口）。

用法：python -m tools.ui_preview
输出：data/reports/ui_preview/*.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config as C, ui_anim
from app import renderer as renderer_mod
from app import state as state_mod
from app import tutorial as tutorial_mod
from types import SimpleNamespace

OUT = ROOT / "data" / "reports" / "ui_preview"
W, H = 1280, 720


def main() -> int:
    pygame.init()
    screen = pygame.display.set_mode((W, H))
    ui = ui_anim.UILayer(W / C.OUT_W, (0, 0))
    OUT.mkdir(parents=True, exist_ok=True)
    # 开机：0.6 / 1.2 / 2.0 秒
    for i, t in enumerate((0.6, 1.2, 2.0), 1):
        screen.fill((20, 16, 12))
        ui.boot(screen, t, 2.4)
        pygame.image.save(screen, str(OUT / f"boot_{i}_{t:.1f}s.png"))
    # 待机：铺一张暖灰“书页”，验证不遮挡内容（rect 用画布坐标）
    book = (C.OUT_W * 0.17, C.OUT_H * 0.17, C.OUT_W * 0.66, C.OUT_H * 0.66)
    bx, by = ui._pt(book[0], book[1])
    bw, bh = int(book[2] * ui.scale), int(book[3] * ui.scale)
    for i, t in enumerate((0.8, 2.1), 1):
        screen.fill((26, 22, 18))
        pygame.draw.rect(screen, (244, 236, 220), (bx, by, bw, bh),
                         border_radius=8)
        pygame.draw.line(screen, (200, 190, 170), (bx + bw // 2, by),
                         (bx + bw // 2, by + bh), 2)
        ui.standby(screen, book, t)
        pygame.image.save(screen, str(OUT / f"standby_{i}_{t:.1f}s.png"))
    # 加载：0.4 / 1.1 秒
    for i, t in enumerate((0.4, 1.1), 1):
        screen.fill((26, 22, 18))
        ui.loading(screen, t, "正在翻开新的一页")
        pygame.image.save(screen, str(OUT / f"loading_{i}_{t:.1f}s.png"))
    # 投影端交互教程：放书 / 指一指 / 提问 / 完成
    r = renderer_mod.Renderer(screen, (W, H), (0, 0, W, H), W / C.OUT_W)
    tut = tutorial_mod.Tutorial()
    app = SimpleNamespace(tutorial=tut, dwell_pos_px=(C.OUT_W * 0.58,
                                                     C.OUT_H * 0.48),
                          machine=SimpleNamespace(state=state_mod.State.S0))
    for step, name in ((1, "place"), (3, "point"), (5, "ask"), (6, "done")):
        screen.fill((26, 22, 18))
        pygame.draw.rect(screen, (244, 236, 220),
                         (int(W * 0.17), int(H * 0.14),
                          int(W * 0.66), int(H * 0.52)), border_radius=8)
        tut.active = True
        tut.step = step
        r._draw_tutorial(app, 1.2)
        pygame.image.save(screen, str(OUT / f"tutorial_{name}.png"))
    pygame.quit()
    print(f"[ui] 关键帧 → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
