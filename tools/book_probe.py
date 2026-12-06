"""书页检测稳定性探针（无需交互，书静置桌面即可，夜间可跑）。

采集 --secs 秒，统计：书检出率、area_ratio 抖动、四角逐帧抖动、page_diff
噪声底、page_changed 误触发（静置书应为 0）、遮挡/模糊比例。落逐帧轨迹与
若干矫正页图到 data/diag/book_test/，供离线分析与早上审阅。不播放提示音。

用法：python -m tools.book_probe [--secs 25] [--camera 1]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from app import config as C
from app import page
from app.camera import Camera
from app._console import harden_stdio


def main():
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=25.0)
    ap.add_argument("--camera", type=int, default=1)
    args = ap.parse_args()

    cam = Camera(prefer=args.camera)
    pt = page.PageTracker()
    print(f"[cfg] BOOK_MIN_AREA_M2={C.BOOK_MIN_AREA_M2} "
          f"adaptive={C.PAGE_DIFF_ADAPTIVE} T_QUAD_HOLD={C.T_QUAD_HOLD} "
          f"T_PAGE_STABLE={C.T_PAGE_STABLE}ms")
    out = Path("data/diag/book_test")
    out.mkdir(parents=True, exist_ok=True)

    n = n_found = n_occ = n_blur = n_changed = 0
    areas = []
    diffs = []
    quads = []
    trace = []
    saved = 0
    t0 = time.perf_counter()
    last_print = 0.0
    while time.perf_counter() - t0 < args.secs:
        now = time.perf_counter()
        ok, frame, _ = cam.read()
        if not ok or frame is None:
            continue
        n += 1
        obs = pt.update(frame, now)
        found = bool(obs.found)
        n_found += int(found)
        n_occ += int(bool(obs.occluded))
        n_blur += int(bool(obs.blurry))
        n_changed += int(bool(obs.page_changed))
        rec = {"t": now - t0, "found": found, "occ": bool(obs.occluded),
               "blur": bool(obs.blurry), "changed": bool(obs.page_changed),
               "area": float(obs.area_ratio), "diff": obs.page_diff}
        if found and obs.quad is not None:
            areas.append(float(obs.area_ratio))
            quads.append(np.asarray(obs.quad, dtype=np.float64).reshape(4, 2))
            rec["quad"] = np.asarray(obs.quad).reshape(4, 2).tolist()
            if obs.warped is not None and saved < 4 and n % 40 == 0:
                import cv2
                cv2.imwrite(str(out / f"warped_{saved}.png"), obs.warped)
                saved += 1
        if obs.page_diff is not None:
            diffs.append(float(obs.page_diff))
        trace.append(rec)
        if now - last_print >= 2.0:
            last_print = now
            thr = pt.page_threshold
            print(f"[book] found={int(found)} area={obs.area_ratio:.3f} "
                  f"diff={obs.page_diff if obs.page_diff is None else round(obs.page_diff,4)} "
                  f"thr={thr if thr is None else round(thr,4)} "
                  f"occ={int(bool(obs.occluded))} blur={int(bool(obs.blurry))} "
                  f"changed={int(bool(obs.page_changed))}")

    print(f"[sum] frames={n} 书检出={n_found}({n_found/max(n,1):.0%}) "
          f"遮挡={n_occ} 模糊={n_blur} 翻页触发={n_changed}")
    if areas:
        a = np.array(areas)
        print(f"[sum] area_ratio mean={a.mean():.3f} std={a.std():.4f} "
              f"min={a.min():.3f} max={a.max():.3f}")
    if len(quads) >= 2:
        q = np.stack(quads)
        jitter = np.linalg.norm(np.diff(q, axis=0), axis=2)
        print(f"[sum] 四角逐帧抖动px mean={jitter.mean():.2f} "
              f"p95={np.percentile(jitter,95):.2f} max={jitter.max():.2f}")
    if diffs:
        d = np.array(diffs)
        print(f"[sum] page_diff mean={d.mean():.4f} p95={np.percentile(d,95):.4f} "
              f"max={d.max():.4f}")
    print(f"[sum] 静置书翻页触发应=0；>0 即误判翻页。四角抖动大→指读映射漂移。")
    (out / "book_trace.json").write_text(json.dumps(trace), encoding="utf-8")
    print(f"[rec] 轨迹 {len(trace)} 帧 + {saved} 张矫正页 -> {out}")


if __name__ == "__main__":
    main()