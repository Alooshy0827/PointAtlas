"""真机标定自测：投影标定图案 -> 相机抓帧 -> 求单应 + 真实残差。

接管投影仪（默认 display 2）投 calib_auto.render_pattern 的棋盘格/ArUco，
用每台活相机抓帧，detect + auto_calibrate(fallback=False) 给出**不回落手动
四点**的诚实残差。结果只写 data/diag/，不碰生产 calib.json。

若相机能检出图案，同时证明该 display 就是相机看到的投影面。
ESC 不需要：跑完自动 pygame.quit 恢复投影。

用法：
    python -m tools.hw_calib_probe                 # display 2, 相机 0,1
    python -m tools.hw_calib_probe --display 2 --indices 0,1
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np
import pygame

from app import calib, calib_auto, config as C
from app import camera as cam
from app import display, page
from app._console import harden_stdio


def _capture(idx: int, settle: float = 1.0, n: int = 8):
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None, None
    cam._configure(cap, C.CAM_CAPTURE_W, C.CAM_CAPTURE_H,
                   C.CAM_CAPTURE_FPS, C.CAM_FOURCC)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    time.sleep(settle)
    frame = None
    for _ in range(n):
        ok, f = cap.read()
        if ok and f is not None:
            frame = f
        pygame.event.pump()
    cap.release()
    # 与 Camera.read 一致：标定必须在生产工作帧坐标系里做。4K 相机若保留
    # 原始尺寸，H 会落在 3840x2160 坐标系，运行时 1920x1080 帧全部错位。
    if frame is not None and (frame.shape[1] != C.CAM_W or frame.shape[0] != C.CAM_H):
        frame = cv2.resize(frame, (C.CAM_W, C.CAM_H),
                           interpolation=cv2.INTER_AREA)
    return frame, (w, h)


def _show(screen, size, canvas):
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    surf = pygame.surfarray.make_surface(rgb.transpose(1, 0, 2))
    if surf.get_size() != tuple(size):
        surf = pygame.transform.scale(surf, tuple(size))
    screen.blit(surf, (0, 0))
    pygame.display.flip()
    pygame.event.pump()


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--display", type=int, default=2)
    ap.add_argument("--indices", default="0,1")
    ap.add_argument("--out", default="data/diag")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    indices = [int(x) for x in a.indices.split(",") if x.strip()]

    screen, size = display.open_on_monitor(a.display)
    print(f"[calib_probe] 投影 display {a.display} {size}；相机 {indices}")
    best = None
    try:
        for method in (calib_auto.CHECKER, calib_auto.ARUCO):
            canvas = calib_auto.render_pattern(method)
            _show(screen, size, canvas)
            for idx in indices:
                frame, meta = _capture(idx)
                if frame is None:
                    print(f"{method} idx{idx}: 相机打不开")
                    continue
                w, h = meta
                png = out / f"calib_{method}_cam{idx}.png"
                page.save_image(frame, png)
                pair = (calib_auto.detect_checkerboard(frame)
                        if method == calib_auto.CHECKER
                        else calib_auto.detect_aruco(frame))
                if pair is None:
                    print(f"{method} idx{idx} ({w}x{h}): 未检出图案 -> {png}")
                    continue
                cal = calib_auto.auto_calibrate(frame, method, fallback=False)
                if cal is None:
                    print(f"{method} idx{idx}: 检出但求解失败 -> {png}")
                    continue
                tag = "OK" if cal.ok() else "超差"
                print(f"{method} idx{idx} ({w}x{h}): {len(pair[0])} 点 "
                      f"残差 {cal.residual_px:.2f}px = {cal.residual_mm:.2f}mm "
                      f"[{tag}, 上限 {C.REPROJ_TOL_MM}mm] -> {png}")
                if cal.ok() and (best is None
                                 or cal.residual_mm < best[1].residual_mm):
                    best = (f"{method}_cam{idx}", cal)
    finally:
        pygame.quit()

    if best is not None:
        p = out / "calib_probe.json"
        best[1].save(p)
        print(f"[calib_probe] 最佳 {best[0]} 残差 {best[1].residual_mm:.2f}mm "
              f"-> {p}（未写生产 calib.json）")
    else:
        print("[calib_probe] 无合格标定：检查 display 是否为相机所见投影面、"
              "图案是否完整入视场、光照/反光")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())