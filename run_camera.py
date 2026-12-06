"""相机预览 + 两点测距（用于实测视场角）。

用法：
    python run_camera.py              # 自动选相机
    python run_camera.py --index 1

操作：
    鼠标左键点两点 → 终端打印像素距离
    右键清空
    ESC / Q 退出
"""

import argparse
import sys

import cv2
import numpy as np

from app import config as C
from app.camera import Camera

WIN = "camera"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=1)
    a = ap.parse_args()

    cam = Camera(prefer=a.index)
    pts = []
    scale = 0.6

    print("左键点两点测距，右键清空，ESC 退出")

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            pts.append((x, y))
            if len(pts) == 3:
                pts.pop(0)
            if len(pts) == 2:
                p0, p1 = pts
                d = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1])) / scale
                print(f"像素距离 = {d:.1f} px  "
                      f"(画面宽 {C.CAM_W} px，占比 {d / C.CAM_W:.3f})")
        elif event == cv2.EVENT_RBUTTONDOWN:
            pts.clear()

    cv2.namedWindow(WIN)
    cv2.setMouseCallback(WIN, on_mouse)

    while True:
        ok, frame, ts = cam.read()
        if not ok:
            print("取帧失败")
            break

        small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

        h, w = small.shape[:2]
        for i in range(1, 10):
            x = int(w * i / 10)
            y = int(h * i / 10)
            cv2.line(small, (x, 0), (x, h), (60, 60, 60), 1)
            cv2.line(small, (0, y), (w, y), (60, 60, 60), 1)
        cv2.drawMarker(small, (w // 2, h // 2), (80, 200, 255), cv2.MARKER_CROSS, 40, 1)

        for i, p in enumerate(pts):
            q = (int(p[0] * scale), int(p[1] * scale))
            cv2.circle(small, q, 4, (0, 220, 255), -1)
            cv2.putText(small, "AB"[i], (q[0] + 6, q[1] - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 255), 1)
        if len(pts) == 2:
            p0, p1 = [(int(p[0] * scale), int(p[1] * scale)) for p in pts]
            cv2.line(small, p0, p1, (0, 220, 255), 1)

        cv2.putText(small, f"{cam.fps:.1f} fps  {C.CAM_W}x{C.CAM_H}", (12, 24),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 220, 200), 1)
        cv2.imshow(WIN, small)

        k = cv2.waitKey(1) & 0xFF
        if k in (27, ord("q")):
            break

    cam.release()
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
