"""自动标定：投影棋盘格（主方案）/ ArUco 四标记（备选方案）。

两种后端只有"从相机帧里取角点"这一步不同，几何求解共用，输出与
calib.Calibration 完全同构（calib.json 字段不变，主程序无感知）。

相比手动四点（calib.calibrate_from_frame）：
  - 手动四点用 4 个点解 8 个自由度，残差恒为 0，自检形同虚设；
  - 这里用 35（棋盘格）/ 16（ArUco）个点做最小二乘，残差是真实的重投影误差，
    才能判断"这次标定到底准不准"。

流程：
  1. render_pattern() 把已知几何的图案画到 1920×1080 画布上，由投影仪投出；
  2. 相机拍到图案，detect_* 检出角点；
  3. 图案角点在画布里的坐标是解析已知的，用全部点对求 H；
  4. auto_calibrate() 校验残差，不合格就回落手动四点，合格才交给 save_if_better()。

只依赖 numpy / OpenCV（cv2.aruco 随 4.10 主包提供，不装 opencv-contrib）。
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from . import calib
from . import config as C

CHECKER = "checker"
ARUCO = "aruco"
METHODS = (CHECKER, ARUCO)


# ---------- 图案几何（画布坐标，解析已知） ----------

def checker_geometry(cols: int | None = None,
                     rows: int | None = None,
                     sq_px: int | None = None):
    """棋盘格在画布里的位置与尺寸，返回 (x0, y0, cols, rows, sq_px)。

    整块棋盘在画布中居中。方格数为偶数×偶数，翻转后黑白互换、图案不再
    自对称，因此角点顺序在透视下唯一（见 config.CHECKER_SQUARES 注释）。
    """
    cols = int(cols or C.CHECKER_SQUARES[0])
    rows = int(rows or C.CHECKER_SQUARES[1])
    sq = int(sq_px or C.CHECKER_SQ_PX)
    x0 = (C.OUT_W - cols * sq) / 2.0
    y0 = (C.OUT_H - rows * sq) / 2.0
    return x0, y0, cols, rows, float(sq)


def checker_canvas_points(cols: int | None = None,
                          rows: int | None = None,
                          sq_px: int | None = None) -> np.ndarray:
    """棋盘格内角点在画布里的坐标，行优先（与 findChessboardCornersSB 同序）。"""
    x0, y0, cols, rows, sq = checker_geometry(cols, rows, sq_px)
    pts = [(x0 + (i + 1) * sq, y0 + (j + 1) * sq)
           for j in range(rows - 1) for i in range(cols - 1)]
    return np.asarray(pts, dtype=np.float64)


def aruco_canvas_corners(dict_name: str | None = None,
                         ids=None) -> dict[int, np.ndarray]:
    """每个 ArUco 标记的四角在画布里的坐标，顺序与 detectMarkers 一致
    （左上 / 右上 / 右下 / 左下）。标记中心内缩在 ARUCO_INSET 处。"""
    dict_name = dict_name or C.ARUCO_DICT
    ids = tuple(C.ARUCO_IDS if ids is None else ids)
    half = C.ARUCO_MARKER_PX / 2.0
    centers = calib.projected_corners(C.ARUCO_INSET)
    out: dict[int, np.ndarray] = {}
    for mid, (cx, cy) in zip(ids, centers):
        out[int(mid)] = np.array([
            [cx - half, cy - half],
            [cx + half, cy - half],
            [cx + half, cy + half],
            [cx - half, cy + half],
        ], dtype=np.float64)
    return out


def _aruco_dict(dict_name: str | None = None):
    dict_name = dict_name or C.ARUCO_DICT
    if not hasattr(cv2.aruco, dict_name):
        raise ValueError(f"未知的 ArUco 字典：{dict_name}")
    return cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dict_name))


# ---------- 图案渲染（给投影用，也给离线对比脚本用） ----------

def render_pattern(method: str = CHECKER,
                   w: int = C.OUT_W, h: int = C.OUT_H,
                   dict_name: str | None = None,
                   ids=None) -> np.ndarray:
    """把标定图案画成 BGR 画布。

    棋盘格用"白纸 + 黑格"：角上是黑格，白色静默区与整幅白底连成一片，
    和印刷棋盘格一样靠黑格定边界（试过"黑底 + 白格 + 白边"，白格会融进
    白边、四个角被啃掉，findChessboardCornersSB 在降采样/透视下会退化成
    6×4 子网格）。ArUco 反过来用黑底 + 每个标记自己的白静默边。
    """
    canvas = np.zeros((h, w, 3), dtype=np.uint8)

    if method == CHECKER:
        canvas[:] = 255
        x0, y0, cols, rows, sq = checker_geometry()
        for j in range(rows):
            for i in range(cols):
                if (i + j) % 2 == 0:
                    cv2.rectangle(canvas,
                                  (int(x0 + i * sq), int(y0 + j * sq)),
                                  (int(x0 + (i + 1) * sq), int(y0 + (j + 1) * sq)),
                                  (0, 0, 0), -1)
        return canvas

    if method == ARUCO:
        dictionary = _aruco_dict(dict_name)
        side = int(C.ARUCO_MARKER_PX)
        pad = max(8, side // 8)
        for mid, quad in aruco_canvas_corners(dict_name, ids).items():
            x0, y0 = int(quad[0][0]), int(quad[0][1])
            cv2.rectangle(canvas, (x0 - pad, y0 - pad),
                          (x0 + side + pad, y0 + side + pad), (255, 255, 255), -1)
            marker = cv2.aruco.generateImageMarker(dictionary, mid, side)
            canvas[y0:y0 + side, x0:x0 + side] = marker[..., None]
        return canvas

    raise ValueError(f"未知的标定方式：{method}（可选 {METHODS}）")


# ---------- 角点检测 ----------

def _gray(frame: np.ndarray) -> np.ndarray:
    if frame is None or frame.size == 0:
        raise ValueError("空图像")
    if frame.ndim == 3:
        return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return frame


_FLIPS = [(slice(None), slice(None)),
          (slice(None), slice(None, None, -1)),
          (slice(None, None, -1), slice(None)),
          (slice(None, None, -1), slice(None, None, -1))]


def _checker_correspondence(det: np.ndarray, canvas: np.ndarray,
                            n_cols: int, n_rows: int):
    """把检出的内角点阵定向到画布点阵，返回 (相机点, 画布点)。

    内角点阵本身在上下/左右翻转下自对称，把对应关系整体翻转，单应照样能把
    点阵映到点阵（残差仍≈0），所以"从哪个角开始"不能靠拟合判断。这里用吊装
    先验：图像里 x+y 最小的角就是棋盘左上角。相机与投影仪同向安装时成立；
    换成侧拍/倒装要改成用重力方向或额外方位标记。
    """
    d = det.reshape(n_rows, n_cols, 2)
    s = d[:, :, 0] + d[:, :, 1]
    k = int(np.argmin([s[0, 0], s[0, -1], s[-1, 0], s[-1, -1]]))
    fr, fc = _FLIPS[k]
    return d[fr, fc].reshape(-1, 2), canvas.reshape(-1, 2)


def _fit(src: np.ndarray, dst: np.ndarray):
    """求 H（点数少时用最小二乘，多时用 RANSAC 抗离群点）。"""
    src = np.asarray(src, dtype=np.float64).reshape(-1, 2)
    dst = np.asarray(dst, dtype=np.float64).reshape(-1, 2)
    if len(src) < 4:
        return None
    method = 0 if len(src) <= 6 else cv2.RANSAC
    H, _ = cv2.findHomography(src, dst, method, 3.0)
    if H is None or not np.all(np.isfinite(H)):
        return None
    if abs(H[2, 2]) > 1e-12:
        H = H / H[2, 2]
    return H


def _rms(H, src, dst) -> float:
    err = calib.reprojection_errors(H, src, dst)
    return float(np.sqrt(np.mean(err ** 2)))


def detect_checkerboard(frame: np.ndarray,
                        cols: int | None = None,
                        rows: int | None = None,
                        sq_px: int | None = None):
    """检出棋盘格内角点并配好顺序，返回 (相机点 N×2, 画布点 N×2)，失败返回 None。"""
    cols = int(cols or C.CHECKER_SQUARES[0])
    rows = int(rows or C.CHECKER_SQUARES[1])
    gray = _gray(frame)
    flags = cv2.CALIB_CB_NORMALIZE_IMAGE | cv2.CALIB_CB_ACCURACY
    found, pts = cv2.findChessboardCornersSB(gray, (cols - 1, rows - 1), flags)
    if not found or pts is None:
        print(f"[calib_auto] 棋盘格未检出（要求 {cols - 1}×{rows - 1} 个内角点）："
              "检查图案是否完整落在相机视场内")
        return None

    det = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    canvas = checker_canvas_points(cols, rows, sq_px)
    if len(det) != len(canvas):
        return None

    return _checker_correspondence(det, canvas, cols - 1, rows - 1)


def detect_aruco(frame: np.ndarray,
                 dict_name: str | None = None,
                 ids=None,
                 min_markers: int | None = None):
    """检出 ArUco 标记，返回 (相机点 4k×2, 画布点 4k×2)，失败返回 None。

    标记按 id 对应，天然没有棋盘格那种"从哪个角开始"的歧义。
    """
    dict_name = dict_name or C.ARUCO_DICT
    min_markers = int(C.ARUCO_MIN_MARKERS if min_markers is None else min_markers)
    gray = _gray(frame)
    detector = cv2.aruco.ArucoDetector(_aruco_dict(dict_name),
                                       cv2.aruco.DetectorParameters())
    corners, found_ids, _ = detector.detectMarkers(gray)
    if found_ids is None or len(found_ids) == 0:
        print("[calib_auto] 没找到 ArUco 标记：检查图案尺寸与相机视场")
        return None

    want = aruco_canvas_corners(dict_name, ids)
    src, dst, hit = [], [], 0
    for quad, mid in zip(corners, np.ravel(found_ids)):
        key = int(mid)
        if key not in want:
            continue
        src.append(np.asarray(quad, dtype=np.float64).reshape(4, 2))
        dst.append(want[key])
        hit += 1
    if hit < min_markers:
        print(f"[calib_auto] 只认出 {hit} 个标记（至少要 {min_markers} 个）")
        return None
    return np.vstack(src), np.vstack(dst)


# ---------- 标定 ----------

def calibration_from_correspondences(src, dst) -> calib.Calibration | None:
    """用一组对应点求 H，并包装成与手动四点同构的 Calibration。

    Calibration.src 仍存 4 个点（画布四角反算回相机），保持 calib.json 的
    src/dst 字段含义不变；残差用**全部**图案点的 RMS，比四点口径更严格。
    """
    src = np.asarray(src, dtype=np.float64).reshape(-1, 2)
    dst = np.asarray(dst, dtype=np.float64).reshape(-1, 2)
    H = _fit(src, dst)
    if H is None:
        return None
    rms_px = _rms(H, src, dst)

    canvas = calib.projected_corners()
    cam = calib.apply_homography(np.linalg.inv(H), canvas)
    return calib.Calibration(
        src=cam.tolist(),
        dst=canvas.tolist(),
        H=H.tolist(),
        residual_px=rms_px,
        residual_mm=rms_px / C.PX_PER_M * 1000.0,
        created=time.time(),
    )


def auto_calibrate(frame: np.ndarray, method: str = CHECKER,
                   fallback: bool = True) -> calib.Calibration | None:
    """一张相机帧完成标定；图案缺失或残差超标时回落手动四点。

    fallback=False 时只跑指定后端，失败即返回 None（对比测试用）。
    """
    if method not in METHODS:
        raise ValueError(f"未知的标定方式：{method}（可选 {METHODS}）")

    pair = detect_checkerboard(frame) if method == CHECKER else detect_aruco(frame)
    if pair is None:
        return _fallback(frame) if fallback else None

    cal = calibration_from_correspondences(*pair)
    if cal is None:
        return _fallback(frame) if fallback else None

    if not cal.ok():
        print(f"[calib_auto] ⚠️ 残差 {cal.residual_px:.2f} px = "
              f"{cal.residual_mm:.2f} mm 超过 {C.REPROJ_TOL_MM} mm，判为不可信")
        return _fallback(frame) if fallback else None

    print(f"[calib_auto] {method}: {len(pair[0])} 点，残差 "
          f"{cal.residual_px:.2f} px = {cal.residual_mm:.2f} mm")
    return cal


def _fallback(frame: np.ndarray) -> calib.Calibration | None:
    print("[calib_auto] 回落手动四点标定 …")
    return calib.calibrate_from_frame(frame)


def _src_shift_px(old: calib.Calibration, new: calib.Calibration) -> float:
    """两次标定的相机四角最大位移；用于判断机位是否被动过。"""
    try:
        a = np.asarray(old.src, dtype=np.float64).reshape(-1, 2)
        b = np.asarray(new.src, dtype=np.float64).reshape(-1, 2)
        if a.shape != b.shape:
            return float("inf")
        return float(np.linalg.norm(a - b, axis=1).max())
    except Exception:                                # noqa: BLE001
        return float("inf")


def save_if_better(cal: calib.Calibration,
                   path: str | Path | None = None) -> bool:
    """残差不劣于旧文件才落盘；机位明显变化时残差不可直接比较，必须换新。

    残差衡量的是"这次标定自己有多自洽"，不是"和上次是不是同一个机位"。
    相机/投影被移动后，旧标定可能仍有很小的残差，但它对应的是旧画面；
    只看残差会把新机位的正确标定拒掉（实机走查里 0.43 mm 的旧标定
    让 0.85 mm 的新标定无法生效，指尖整体错位）。
    """
    path = Path(calib.DEFAULT_PATH if path is None else path)
    old = calib.Calibration.load(path)
    if old is not None:
        shift = _src_shift_px(old, cal)
        # 1080p 下四角位移超过约 5 cm 的像素量（48 px）就不是同一机位了
        if shift > max(48.0, C.CAM_W * 0.025):
            cal.save(path)
            print(f"[calib_auto] 检测到机位变化（四角位移 {shift:.0f}px），"
                  f"保存新标定（残差 {cal.residual_mm:.2f} mm）")
            return True
        if old.residual_mm <= cal.residual_mm:
            print(f"[calib_auto] 新残差 {cal.residual_mm:.2f} mm 不比旧的 "
                  f"{old.residual_mm:.2f} mm 好，保留旧文件")
            return False
    cal.save(path)
    return True


# ---------- 命令行 ----------

def _main() -> int:
    ap = argparse.ArgumentParser(description="投影图案自动标定（棋盘格 / ArUco）")
    ap.add_argument("--frame", help="相机拍到的标定图")
    ap.add_argument("--method", default=CHECKER, choices=METHODS)
    ap.add_argument("--save", default=None, help="calib.json 输出路径")
    ap.add_argument("--no-fallback", action="store_true", help="失败时不回落手动四点")
    ap.add_argument("--force", action="store_true", help="跳过 save_if_better 的残差比较")
    ap.add_argument("--render", help="把标定图案导出成 png（不读 --frame）")
    a = ap.parse_args()

    if a.render:
        img = render_pattern(a.method)
        # cv2.imwrite 在 Windows 下写不了中文路径，统一走 imencode
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            print("[calib_auto] 编码失败")
            return 1
        buf.tofile(a.render)
        print(f"[calib_auto] 图案已写出 {a.render}")
        return 0

    if not a.frame:
        ap.print_help()
        return 2

    frame = cv2.imdecode(np.fromfile(a.frame, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        print(f"[calib_auto] 无法读取图片：{a.frame}")
        return 1

    cal = auto_calibrate(frame, a.method, fallback=not a.no_fallback)
    if cal is None:
        return 1
    saved = True
    if a.force:
        cal.save(calib.DEFAULT_PATH if a.save is None else a.save)
    else:
        saved = save_if_better(cal, a.save)
    print(f"[calib_auto] {'已保存' if saved else '未覆盖'}，残差 {cal.residual_mm:.2f} mm")
    return 0 if cal.ok() else 1


if __name__ == "__main__":
    raise SystemExit(_main())
