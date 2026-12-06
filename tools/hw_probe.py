"""真机只读诊断：相机选择 + 逐设备抓帧 + 感知可行性。

不开窗、不动投影、不写标定。低清相机落地时用它快速判断：
  - app 的 open_camera 实际选中哪个设备、协商到什么分辨率（min_width 门槛）；
  - 每个设备看到的画面（存 PNG，供人工核对哪台是俯拍书台）；
  - 书页检测 / 清晰度 / 肤色 / 手部在该画面上的真实表现。

用法：
    python -m tools.hw_probe                  # 默认 indices 0,1,2
    python -m tools.hw_probe --indices 0,1 --out data/diag
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from app import config as C
from app import camera as cam
from app import hand, page
from app._console import harden_stdio


def _grab(idx: int, n: int = 12):
    """按 app 的协商抓一帧（多读几帧让自动曝光稳定）。"""
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None, None
    cam._configure(cap, C.CAM_CAPTURE_W, C.CAM_CAPTURE_H,
                   C.CAM_CAPTURE_FPS, C.CAM_FOURCC)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cc = cam._fourcc_text(cap.get(cv2.CAP_PROP_FOURCC))
    frame = None
    for _ in range(n):
        ok, f = cap.read()
        if ok and f is not None:
            frame = f
    cap.release()
    return frame, (w, h, cc)


def _work(frame):
    if frame.shape[1] != C.CAM_W or frame.shape[0] != C.CAM_H:
        return cv2.resize(frame, (C.CAM_W, C.CAM_H),
                          interpolation=cv2.INTER_AREA)
    return frame


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--indices", default="0,1,2")
    ap.add_argument("--out", default="data/diag")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    print("==== A. app.open_camera 默认选择 (prefer=1) ====")
    print(f"     目标采集 {C.CAM_CAPTURE_W}x{C.CAM_CAPTURE_H} "
          f"{C.CAM_FOURCC}@{C.CAM_CAPTURE_FPS}  min_width={C.CAM_MIN_WIDTH}  "
          f"工作帧 {C.CAM_W}x{C.CAM_H}")
    cap, idx = cam.open_camera(prefer=1)
    if cap is not None:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cc = cam._fourcc_text(cap.get(cv2.CAP_PROP_FOURCC))
        fps = cap.get(cv2.CAP_PROP_FPS)
        print(f"     -> 选中 index={idx}  {w}x{h} {cc}@{fps:.1f}")
        cap.release()
    else:
        print("     -> 未找到可用相机（低清设备可能被 min_width 拒绝，见上方候选）")

    ht = hand.HandTracker()
    print("==== B. 逐设备抓帧 + 感知 ====")
    for idx in [int(x) for x in a.indices.split(",") if x.strip()]:
        frame, meta = _grab(idx)
        if frame is None:
            print(f"idx {idx}: 打不开或无帧")
            continue
        w, h, cc = meta
        work = _work(frame)
        png = out / f"cam{idx}_{w}x{h}.png"
        page.save_image(work, png)
        gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
        quad = page._largest_book_contour(gray)
        blur = page.blur_score(work)
        skin = page.skin_ratio(work)
        hr = ht.detect(work)
        print(f"idx {idx}: 协商 {w}x{h} {cc} -> 工作 {C.CAM_W}x{C.CAM_H}")
        print(f"   存图 {png}")
        print(f"   书页检出={quad is not None}  清晰度lapvar={blur:.1f}"
              f"(阈值{C.BLUR_LAPVAR_MIN})  肤色占比={skin:.3f}")
        if quad is not None:
            ratio = page.quad_area(quad) / float(C.CAM_W * C.CAM_H)
            print(f"   书四角={quad.astype(int).tolist()}  面积占比={ratio:.3f}")
        if hr is not None:
            print(f"   手 source={hr.source} gesture={hr.gesture} "
                  f"tip=({hr.tip[0]:.0f},{hr.tip[1]:.0f}) bbox={hr.bbox}")
        else:
            print("   手：未检出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())