"""四点单应标定（相机像素 → 投影画布像素）。

流程（对应 README §6.2）：
  1. 在全屏画布的四角内缩 10% 处投四个白点；
  2. 相机拍到这四个点，取质心；
  3. solve_homography() 求 3×3 单应矩阵，保存 calib.json；
  4. 用四点重投影残差自检，> REPROJ_TOL_MM 就提示重新标定。

本模块只依赖 numpy / OpenCV，不依赖 pygame，可离线单测。
"""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path

import cv2
import numpy as np

from . import config as C

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / C.CALIB_FILE


# ---------- 纯几何 ----------

def order_quad(points, *, dtype=np.float64) -> np.ndarray:
    """把四个点排成 左上、右上、右下、左下。"""
    pts = np.asarray(points, dtype=dtype).reshape(4, 2)
    x, y = pts.T
    s, d = x + y, y - x
    indices = [s.argmin(), d.argmin(), s.argmax(), d.argmax()]
    if len(set(indices)) == 4:
        return pts[indices]
    # A rotated or skewed page can have one vertex at two extrema. Walk the
    # perimeter clockwise from the upper-left (uppermost on a diagonal tie).
    dx, dy = (pts - pts.mean(axis=0)).T
    clockwise = np.argsort(np.arctan2(dy, dx))
    first = np.lexsort((x, y, s))[0]
    return pts[np.roll(clockwise, -list(clockwise).index(first))]


def projected_corners(inset: float = C.CALIB_INSET) -> np.ndarray:
    """四个标定白点在投影画布（1920×1080）里的坐标。"""
    x0, x1 = C.OUT_W * inset, C.OUT_W * (1 - inset)
    y0, y1 = C.OUT_H * inset, C.OUT_H * (1 - inset)
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)


def solve_homography(src, dst) -> np.ndarray:
    """四点 DLT 求单应矩阵 H，满足 dst ≈ H · src（齐次坐标）。

    用 SVD 而不是 cv2.getPerspectiveTransform，方便在没有 OpenCV 绘图
    环境的地方做纯数值测试；四点时两者结果一致。
    """
    src = np.asarray(src, dtype=np.float64).reshape(4, 2)
    dst = np.asarray(dst, dtype=np.float64).reshape(4, 2)

    A = []
    for (x, y), (u, v) in zip(src, dst):
        A.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        A.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    A = np.asarray(A, dtype=np.float64)

    if np.linalg.matrix_rank(A) < 8:
        raise ValueError("四个标定点退化（重合或共线），无法求单应")

    _, _, vt = np.linalg.svd(A)
    H = vt[-1].reshape(3, 3)
    if abs(H[2, 2]) > 1e-12:
        H = H / H[2, 2]
    return H


def apply_homography(H, points) -> np.ndarray:
    """批量把点通过 H 变换，返回 N×2。"""
    H = np.asarray(H, dtype=np.float64).reshape(3, 3)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    homo = np.hstack([pts, np.ones((len(pts), 1))])
    out = homo @ H.T
    w = out[:, 2:3]
    w = np.where(np.abs(w) < 1e-12, 1e-12, w)
    return out[:, :2] / w


def reprojection_errors(H, src, dst) -> np.ndarray:
    """各标定点的重投影误差（投影画布像素）。"""
    return np.linalg.norm(apply_homography(H, src) - np.asarray(dst, np.float64), axis=1)


# ---------- 标定结果 ----------

