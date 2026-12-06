"""深度探针：清晰度时间稳定性（定焦 vs 开机瞬态 vs 对焦 hunting）。

回答真机问题：当前帧发软，是"瞬时"的（打开相机后对焦/曝光在重置，等几十毫秒
就清楚）还是"持续"的（定焦没对上距离，等多久都软）？

三段：
  A. 开机瞬态：打开相机立刻抓一帧（重置态），量 lapvar。
  B. 连拍 burst：warmup 后固定间隔抓 N 帧，看清晰度随时间"爬升（仍在稳定）"
     还是"平（已稳定/定焦）"。
  C. 模糊重试（用户指定）：重新打开相机复现瞬态，抓一帧若模糊则等 --wait-ms
     再抓，重复 --tries 次，记录 lapvar 是否爬升变清晰。

只读相机，不改 page/state 判定。结果写 data/diag/。
用法：
    python -m tools.deep_focus
    python -m tools.deep_focus --camera 1 --wait-ms 80 --tries 10
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

from app import config as C
from app import camera as cam
from app import page
from app._console import harden_stdio


def _tenengrad(gray: np.ndarray) -> float:
    gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    return float(np.mean(gx * gx + gy * gy))


def _metrics(frame: np.ndarray) -> dict:
    work = frame if frame.shape[1] == C.CAM_W else cv2.resize(
        frame, (C.CAM_W, C.CAM_H), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    return {"lapvar": round(page.blur_score(work), 2),
            "tenengrad": round(_tenengrad(gray), 1)}


def _open(idx):
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None
    cam._configure(cap, C.CAM_CAPTURE_W, C.CAM_CAPTURE_H,
                   C.CAM_CAPTURE_FPS, C.CAM_FOURCC)
    return cap


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", type=int, default=1)
    ap.add_argument("--burst", type=int, default=24)
    ap.add_argument("--burst-ms", type=int, default=40)
    ap.add_argument("--wait-ms", type=int, default=60)
    ap.add_argument("--tries", type=int, default=10)
    ap.add_argument("--out", default="data/diag")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    cap = _open(a.camera)
    if cap is None:
        print(f"相机{a.camera}打不开")
        return 1
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"[focus] 相机{a.camera} {w}x{h}；app 模糊门限 lapvar<{C.BLUR_LAPVAR_MIN}")

    def grab(c):
        ok, f = c.read()
        return f if ok and f is not None else None

    # A. 开机瞬态：立刻抓（重置态）
    f0 = grab(cap)
    m0 = _metrics(f0) if f0 is not None else {"lapvar": 0, "tenengrad": 0}
    if f0 is not None:
        page.save_image(f0, out / "focus_postopen.png")
    print(f"==== A. 开机瞬态：打开立刻抓 lapvar={m0['lapvar']} ====")

    # B. warmup 后连拍，看是否已稳定
    for _ in range(5):
        grab(cap)
    print(f"==== B. 连拍 {a.burst} 帧 @ {a.burst_ms}ms（warmup 后）====")
    series = []
    last = None
    for i in range(a.burst):
        f = grab(cap)
        if f is None:
            continue
        m = _metrics(f)
        m["t_ms"] = i * a.burst_ms
        series.append(m)
        last = f
        time.sleep(a.burst_ms / 1000.0)
    laps = [s["lapvar"] for s in series]
    n = len(laps)
    head = float(np.mean(laps[: n // 3])) if n else 0.0
    tail = float(np.mean(laps[-(n // 3):])) if n else 0.0
    trend = (tail - head) / max(head, 1e-6)
    settled = float(np.mean(laps)) if n else 0.0
    print("  lapvar 序列:", " ".join(f"{v:.0f}" for v in laps))
    print(f"  前1/3={head:.1f} 后1/3={tail:.1f} 变化={trend*100:+.0f}% 稳定均值={settled:.1f}")
    if last is not None:
        page.save_image(last, out / "focus_last.png")
    cap.release()

    # C. 重新打开复现瞬态，跑"模糊→等→重抓"重试
    print(f"==== C. 重开相机复现瞬态，模糊则等 {a.wait_ms}ms 重抓（最多{a.tries}次）====")
    cap = _open(a.camera)
    retries = []
    cleared_at = None
    if cap is not None:
        for k in range(a.tries):
            f = grab(cap)
            if f is None:
                break
            m = _metrics(f)
            blurry = m["lapvar"] < C.BLUR_LAPVAR_MIN
            retries.append({"try": k, "t_ms": k * a.wait_ms, **m, "blurry": blurry})
            print(f"  第{k+1}次 t={k*a.wait_ms}ms lapvar={m['lapvar']:.1f} "
                  f"{'模糊' if blurry else '清晰'}")
            if k == 0:
                page.save_image(f, out / "focus_retry_first.png")
            if not blurry:
                cleared_at = k
                page.save_image(f, out / "focus_cleared.png")
                break
            time.sleep(a.wait_ms / 1000.0)
        cap.release()

    # 判读
    settle_gain = (settled - m0["lapvar"]) / max(m0["lapvar"], 1e-6)
    if trend > 0.25:
        verdict = "仍在爬升：对焦/曝光还没稳定，继续等再抓"
        kind = "settling"
    elif settle_gain > 0.25 or (cleared_at is not None and retries and retries[0]["blurry"]):
        verdict = (f"开机瞬态：打开后从 {m0['lapvar']:.0f} 升到 {settled:.0f}"
                   f"（+{settle_gain*100:.0f}%）并稳定；定焦、稳定后清晰。"
                   f"你的'模糊→等→重抓'成立；app 连续读帧自然避开瞬态。")
        kind = "postopen_transient"
    else:
        verdict = (f"持续：清晰度不随时间变（稳定均值 {settled:.0f}），定焦固有清晰度；"
                   f"等待无效，应接受软帧（OCR 鲁棒）或调物理焦距/距离")
        kind = "persistent"
    print(f"[focus] 判读：{verdict}")
    report = {"camera": a.camera, "gate": C.BLUR_LAPVAR_MIN,
              "postopen": m0, "burst": series, "head": head, "tail": tail,
              "trend": trend, "settled": settled, "settle_gain": settle_gain,
              "retries": retries, "cleared_at": cleared_at,
              "kind": kind, "verdict": verdict}
    p = out / "deep_focus.json"
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[focus] 报告 -> {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())