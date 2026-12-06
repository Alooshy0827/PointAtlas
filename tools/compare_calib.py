"""棋盘格 vs ArUco 自动标定对比（离线合成场景）。

同一套"真实"相机→画布单应、同一批退化条件（噪声/模糊/低对比/畸变/遮挡/
低分辨率），分别跑两种后端，比较：
  · 角点定位 RMS（相机像素）：检出点 vs 真值投影像素位置
  · 幅面最大误差（mm）：恢复的 H 与真值 H 在幅面内各点的最大偏差
  · 残差（mm）：全部图案点的重投影 RMS（也就是 calib 自检用的量）
  · 成功率：检不出 / 残差超 REPROJ_TOL_MM 即算失败

用法：
    python -m tools.compare_calib
    python -m tools.compare_calib --reps 5 --dump out/calib_cmp
结论用于 README §10 的标定自检数据。
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from app import calib, calib_auto, config as C

CAM_W, CAM_H = C.CAM_W, C.CAM_H
K = (1600.0, 1600.0, CAM_W / 2.0, CAM_H / 2.0)


def true_homography() -> np.ndarray:
    """模拟吊装：画布四角落在相机画面里一条略带透视的四边形上。"""
    quad = np.array([[210.0, 150.0], [1700.0, 90.0],
                     [1760.0, 960.0], [150.0, 1010.0]], dtype=np.float64)
    return calib.solve_homography(quad, calib.projected_corners(0.0))


def camera_view(canvas: np.ndarray, H: np.ndarray) -> np.ndarray:
    M = np.linalg.inv(np.asarray(H, dtype=np.float64))
    return cv2.warpPerspective(canvas, M, (CAM_W, CAM_H))


def add_noise(img: np.ndarray, sigma: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = img.astype(np.int16) + rng.normal(0, sigma, img.shape).astype(np.int16)
    return np.clip(out, 0, 255).astype(np.uint8)


def blur(img: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(img, (5, 5), 1.2)


def low_contrast(img: np.ndarray) -> np.ndarray:
    """投影亮度不足 + 环境光：黑白差被压到 ~35%，整体抬到灰位。"""
    return np.clip(img.astype(np.float32) * 0.35 + 70, 0, 255).astype(np.uint8)


def low_res(img: np.ndarray) -> np.ndarray:
    small = cv2.resize(img, (CAM_W // 2, CAM_H // 2), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (CAM_W, CAM_H), interpolation=cv2.INTER_LINEAR)


def distort(img: np.ndarray, k1: float = -0.15) -> np.ndarray:
    fx, fy, cx, cy = K
    xs, ys = np.meshgrid(np.arange(CAM_W, dtype=np.float32),
                         np.arange(CAM_H, dtype=np.float32))
    x, y = (xs - cx) / fx, (ys - cy) / fy
    scale = 1.0 + k1 * (x * x + y * y)
    mapx = (x * scale * fx + cx).astype(np.float32)
    mapy = (y * scale * fy + cy).astype(np.float32)
    return cv2.remap(img, mapx, mapy, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def occlude(canvas: np.ndarray, method: str) -> np.ndarray:
    """模拟书角/手挡住一块图案：棋盘遮右上 1/4，ArUco 遮掉一个标记。"""
    out = canvas.copy()
    if method == calib_auto.CHECKER:
        cv2.rectangle(out, (int(C.OUT_W / 2), 0), (C.OUT_W, int(C.OUT_H / 3)),
                      (0, 0, 0), -1)
    else:
        quad = calib_auto.aruco_canvas_corners()[C.ARUCO_IDS[3]]
        cv2.rectangle(out, (int(quad[0][0]) - 30, int(quad[0][1]) - 30),
                      (int(quad[2][0]) + 30, int(quad[2][1]) + 30), (0, 0, 0), -1)
    return out


CONDITIONS = [
    ("干净", "clean", lambda img, canvas, method, seed: img),
    ("噪声σ6", "noise", lambda img, canvas, method, seed: add_noise(img, 6.0, seed)),
    ("模糊", "blur", lambda img, canvas, method, seed: blur(img)),
    ("低对比35%", "lowcontrast", lambda img, canvas, method, seed: low_contrast(img)),
    ("径向畸变k1=-0.15", "distort", lambda img, canvas, method, seed: distort(img)),
    ("遮挡", "occlude", lambda img, canvas, method, seed: None),   # 在画布上遮，单独处理
    ("半分辨率", "halfres", lambda img, canvas, method, seed: low_res(img)),
]


def _sample_camera_points() -> np.ndarray:
    return np.array([[300.0, 200.0], [960.0, 200.0], [1620.0, 200.0],
                     [300.0, 540.0], [960.0, 540.0], [1620.0, 540.0],
                     [300.0, 900.0], [960.0, 900.0], [1620.0, 900.0]])


def evaluate(frame, method: str, H_true: np.ndarray) -> dict:
    """跑一次检测+拟合，返回指标；失败只返回 {'ok': False, 'reason': ...}。"""
    t0 = time.perf_counter()
    pair = (calib_auto.detect_checkerboard(frame) if method == calib_auto.CHECKER
            else calib_auto.detect_aruco(frame))
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if pair is None:
        return {"ok": False, "reason": "检不出", "ms": dt_ms}

    src, dst = pair
    cal = calib_auto.calibration_from_correspondences(src, dst)
    if cal is None:
        return {"ok": False, "reason": "拟合失败", "ms": dt_ms}

    true_src = calib.apply_homography(np.linalg.inv(H_true), dst)
    corner_rms = float(np.sqrt(np.mean(np.sum((src - true_src) ** 2, axis=1))))
    pts = _sample_camera_points()
    diff = calib.apply_homography(cal.matrix, pts) - calib.apply_homography(H_true, pts)
    span_mm = float(np.linalg.norm(diff, axis=1).max() / C.PX_PER_M * 1000.0)
    return {"ok": cal.ok(), "reason": "" if cal.ok() else "残差超限",
            "corner_rms": corner_rms, "span_mm": span_mm,
            "res_mm": cal.residual_mm, "n": len(src), "ms": dt_ms}


def main() -> int:
    ap = argparse.ArgumentParser(description="棋盘格 vs ArUco 自动标定对比")
    ap.add_argument("--reps", type=int, default=3, help="噪声类条件重复次数")
    ap.add_argument("--dump", default=None, help="把每张合成图存到该目录")
    a = ap.parse_args()

    H_true = true_homography()
    canvases = {m: calib_auto.render_pattern(m) for m in calib_auto.METHODS}
    dump_dir = Path(a.dump) if a.dump else None
    if dump_dir:
        dump_dir.mkdir(parents=True, exist_ok=True)

    print("| 条件 | 方案 | 成功 | 角点RMS(px) | 幅面最大误差(mm) | 残差(mm) | 点/耗时 |")
    print("|---|---|---|---|---|---|---|")
    summary = {m: {"ok": 0, "total": 0, "span": [], "rms": []} for m in calib_auto.METHODS}

    for name, slug, degrade in CONDITIONS:
        for method in calib_auto.METHODS:
            reps = 1 if name in ("干净", "遮挡", "半分辨率") else a.reps
            results = []
            for r in range(reps):
                if name == "遮挡":
                    canvas = occlude(canvases[method], method)
                    frame = camera_view(canvas, H_true)
                else:
                    frame = degrade(camera_view(canvases[method], H_true),
                                    canvases[method], method, r)
                if dump_dir:
                    ok, buf = cv2.imencode(".png", frame)
                    if ok:
                        buf.tofile(str(dump_dir / f"{slug}_{method}_{r}.png"))
                results.append(evaluate(frame, method, H_true))

            ok = [x for x in results if x["ok"]]
            summary[method]["total"] += 1
            if ok:
                summary[method]["ok"] += 1
                summary[method]["span"].append(max(x["span_mm"] for x in ok))
                summary[method]["rms"].append(max(x["corner_rms"] for x in ok))
                print(f"| {name} | {method} | {len(ok)}/{len(results)} | "
                      f"{np.mean([x['corner_rms'] for x in ok]):.2f} | "
                      f"{max(x['span_mm'] for x in ok):.2f} | "
                      f"{np.mean([x['res_mm'] for x in ok]):.2f} | "
                      f"{int(np.mean([x['n'] for x in ok]))}点/"
                      f"{np.mean([x['ms'] for x in ok]):.0f}ms |")
            else:
                bad = next((x for x in results if "res_mm" in x), results[0])
                detail = (f"{bad['res_mm']:.2f}" if "res_mm" in bad
                          else f"{bad['reason']}")
                print(f"| {name} | {method} | 0/{len(results)} | – | – "
                      f"| {detail} | {bad['ms']:.0f}ms |")

    print()
    for method in calib_auto.METHODS:
        s = summary[method]
        if s["span"]:
            print(f"{method}: 通过 {s['ok']}/{s['total']} 组条件，"
                  f"最差幅面误差 {max(s['span']):.2f} mm，"
                  f"最差角点 RMS {max(s['rms']):.2f} px")
        else:
            print(f"{method}: 全部未通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