@dataclass
class Calibration:
    """一份标定结果。

    src: 相机像素坐标 4×2（左上/右上/右下/左下）
    dst: 投影画布像素坐标 4×2
    H:   3×3 单应矩阵（row-major）
    """

    src: list
    dst: list
    H: list
    residual_px: float
    residual_mm: float
    created: float

    @classmethod
    def from_points(cls, src, dst) -> "Calibration":
        src_q = order_quad(src)
        dst_q = order_quad(dst)
        H = solve_homography(src_q, dst_q)
        err = reprojection_errors(H, src_q, dst_q)
        rms_px = float(np.sqrt(np.mean(err ** 2)))
        # 画布像素 → 毫米：PX_PER_M = 3200 px/m
        rms_mm = rms_px / C.PX_PER_M * 1000.0
        return cls(
            src=src_q.tolist(),
            dst=dst_q.tolist(),
            H=H.tolist(),
            residual_px=rms_px,
            residual_mm=rms_mm,
            created=time.time(),
        )

    # --- 查询 ---
    @property
    def matrix(self) -> np.ndarray:
        return np.asarray(self.H, dtype=np.float64)

    def camera_to_frame(self, points) -> np.ndarray:
        """相机像素 → 投影画布像素（1920×1080 空间）。"""
        return apply_homography(self.matrix, points)

    def camera_to_mm(self, points) -> np.ndarray:
        """相机像素 → 相对幅面左上角的毫米坐标。"""
        px = self.camera_to_frame(points)
        return px / C.PX_PER_M * 1000.0

    def frame_to_camera(self, points) -> np.ndarray:
        """投影画布像素 → 相机像素（单应逆变换）。"""
        return apply_homography(np.linalg.inv(self.matrix), points)

    def mm_to_camera(self, points) -> np.ndarray:
        """相对幅面左上角的毫米坐标 → 相机像素。"""
        px = np.asarray(points, dtype=np.float64).reshape(-1, 2) / 1000.0 * C.PX_PER_M
        return self.frame_to_camera(px)

    def camera_axis_mm(self) -> np.ndarray:
        """相机光轴与桌面的交点（毫米，相对幅面左上角）。"""
        return self.camera_to_mm([(C.CAM_W / 2.0, C.CAM_H / 2.0)])[0]

    def finger_to_mm(self, points,
                     height_mm: float = C.POINT_HEIGHT_MM) -> np.ndarray:
        """指尖像素 → 纸面毫米，并补偿"抬手"带来的视差。

        相机在幅面中心上方 H 处俯拍。指尖离纸面 h 高时，它在相机里看起来
        落在 Q = C + (P − C)·H/(H−h)（C 是光轴点），所以按 (H−h)/H 把测量点
        沿"远离光轴"的方向拉回来。书中心 d≈0 不用修，书角 d=258 mm 抬 20 mm
        是一笔 11 mm 的系统偏差，不修的话光标会稳定偏向一侧。
        """
        q = self.camera_to_mm(points)
        axis = self.camera_axis_mm()
        k = 1.0 - min(1.0, height_mm / C.CAM_HEIGHT_MM)
        return axis + (q - axis) * k

    def finger_to_camera(self, points,
                         height_mm: float = C.POINT_HEIGHT_MM) -> np.ndarray:
        """指尖像素 → 视差补偿后的相机像素（给 camera_to_page 之类沿用）。"""
        return self.mm_to_camera(self.finger_to_mm(points, height_mm))

    def frame_to_screen(self, points, origin=(0, 0)) -> np.ndarray:
        """投影画布像素 → 实际全屏窗口像素（用于多显示器 letterbox）。"""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        return pts + np.asarray(origin, dtype=np.float64)

    def ok(self, tol_mm: float = C.REPROJ_TOL_MM) -> bool:
        return self.residual_mm <= tol_mm

    # --- 持久化 ---
    def save(self, path: str | Path = DEFAULT_PATH) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # 这份文件是现场标定的唯一凭据，直接覆盖写遇到断电/崩溃会留下半截
        # JSON（下次启动 load 失败 → 只能重标）。写唯一 tmp 再原子替换，
        # 失败时旧文件保持完整。
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return path

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> "Calibration | None":
        path = Path(path)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            calib = cls(**data)
            matrix = calib.matrix
            if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                    or np.linalg.matrix_rank(matrix) != 3):
                raise ValueError("矩阵无效")
            for error in (calib.residual_px, calib.residual_mm):
                if type(error) not in (int, float) or not np.isfinite(error) or error < 0:
                    raise ValueError("标定残差无效")
        except Exception as exc:  # 文件损坏时不要让主循环崩掉
            print(f"[calib] 读取失败（{path}）：{exc}")
            return None
        return calib


