"""投影安全区实测：全白场测暗角 + 细网格测边缘锐度，给出可读安全矩形。

现场准备：书移开、灰布保留，人别挡光。投影窗口只开十几秒。
原理：用生产标定把相机帧 warp 回投影画布（1920×1080），按 24×14 网格统计
亮度比与锐度比（都以画面中心为 1.0），从中心向外扩出所有达标格子，
得到安全矩形；四周暗角/模糊区仍可承载粒子等特效。

用法：python -m tools.safe_area_probe [--display 1] [--camera 1]
输出：data/diag/safe_area/safe_area.json + 白场/网格/标注图。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np
import pygame

from app import calib, config as C, display
from app._console import harden_stdio
from app.camera import Camera

COLS, ROWS = 24, 14
B_MIN = 0.65          # 亮度不得低于中心的 65%
S_MIN = 0.45          # 锐度不得低于中心的 45%
GRID_STEP = 24        # 细网格间距（画布 px）
OUT = Path("data/diag/safe_area")


def _warp(cal, frame):
    return cv2.warpPerspective(frame, cal.matrix, (C.OUT_W, C.OUT_H),
                               flags=cv2.INTER_LINEAR)


def _capture(cam, pattern, screen, size, frames=6):
    """投一个图案并抓平均帧；DSHOW 有缓冲，先预热再抓，期间持续呈现窗口。"""

    def draw():
        if pattern == "white":
            screen.fill((255, 255, 255))
        elif pattern == "grid":
            screen.fill((0, 0, 0))
            for x in range(0, size[0], GRID_STEP):
                pygame.draw.line(screen, (255, 255, 255), (x, 0), (x, size[1]), 2)
            for y in range(0, size[1], GRID_STEP):
                pygame.draw.line(screen, (255, 255, 255), (0, y), (size[0], y), 2)
        else:
            screen.fill((0, 0, 0))

    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 0.8:      # 预热：让投影与相机都稳定下来
        draw()
        pygame.display.flip()
        pygame.event.pump()
        time.sleep(0.02)
    got = []
    while len(got) < frames + 3 and time.perf_counter() - t0 < 6.0:
        draw()
        pygame.display.flip()
        pygame.event.pump()
        ok, frame, _ = cam.read()
        if not ok or frame is None:
            continue
        got.append(frame)
    if len(got) < 2:
        raise RuntimeError(f"{pattern} 没抓到相机帧")
    use = got[-frames:] if len(got) >= frames else got[-2:]
    return np.mean([f.astype(np.float32) for f in use], axis=0).astype(np.uint8)


def _cell_means(img, valid):
    """img: H×W 单通道 float；valid: 同形 bool。返回 ROWS×COLS 均值与覆盖率。"""
    h, w = img.shape
    ch, cw = h // ROWS, w // COLS
    vals = np.full((ROWS, COLS), np.nan)
    cover = np.zeros((ROWS, COLS))
    for r in range(ROWS):
        for c in range(COLS):
            ys, xs = r * ch, c * cw
            v = valid[ys:ys + ch, xs:xs + cw]
            cover[r, c] = float(v.mean())
            if cover[r, c] >= 0.6:
                vals[r, c] = float(img[ys:ys + ch, xs:xs + cw][v].mean())
    return vals, cover


def _ratios(vals):
    """以中心 1/4 区域的中位数为 1.0。"""
    core = vals[ROWS // 4:ROWS * 3 // 4, COLS // 4:COLS * 3 // 4]
    ref = float(np.nanmedian(core))
    if not np.isfinite(ref) or ref <= 1e-6:
        raise RuntimeError("中心区域没有有效测量，标定或相机覆盖有问题")
    return vals / ref, ref


def _expand(passed):
    """从中心格子向外扩，返回 (top, bottom, left, right) 细胞下标（含端点）。"""
    top = bottom = ROWS // 2
    left = right = COLS // 2
    if not passed[top, left]:
        return None
    moved = True
    while moved:
        moved = False
        if left > 0 and passed[top:bottom + 1, left - 1].all():
            left -= 1
            moved = True
        if right < COLS - 1 and passed[top:bottom + 1, right + 1].all():
            right += 1
            moved = True
        if top > 0 and passed[top - 1, left:right + 1].all():
            top -= 1
            moved = True
        if bottom < ROWS - 1 and passed[bottom + 1, left:right + 1].all():
            bottom += 1
            moved = True
    return top, bottom, left, right


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--display", type=int, default=1)
    ap.add_argument("--camera", type=int, default=1)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    cal = calib.Calibration.load(Path("data/calib.json"))
    if cal is None or not cal.ok():
        print("[safe] 没有可用 data/calib.json")
        return 1
    cam = Camera(prefer=args.camera)
    screen, size = display.open_on_monitor(args.display)
    try:
        white = _capture(cam, "white", screen, size)
        grid = _capture(cam, "grid", screen, size)
        screen.fill((0, 0, 0))
        pygame.display.flip()
    finally:
        pygame.quit()
        cam.release()

    white_c = _warp(cal, white)
    grid_c = _warp(cal, grid)
    valid = _warp(cal, np.full(white.shape[:2], 255, np.uint8)) > 0
    wg = cv2.cvtColor(white_c, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gg = cv2.cvtColor(grid_c, cv2.COLOR_BGR2GRAY)
    sharp = np.abs(cv2.Laplacian(gg, cv2.CV_32F))
    cv2.imwrite(str(OUT / "white_canvas.png"), white_c)
    cv2.imwrite(str(OUT / "grid_canvas.png"), grid_c)
    cv2.imwrite(str(OUT / "white_cam.png"), white)
    cv2.imwrite(str(OUT / "grid_cam.png"), grid)

    bvals, cover = _cell_means(wg, valid)
    svals, _ = _cell_means(sharp, valid)
    br, bref = _ratios(bvals)
    sr, sref = _ratios(svals)
    passed = (br >= B_MIN) & (sr >= S_MIN)
    rect = _expand(np.nan_to_num(passed, nan=False))
    if rect is None:
        print("[safe] 中心格子都不达标，无法给出安全区")
        return 1
    top, bottom, left, right = rect
    ch, cw = C.OUT_H // ROWS, C.OUT_W // COLS
    x, y = left * cw, top * ch
    w, h = (right - left + 1) * cw, (bottom - top + 1) * ch

    annotated = white_c.copy()
    for r in range(ROWS):
        for c in range(COLS):
            if not passed[r, c] or not np.isfinite(br[r, c]):
                cv2.rectangle(annotated, (c * cw, r * ch),
                              ((c + 1) * cw - 2, (r + 1) * ch - 2),
                              (0, 0, 90), -1)
    cv2.rectangle(annotated, (x, y), (x + w, y + h), (80, 255, 80), 4)
    cv2.imwrite(str(OUT / "annotated.png"), annotated)

    rep = {
        "brightness_ref_center": round(bref, 2),
        "sharpness_ref_center": round(float(sref), 3),
        "thresholds": {"brightness": B_MIN, "sharpness": S_MIN},
        "coverage_min": round(float(cover.min()), 3),
        "safe_rect_px": [int(x), int(y), int(w), int(h)],
        "insets_fraction": {
            "left": round(x / C.OUT_W, 4),
            "right": round((C.OUT_W - x - w) / C.OUT_W, 4),
            "top": round(y / C.OUT_H, 4),
            "bottom": round((C.OUT_H - y - h) / C.OUT_H, 4),
        },
        "brightness_ratio": np.round(br, 3).tolist(),
        "sharpness_ratio": np.round(sr, 3).tolist(),
    }
    (OUT / "safe_area.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[safe] 安全矩形(px):", rep["safe_rect_px"])
    print("[safe] 四边留白比例:", json.dumps(rep["insets_fraction"]))
    print("[safe] 中心亮度", round(bref, 1), "四角亮度比",
          [round(float(br[r, c]), 2) for r, c in
           ((0, 0), (0, COLS - 1), (ROWS - 1, 0), (ROWS - 1, COLS - 1))])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
