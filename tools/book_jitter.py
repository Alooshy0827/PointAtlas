"""离线分析 book_trace.json 的四角抖动，并试算时域稳定滤波效果。

不采集、不发声，纯读轨迹。用于设计 PageTracker 四角稳定参数，
以及修复前后对比（早上汇总报告引用这里的数字）。

用法：python -m tools.book_jitter [--trace data/diag/book_test/book_trace.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from app.page import order_quad, camera_to_page, PageTracker
from app import config as C


def load_quads(path: Path, ordered: bool = False):
    trace = json.loads(path.read_text(encoding="utf-8"))
    qs, ts = [], []
    for rec in trace:
        if rec.get("found") and rec.get("quad"):
            q = np.asarray(rec["quad"], dtype=np.float64).reshape(4, 2)
            if ordered:
                q = np.asarray(order_quad(q), dtype=np.float64)
            qs.append(q)
            ts.append(float(rec["t"]))
    return np.stack(qs), np.asarray(ts)


def jitter_stats(q: np.ndarray, label: str):
    d = np.linalg.norm(np.diff(q, axis=0), axis=2)  # (T-1, 4)
    per_frame_max = d.max(axis=1)
    print(f"[{label}] corner step px mean={d.mean():.2f} "
          f"p50={np.percentile(d,50):.2f} p95={np.percentile(d,95):.2f} "
          f"max={d.max():.2f}")
    print(f"[{label}] per-frame max corner p50={np.percentile(per_frame_max,50):.2f} "
          f"p95={np.percentile(per_frame_max,95):.2f} "
          f">50px={int((per_frame_max>50).sum())}/{len(per_frame_max)} "
          f">100px={int((per_frame_max>100).sum())}")
    return d


def ema_stabilize(q: np.ndarray, alpha: float, outlier_px: float):
    """EMA + 离群保持：角位移超 outlier_px 的帧视为误检，沿用上一平滑值。

    返回 (平滑后的四角序列, 被拒绝的离群帧数)。
    """
    out = np.empty_like(q)
    out[0] = q[0]
    rejected = 0
    for t in range(1, len(q)):
        step = np.linalg.norm(q[t] - out[t - 1], axis=1).max()
        if step > outlier_px:
            out[t] = out[t - 1]
            rejected += 1
        else:
            out[t] = alpha * q[t] + (1 - alpha) * out[t - 1]
    return out, rejected


def hit_test_analysis(q_raw: np.ndarray):
    """同一份原始四角，对比"逐帧原始"与"生产稳定器"对指读命中的影响。

    指尖固定在书中心，锚点也设在中心 uv。命中半径取生产值
    POINT_HIT_RADIUS_MM。统计 uv 抖动与命中率：原始四角抖动会让指住的字
    忽进忽出（命中率 <100%），稳定后应几乎全程命中。
    """
    pt = PageTracker(diff_threshold=0.02)
    stab = np.stack([pt._stabilize_quad(q, (1080, 1920)) for q in q_raw])
    tip = q_raw.mean(axis=0).mean(axis=0)          # 书中心（相机像素）
    ru = C.POINT_HIT_RADIUS_MM / (C.BOOK_W * 1000.0)
    rv = C.POINT_HIT_RADIUS_MM / (C.BOOK_H * 1000.0)

    def uv_series(quads):
        return np.stack([camera_to_page(q, [tip])[0] for q in quads])

    for label, quads in (("raw", q_raw), ("stabilized", stab)):
        uv = uv_series(quads)
        center = uv.mean(axis=0)
        hit = (np.abs(uv[:, 0] - center[0]) <= ru) & (np.abs(uv[:, 1] - center[1]) <= rv)
        dev = np.linalg.norm(uv - center, axis=1)
        print(f"[hit:{label}] uv std x={uv[:,0].std():.4f} y={uv[:,1].std():.4f} "
              f"dev p95={np.percentile(dev,95):.4f} max={dev.max():.4f} "
              f"hit-rate={hit.mean():.1%} (radius u={ru:.3f} v={rv:.3f})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", default="data/diag/book_test/book_trace.json")
    args = ap.parse_args()
    q_raw, ts = load_quads(Path(args.trace), ordered=False)
    q, _ = load_quads(Path(args.trace), ordered=True)
    print(f"[load] {len(q)} frames, {ts[-1]-ts[0]:.1f}s, "
          f"{len(q)/max(ts[-1]-ts[0],1e-6):.1f}Hz")
    jitter_stats(q_raw, "raw-unordered")
    jitter_stats(q, "ordered")

    centers = q.mean(axis=1)
    cstep = np.linalg.norm(np.diff(centers, axis=0), axis=1)
    print(f"[center] step px mean={cstep.mean():.2f} "
          f"p95={np.percentile(cstep,95):.2f} max={cstep.max():.2f}")
    span = centers.max(axis=0) - centers.min(axis=0)
    print(f"[center] full drift range px x={span[0]:.1f} y={span[1]:.1f}")

    print("[sweep] on ORDERED quads: alpha / outlier_px -> jitter / rejected")
    for alpha in (0.2, 0.3, 0.4, 0.5):
        for outlier in (40.0, 60.0, 90.0):
            sm, rej = ema_stabilize(q, alpha, outlier)
            d = np.linalg.norm(np.diff(sm, axis=0), axis=2)
            print(f"  a={alpha:.1f} out={outlier:.0f} -> "
                  f"mean={d.mean():.2f} p95={np.percentile(d,95):.2f} "
                  f"max={d.max():.2f} rej={rej}")

    hit_test_analysis(q_raw)


if __name__ == "__main__":
    main()