# ---------- 标定点检测 ----------

def _local_contrast(gray: np.ndarray, sigma: float = 12.0) -> np.ndarray:
    """局部高光图：减去大尺度背景，投影白点留下亮斑。

    为什么不能用固定 200 阈值：旧相机自动曝光会把投影白点压到峰值
    ~150–195（不削顶），200 阈值一个点也选不出来（真机实测）。改用
    "比周围亮多少"的相对量，曝光高低不影响检出。
    """
    blur = cv2.GaussianBlur(gray, (0, 0), sigma)
    diff = gray.astype(np.int16) - blur.astype(np.int16)
    return np.clip(diff, 0, 255).astype(np.uint8)


def _peak_centroid(band: np.ndarray, half: int = 38):
    """内窗亮核的强度加权质心；没有足够支撑返回 None。

    直接对窗口做亮度阈值会把远处的书页边缘卷进来（书边比白点还亮），
    所以只在预期点周围 half 像素内找峰值，并以峰值的一半为基线加权。
    """
    h, w = band.shape
    cy, cx = h // 2, w // 2
    y0, y1 = max(0, cy - half), min(h, cy + half + 1)
    x0, x1 = max(0, cx - half), min(w, cx + half + 1)
    inner = band[y0:y1, x0:x1]
    peak = int(inner.max())
    if peak < 30:
        return None
    thr = max(20, int(peak * 0.5))
    wgt = np.clip(inner.astype(np.int32) - thr, 0, None)
    if int((wgt > 0).sum()) < 24:
        return None
    ys, xs = np.nonzero(wgt)
    total = float(wgt[ys, xs].sum())
    return (x0 + float((wgt[ys, xs] * xs).sum()) / total,
            y0 + float((wgt[ys, xs] * ys).sum()) / total)


def find_white_dots(frame: np.ndarray, k: int = 4) -> np.ndarray | None:
    """从相机画面里找投影的白色标定点，返回排序后的 4×2 像素坐标。

    只负责“亮点质心”，不做编号；四点靠 order_quad 排序。
    """
    if frame is None or frame.size == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    # 投影白点接近过曝，用高分位阈值比固定 250 稳
    thr = max(200, int(np.percentile(gray, 99.5)))
    _, mask = cv2.threshold(gray, thr, 255, cv2.THRESH_BINARY)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) < k:
        return None

    blobs = []
    for c in contours:
        area = cv2.contourArea(c)
        if area < 12:            # 去掉传感器噪点
            continue
        m = cv2.moments(c)
        if m["m00"] <= 0:
            continue
        blobs.append((area, m["m10"] / m["m00"], m["m01"] / m["m00"]))
    if len(blobs) < k:
        return None

    blobs.sort(key=lambda b: b[0], reverse=True)
    top = np.array([[b[1], b[2]] for b in blobs[:k]], dtype=np.float64)
    return order_quad(top)


