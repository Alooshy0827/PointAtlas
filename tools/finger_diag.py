"""测试 B 诊断：打印肤色面积比 + ONNX 原始置信度，定位手检测失败根因。

用法：python -m tools.finger_diag [--secs 8] [--camera 1]
指住书上的词。打印每帧：肤色最大连通域/画面面积、阈值、fallback ROI 与全帧的
ONNX hand_score。并保存若干帧到 data/diag/finger_test/ 供离线调阈值。
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from app import config as C
from app import hand
from app import voice
from app.camera import Camera
from app._console import harden_stdio


def _score(ht, frame, roi):
    x0, y0, x1, y1 = roi
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0 or ht.net is None:
        return None
    s = C.HAND_INPUT_SIZE
    blob = cv2.dnn.blobFromImage(crop, 1.0 / 255.0, (s, s), (0, 0, 0),
                                 swapRB=True, crop=False)
    ht.net.setInput(blob)
    outs = ht.net.forward(ht.out_names) if ht.out_names else [ht.net.forward()]
    _, score = hand._split_onnx_outputs(outs, ht.out_names)
    return score


def main():
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=8.0)
    ap.add_argument("--camera", type=int, default=1)
    args = ap.parse_args()
    cam = Camera(prefer=args.camera)
    ht = hand.HandTracker()
    out = Path("data/diag/finger_test"); out.mkdir(parents=True, exist_ok=True)
    h, w = 0, 0
    saved = 0
    last = 0.0
    print(f"[cfg] min_area_ratio={C.HAND_MIN_AREA_RATIO} onnx_min_score={C.HAND_ONNX_MIN_SCORE}")
    print("[cue] 低叮=准备，高叮=开始指（随后立即采集）")
    voice.start_cue()
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < args.secs:
        ok, frame, _ = cam.read()
        if not ok or frame is None:
            continue
        h, w = frame.shape[:2]
        now = time.perf_counter()
        if now - last < 0.5:
            continue
        last = now
        contour, mask = hand._largest_skin_contour(frame)
        area = cv2.contourArea(contour) if contour is not None else 0.0
        ratio = area / (h * w)
        fb = hand._fallback_roi(frame)
        s_fb = _score(ht, frame, fb)
        s_full = _score(ht, frame, (0, 0, w, h))
        det = ht.detect(frame)
        print(f"[diag] skin_ratio={ratio:.4f}(thr={C.HAND_MIN_AREA_RATIO}) "
              f"score_fb={s_fb if s_fb is None else round(s_fb,3)} "
              f"score_full={s_full if s_full is None else round(s_full,3)} "
              f"detect={det.source if det else None}")
        if saved < 6:
            cv2.imwrite(str(out / f"frame_{saved:02d}.png"), frame)
            cv2.imwrite(str(out / f"mask_{saved:02d}.png"), mask)
            saved += 1
    print(f"[diag] 保存 {saved} 帧到 {out}")


if __name__ == "__main__":
    main()