def locate_dots(frame: np.ndarray, expected,
                win: int | None = None) -> np.ndarray | None:
    """在**预期位置附近**找投影白点质心，返回 N×2 相机像素；找不到返回 None。

    与 find_white_dots 的区别：这里已知白点大致在哪（标定结果反算出来的），
    于是逐点开窗取最亮连通域。书页、灯带、窗光这些其它亮区离窗口很远，
    不会被当成白点抢走——这是运行时漂移自检能反复做的前提。
    """
    if frame is None or frame.size == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    h, w = gray.shape[:2]
    win = int(win or C.CALIB_DOT_WIN_PX)
    out = []
    for ex, ey in np.asarray(expected, dtype=np.float64).reshape(-1, 2):
        cx, cy = int(round(ex)), int(round(ey))
        x0, x1 = max(0, cx - win), min(w, cx + win + 1)
        y0, y1 = max(0, cy - win), min(h, cy + win + 1)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return None
        band = gray[y0:y1, x0:x1]
        # 白点接近过曝，用局部高分位阈值；整幅 percentile 会被大片白纸带偏。
        # 取 p90 而不是 p99：白点可能占到窗口的 4%~5%，p99 会直接落在 255 上，
        # 阈值等于 255 就一个像素都选不出来。
        thr = max(200, int(np.percentile(band, 90.0)))
        _, mask = cv2.threshold(band, thr, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            c = max(contours, key=cv2.contourArea)
            if cv2.contourArea(c) >= 8:
                m = cv2.moments(c)
                if m["m00"] > 0:
                    out.append([x0 + m["m10"] / m["m00"],
                                y0 + m["m01"] / m["m00"]])
                    continue
        # 暗曝光兜底：白点峰值低于 200，用预期点内窗的加权亮核求质心
        diff = _local_contrast(band)
        peak = _peak_centroid(diff)
        if peak is None:
            return None
        out.append([x0 + peak[0], y0 + peak[1]])
    return np.asarray(out, dtype=np.float64)


def drift_mm(cal: "Calibration", observed_cam) -> float:
    """重新拍到四角白点后，当前单应把点投回幅面的 RMS 误差（mm）。

    口径与标定残差一致：相机点 → 画布 → 与解析四角比。> REPROJ_TOL_MM
    说明投影/相机被动过（或镜头被碰），需要重标。
    """
    proj = projected_corners()
    obs_frame = cal.camera_to_frame(observed_cam)
    err = np.linalg.norm(obs_frame - proj, axis=1)
    return float(np.sqrt(np.mean(err ** 2))) / C.PX_PER_M * 1000.0


def drift_delta_mm(cal: "Calibration", observed_cam, baseline_cam) -> float:
    """相对基线的漂移量（mm）：只回答"相机/投影比上次动了多少"。

    为什么不直接看绝对残差：书页是弯的、镜头有畸变，白点落在幅面角上
    的平面与棋盘格标定面不完全相同，绝对残差天然带几毫米常数项（真机
    ～5 mm）；那个常数不随使用变化，拿它告警会每 10 min 误报一次。
    """
    a = cal.camera_to_frame(observed_cam)
    b = cal.camera_to_frame(baseline_cam)
    err = np.linalg.norm(a - b, axis=1)
    return float(np.sqrt(np.mean(err ** 2))) / C.PX_PER_M * 1000.0


def calibrate_from_frame(frame: np.ndarray) -> Calibration | None:
    """用一张相机帧完成标定（四点白点必须全部可见）。"""
    src = find_white_dots(frame)
    if src is None:
        print("[calib] 没找到四个白点：检查投影亮度、环境光、相机曝光")
        return None
    dst = projected_corners()
    calib = Calibration.from_points(src, dst)
    print(f"[calib] 残差 {calib.residual_px:.1f} px = {calib.residual_mm:.2f} mm")
    if not calib.ok():
        print(f"[calib] ⚠️ 超过 {C.REPROJ_TOL_MM} mm：检查标定点是否被遮挡/移动")
    return calib


# ---------- 命令行 ----------

def _main() -> int:
    ap = argparse.ArgumentParser(description="四点单应标定")
    ap.add_argument("--frame", help="已拍好的标定图（四个白点）")
    ap.add_argument("--save", default=str(DEFAULT_PATH), help="calib.json 输出路径")
    ap.add_argument("--self-test", action="store_true", help="用合成点跑一遍几何自检")
    a = ap.parse_args()

    if a.self_test:
        src = np.array([[100, 80], [1700, 120], [1650, 980], [140, 940]], float)
        dst = projected_corners()
        calib = Calibration.from_points(src, dst)
        print(f"自检残差 {calib.residual_mm:.3f} mm（应为 0）")
        print(f"中心映射 {calib.camera_to_frame([[900, 540]])[0]}")
        return 0

    if not a.frame:
        ap.print_help()
        return 2

    frame = cv2.imdecode(np.fromfile(a.frame, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        print(f"[calib] 无法读取图片：{a.frame}")
        return 1
    calib = calibrate_from_frame(frame)
    if calib is None:
        return 1
    path = calib.save(a.save)
    print(f"[calib] 已保存 {path}")
    return 0 if calib.ok() else 1


if __name__ == "__main__":
    raise SystemExit(_main())
