"""手部 21 关键点 / 指尖 / 手势。

两条路径：
  1. MediaPipe HandLandmarker（app/hand_mp.py，默认，21 点 + 跟踪）；
  2. 旧 OpenCV DNN ONNX（models/hand_landmark.onnx）→ 肤色轮廓降级。

MediaPipe 仅 `--no-deps` 可选安装；缺失/失败自动回退旧链路，不阻断主循环。
本模块不依赖 pygame，可离线单测。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import config as C

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = ROOT / C.MODELS_DIR / C.HAND_MODEL

# MediaPipe 21 点索引（与常见 ONNX 导出一致）
WRIST = 0
THUMB_TIP = 4
INDEX_MCP, INDEX_PIP, INDEX_TIP = 5, 6, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP = 9, 10, 12
RING_MCP, RING_PIP, RING_TIP = 13, 14, 16
PINKY_MCP, PINKY_PIP, PINKY_TIP = 17, 18, 20


@dataclass
class HandResult:
    bbox: tuple[int, int, int, int]          # x, y, w, h（相机像素）
    tip: tuple[float, float]                 # 指尖（相机像素）
    palm: tuple[float, float]                # 掌心（相机像素）
    landmarks: np.ndarray | None = None      # 21×3（x,y 相机像素，z 相对）
    gesture: str | None = None               # open/fist/point/left/right
    source: str = "skin"                     # mediapipe / onnx / skin
    pinch: float | None = None               # 拇指-食指距离 / 掌心尺度
    handedness: str | None = None            # Left / Right

    @property
    def pointing(self) -> bool:
        """这只手是否像在“用食指指”，而不是扶着书。

        只认食指伸出的 point/left/right；扶书时拇指-食指自然靠近不算交互，
        避免左手扶书的大拇指被当成点击。
        """
        return self.gesture in ("point", "left", "right")


def _skin_mask(frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    m1 = cv2.inRange(hsv, np.array(C.SKIN_HSV_LOWER), np.array(C.SKIN_HSV_UPPER))
    m2 = cv2.inRange(hsv, np.array(C.SKIN_HSV_LOWER2), np.array(C.SKIN_HSV_UPPER2))
    mask = cv2.bitwise_or(m1, m2)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    return mask


def _largest_skin_contour(frame: np.ndarray):
    mask = _skin_mask(frame)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None, mask
    frame_area = frame.shape[0] * frame.shape[1]
    min_area = frame_area * C.HAND_MIN_AREA_RATIO
    # 只保留"像手"的轮廓：暖色插画面积再大也不能当手（见 _plausible_skin_hand）
    valid = [c for c in contours
             if cv2.contourArea(c) >= min_area
             and _plausible_skin_hand(c, frame)]
    if not valid:
        return None, mask
    return max(valid, key=cv2.contourArea), mask


# 肤色轮廓可信度约束：暖色插画/木桌/橙色海报在 HSV 里同样命中肤色区间，
# 现场实测会把绘本里的暖色块当成"一直指着的手指"，不断生成停留光标。
# 真手一定从画面边缘伸进来，且面积、长宽比都在手的范围里。
SKIN_HAND_MAX_AREA_RATIO = 0.45   # 超过画面 45% 的"肤色"是背景/插画，不是手
SKIN_HAND_MAX_ELONGATION = 5.0    # 手掌+手臂再细也不会超过 5:1
SKIN_HAND_EDGE_PX = 0.04          # 上/左/右三边：bbox 距边缘 4% 内算"伸进来"
SKIN_HAND_BOTTOM_RATIO = 0.90     # 下边放宽：手常被裁在画面底部


def _plausible_skin_hand(contour, frame: np.ndarray) -> bool:
    """肤色轮廓是否像"从画面边缘伸进来的手"。

    只看颜色会把绘本暖色插画认成手；真手的共性是触边 + 面积/长宽比合理。
    不可信的轮廓既不能直接当手，也不能拿去圈 ONNX 的 ROI。
    """
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return False
    x, y, bw, bh = cv2.boundingRect(contour)
    if bw <= 0 or bh <= 0:
        return False
    frame_area = float(h * w)
    ratio = float(cv2.contourArea(contour)) / frame_area
    if ratio < C.HAND_MIN_AREA_RATIO or ratio > SKIN_HAND_MAX_AREA_RATIO:
        return False
    elong = max(bw, bh) / max(1.0, float(min(bw, bh)))
    if elong > SKIN_HAND_MAX_ELONGATION:
        return False
    ex = w * SKIN_HAND_EDGE_PX
    ey = h * SKIN_HAND_EDGE_PX
    return bool(x <= ex or y <= ey or x + bw >= w - ex
                or y + bh >= h * SKIN_HAND_BOTTOM_RATIO)



def _fallback_roi(frame: np.ndarray) -> tuple[int, int, int, int]:
    """肤色没找到手时，退到画面下方中间区域再试一次 ONNX。

    孩子的手通常从书本下沿伸进光路；全帧直接送 224×224 会把手压得太小，
    取下方 60% 高度、中间 70% 宽度，命中率和误检都比较可控。
    """
    h, w = frame.shape[:2]
    return (int(w * 0.15), int(h * 0.40), int(w * 0.85), h)


def _split_onnx_outputs(outs, names=()) -> tuple[np.ndarray | None, float | None]:
    """按名字拆 ONNX 输出：21×3 坐标 + hand_score。

    旧实现“取第一个 ≥42 维的数组”，模型换成输出顺序不同的版本时会静默取错。
    """
    coords = None
    score = None
    for i, out in enumerate(outs):
        arr = np.asarray(out, dtype=np.float32).reshape(-1)
        name = (names[i] if i < len(names) else "").lower()
        if arr.size >= 42:
            if coords is None or "xyz" in name or "landmark" in name:
                coords = arr
        elif arr.size == 1:
            if score is None or "score" in name or "conf" in name:
                score = float(arr[0])
    return coords, score


def count_hands(frame: np.ndarray) -> int:
    """粗略数手：肤色连通域里面积够大且像手的有几个（撑手/双手退出用）。"""
    mask = _skin_mask(frame)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    frame_area = frame.shape[0] * frame.shape[1]
    min_area = frame_area * C.HAND_MIN_AREA_RATIO
    return sum(1 for c in contours
               if cv2.contourArea(c) >= min_area
               and _plausible_skin_hand(c, frame))


def _fingers_extended(lm: np.ndarray) -> dict[str, bool]:
    """用“指尖到腕距离 > 关节到腕距离”判断伸直，尺度无关。"""
    def far(tip: int, pip: int) -> bool:
        d_tip = np.linalg.norm(lm[tip, :2] - lm[WRIST, :2])
        d_pip = np.linalg.norm(lm[pip, :2] - lm[WRIST, :2])
        return d_tip > d_pip * 1.10

    return {
        "index": far(INDEX_TIP, INDEX_PIP),
        "middle": far(MIDDLE_TIP, MIDDLE_PIP),
        "ring": far(RING_TIP, RING_PIP),
        "pinky": far(PINKY_TIP, PINKY_PIP),
    }


def _classify_from_landmarks(lm: np.ndarray) -> str:
    ext = _fingers_extended(lm)
    n = sum(ext.values())
    palm_x = float(lm[[INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP], 0].mean())
    bbox_w = float(np.ptp(lm[:, 0])) + 1e-6
    dx = float(lm[INDEX_TIP, 0] - palm_x)

    if ext["index"] and not ext["middle"]:
        if dx < -0.35 * bbox_w:
            return "left"
        if dx > 0.35 * bbox_w:
            return "right"
        return "point"
    if n >= 4:
        return "open"
    if n == 0:
        return "fist"
    return "point" if ext["index"] else "fist"


def _classical_hand(contour, frame: np.ndarray) -> HandResult:
    """肤色路径：指尖取轮廓最高点，向内收几像素避开边缘噪声。"""
    x, y, w, h = cv2.boundingRect(contour)
    m = cv2.moments(contour)
    if m["m00"] > 0:
        palm = (m["m10"] / m["m00"], m["m01"] / m["m00"])
    else:
        palm = (x + w / 2.0, y + h / 2.0)

    pts = contour.reshape(-1, 2).astype(np.float64)
    # 指尖 = 离掌心最远的轮廓点（比“最高点”更抗手臂方向变化）
    d = np.linalg.norm(pts - np.array(palm), axis=1)
    tip = pts[int(np.argmax(d))]
    # 向内收，避免指尖落在皮肤边缘外
    vec = np.array(palm) - tip
    n = np.linalg.norm(vec)
    if n > 1e-6:
        tip = tip + vec / n * C.HAND_POINT_MARGIN_PX

    # 凸包缺陷数量粗略区分张开/握拳
    hull_idx = cv2.convexHull(contour, returnPoints=False)
    defects = 0
    try:
        if hull_idx is not None and len(hull_idx) > 3:
            dts = cv2.convexityDefects(contour, hull_idx)
            if dts is not None:
                defects = sum(1 for i in range(dts.shape[0]) if dts[i, 0, 3] / 256.0 > 8)
    except cv2.error:
        defects = 0

    bx, by, bw, bh = x, y, w, h
    if bw < 1e-6 or bh < 1e-6:
        gesture = None
    elif defects >= 2:
        dx = tip[0] - palm[0]
        if dx < -0.30 * bw:
            gesture = "left"
        elif dx > 0.30 * bw:
            gesture = "right"
        else:
            gesture = "open" if defects >= 4 else "point"
    else:
        if defects >= 2:
            dx = tip[0] - palm[0]
            if dx < -0.30 * bw:
                gesture = "left"
            elif dx > 0.30 * bw:
                gesture = "right"
            else:
                gesture = "open" if defects >= 4 else "point"
        else:
            # 只有一根食指伸进画面时肤色轮廓没有指缝缺陷，但轮廓细长；
            # 这种单指也要能当“指”，否则孩子只露食指时完全没光标。
            elong = max(bw, bh) / max(1.0, min(bw, bh))
            gesture = "point" if elong >= 1.8 else "fist"

    return HandResult(
        bbox=(bx, by, bw, bh),
        tip=(float(tip[0]), float(tip[1])),
        palm=(float(palm[0]), float(palm[1])),
        landmarks=None,
        gesture=gesture,
        source="skin",
    )


class HandTracker:
    """单帧手部检测。ONNX 失败时自动回退肤色路径。"""

    def __init__(self, model_path: str | Path | None = None):
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL
        self.net = None
        self.out_names = ()
        self.source = "skin"
        self._net_fail_until = 0.0
        # ROI 跟踪：上一帧手 bbox 扩边作为本帧检测区域（config.HAND_TRACK_ROI）
        self._track_roi: tuple[int, int, int, int] | None = None
        self._track_miss = 0
        if self.model_path.exists():
            try:
                self.net = cv2.dnn.readNetFromONNX(str(self.model_path))
                # 该模型有三个输出：hand_score / 左右手 / xyz_x21
                # 直接 forward() 只会拿到第一个（score），必须按名字取 63 维坐标
                self.out_names = tuple(self.net.getUnconnectedOutLayersNames())
                self.source = "onnx"
                print(f"[hand] 已加载 ONNX：{self.model_path}（输出 {self.out_names}）")
            except Exception as exc:
                print(f"[hand] ONNX 加载失败，回退肤色路径：{exc}")
        else:
            print(f"[hand] 未找到 {self.model_path}，使用肤色降级路径"
                  "（只给指尖/粗略手势）")

    # -- ONNX --
    def _run_onnx(self, frame: np.ndarray, roi: tuple[int, int, int, int],
                  min_score: float = 0.0) -> HandResult | None:
        x0, y0, x1, y1 = roi
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return None

        s = C.HAND_INPUT_SIZE
        blob = cv2.dnn.blobFromImage(crop, 1.0 / 255.0, (s, s),
                                     (0, 0, 0), swapRB=True, crop=False)
        self.net.setInput(blob)
        outs = self.net.forward(self.out_names) if self.out_names else [self.net.forward()]
        arr, score = _split_onnx_outputs(outs, self.out_names)
        if arr is None:
            return None
        if score is not None and score < min_score:
            return None
        n = 21
        coords = arr[: n * 3].reshape(n, 3) if arr.size >= n * 3 else np.hstack(
            [arr[: n * 2].reshape(n, 2), np.zeros((n, 1))]
        )

        # 归一化坐标还原到 crop，再映射到整帧
        if np.nanmax(np.abs(coords[:, :2])) <= 2.0:
            coords[:, 0] = x0 + coords[:, 0] * (x1 - x0)
            coords[:, 1] = y0 + coords[:, 1] * (y1 - y0)
        else:
            coords[:, 0] = x0 + coords[:, 0] / s * (x1 - x0)
            coords[:, 1] = y0 + coords[:, 1] / s * (y1 - y0)

        xs, ys = coords[:, 0], coords[:, 1]
        bx, by = int(xs.min()), int(ys.min())
        bw, bh = int(xs.max() - bx), int(ys.max() - by)
        return HandResult(
            bbox=(bx, by, bw, bh),
            tip=(float(xs[INDEX_TIP]), float(ys[INDEX_TIP])),
            palm=(float(coords[[INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP], 0].mean()),
                  float(coords[[INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP], 1].mean())),
            landmarks=coords,
            gesture=_classify_from_landmarks(coords),
            source="onnx",
        )

    def _roi_from_bbox(self, bbox, frame, pad_ratio: float):
        x, y, w, h = bbox
        pad = int(max(w, h) * pad_ratio)
        return (max(0, x - pad), max(0, y - pad),
                min(frame.shape[1], x + w + pad),
                min(frame.shape[0], y + h + pad))

    def _tracked_detect(self, frame: np.ndarray) -> HandResult | None:
        """用上一帧手位置做小区域跟踪检测；连续失手则丢轨回全局路径。"""
        if self.net is None or self._track_roi is None:
            return None
        now = time.perf_counter()
        if now < self._net_fail_until:
            return None
        try:
            res = self._run_onnx(frame, self._track_roi,
                                 min_score=C.HAND_ONNX_MIN_SCORE)
        except Exception:
            self._net_fail_until = now + 5.0
            return None
        if res is not None:
            self._track_miss = 0
            self._track_roi = self._roi_from_bbox(res.bbox, frame,
                                                  C.HAND_TRACK_PAD_RATIO)
            return res
        self._track_miss += 1
        if self._track_miss >= C.HAND_TRACK_MAX_MISS:
            self._track_roi = None   # 丢轨，下一帧回肤色/兜底 ROI
        return None

    # -- 对外 --
    def detect(self, frame: np.ndarray) -> HandResult | None:
        if frame is None or frame.size == 0:
            return None
        if C.HAND_TRACK_ROI:
            tracked = self._tracked_detect(frame)
            if tracked is not None:
                return tracked
        contour, _ = _largest_skin_contour(frame)
        # ONNX 不被肤色门控：暖光/深肤色下肤色分割失败时，用下方中央 ROI 兜底。
        # 但无论 ROI 从哪来，置信度门槛都必须保留：肤色 ROI 里的暖色插画会让
        # 模型吐出低分垃圾关键点，min_score=0 等于照单全收（实测"一直指着"）。
        if contour is not None:
            x, y, w, h = cv2.boundingRect(contour)
            pad = int(max(w, h) * 0.15)
            roi = (max(0, x - pad), max(0, y - pad),
                   min(frame.shape[1], x + w + pad),
                   min(frame.shape[0], y + h + pad))
        else:
            roi = _fallback_roi(frame)
        min_score = C.HAND_ONNX_MIN_SCORE

        now = time.perf_counter()
        if self.net is not None and now >= self._net_fail_until:
            try:
                res = self._run_onnx(frame, roi, min_score=min_score)
                if res is not None:
                    self._track_miss = 0
                    self._track_roi = self._roi_from_bbox(
                        res.bbox, frame, C.HAND_TRACK_PAD_RATIO)
                    return res
            except Exception as exc:
                # 冷却重试，不能一次异常就把 ONNX 永久关掉
                self._net_fail_until = now + 5.0
                print(f"[hand] ONNX 推理失败，5 s 内回退肤色：{exc}")
        if contour is None:
            return None
        skin = _classical_hand(contour, frame)
        # 肤色路径也能给下一帧播种跟踪 ROI（bbox 更粗，扩边兜住）
        self._track_roi = self._roi_from_bbox(skin.bbox, frame,
                                              C.HAND_TRACK_PAD_RATIO)
        return skin


# ---------- 指尖滤波（One Euro，纯逻辑，可单测） ----------

class _LowPass:
    def __init__(self):
        self.y: float | None = None

    def update(self, x: float, alpha: float) -> float:
        self.y = x if self.y is None else alpha * x + (1.0 - alpha) * self.y
        return self.y


class OneEuroFilter2D:
    """指尖 One Euro 滤波：静止时强平滑压抖动，快速移动时低延迟跟上。

    比 EMA 更适合指向场景：EMA 的 α 是固定权衡，One Euro 用速度自适应截止
    频率（min_cutoff + beta·|dx/dt|）。参考 Casiez et al. 2012。
    纯逻辑无依赖，时间戳由调用方给（perf_counter 秒）。
    """

    def __init__(self, min_cutoff: float = C.TIP_FILTER_MIN_CUTOFF_HZ,
                 beta: float = C.TIP_FILTER_BETA,
                 d_cutoff: float = C.TIP_FILTER_DCUTOFF_HZ):
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x = _LowPass()
        self._y = _LowPass()
        self._dx = _LowPass()
        self._dy = _LowPass()
        self._t: float | None = None

    def reset(self):
        self._x.y = self._y.y = self._dx.y = self._dy.y = None
        self._t = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / max(dt, 1e-3))

    def update(self, x: float, y: float, now: float) -> tuple[float, float]:
        if self._t is None:
            dt = 1.0 / 30.0
        else:
            dt = max(1e-3, min(0.5, now - self._t))
        self._t = now
        # 导数（速度）先滤波，再决定信号截止频率
        prev_x = self._x.y if self._x.y is not None else x
        prev_y = self._y.y if self._y.y is not None else y
        edx = self._dx.update((x - prev_x) / dt, self._alpha(self.d_cutoff, dt))
        edy = self._dy.update((y - prev_y) / dt, self._alpha(self.d_cutoff, dt))
        cutoff = self.min_cutoff + self.beta * math.hypot(edx, edy)
        a = self._alpha(cutoff, dt)
        return self._x.update(x, a), self._y.update(y, a)


# ---------- 停留 / 保持（纯逻辑，可单测） ----------

@dataclass
class DwellResult:
    active: bool = False
    triggered: bool = False
    elapsed: float = 0.0
    # 0~1 的停留进度，供渲染层画进度环（孩子必须"看见"系统在倒计时）
    progress: float = 0.0
    anchor: tuple[float, float] | None = None
    displacement: float = 0.0
    # 触发时的稳定触点（停留窗口内样本的逐轴中位数）；未触发/无样本为 None
    point: tuple[float, float] | None = None


class DwellTracker:
    """指尖停留判定：停留 T_POINT_DWELL，窗口内位移 < POINT_DWELL_TOL_MM。"""

    def __init__(self, dwell_ms: float = C.T_POINT_DWELL,
                 tol_mm: float = C.POINT_DWELL_TOL_MM,
                 path_mm: float = C.POINT_DWELL_PATH_MM,
                 smooth_alpha: float = C.POINT_DWELL_SMOOTH_ALPHA,
                 path_deadband_mm: float = 1.0):
        self.dwell = dwell_ms / 1000.0
        self.tol = tol_mm
        self.path_max = path_mm
        self.alpha = min(1.0, max(0.05, float(smooth_alpha)))
        self.path_deadband = max(0.0, float(path_deadband_mm))
        self.anchor: tuple[float, float] | None = None
        self.t0: float | None = None
        self.fired = False
        self.path = 0.0
        self._last: tuple[float, float] | None = None
        self._smooth: tuple[float, float] | None = None
        # 停留窗口内的原始样本（毫米），触发时取中位数作稳定触点
        self.samples: list[tuple[float, float]] = []

    def reset(self):
        self.anchor = None
        self.t0 = None
        self.fired = False
        self.path = 0.0
        self._last = None
        self._smooth = None
        self.samples = []

    def median_point(self) -> tuple[float, float] | None:
        """窗口样本的逐轴中位数。离群帧（手抖/误检）不影响中位数。"""
        if not self.samples:
            return None
        xs = sorted(p[0] for p in self.samples)
        ys = sorted(p[1] for p in self.samples)
        n = len(xs)
        mid = n // 2
        if n % 2:
            return xs[mid], ys[mid]
        return (xs[mid - 1] + xs[mid]) / 2.0, (ys[mid - 1] + ys[mid]) / 2.0

    def peek(self, now: float) -> DwellResult:
        """本帧没跑手部检测时用：只按时间推进进度，不判触发。

        手部检测每 3 帧才跑一次，如果没跑的那两帧也当"没看到手"去 reset()，
        计时会被反复清零，停留永远到不了 1200 ms。
        """
        if self.anchor is None or self.t0 is None:
            return DwellResult()
        elapsed = now - self.t0
        return DwellResult(active=True, elapsed=elapsed,
                           progress=min(1.0, elapsed / max(self.dwell, 1e-6)),
                           anchor=self.anchor)

    def update(self, pos: tuple[float, float] | None, now: float) -> DwellResult:
        if pos is None:
            self.reset()
            return DwellResult()

        # EMA 平滑只用于"累计路程"判据：原始 ONNX 指尖逐帧抖动会把路程撞满，
        # 停住的手指被反复清零。位移/锚点仍用原始位置，大移动立刻响应、读数不失真。
        raw = (float(pos[0]), float(pos[1]))
        if self._smooth is None:
            self._smooth = raw
        else:
            a = self.alpha
            self._smooth = (a * raw[0] + (1 - a) * self._smooth[0],
                            a * raw[1] + (1 - a) * self._smooth[1])

        if self.anchor is None:
            self.anchor = raw
            self.t0 = now
            self.fired = False
            self.path = 0.0
            self._last = self._smooth
            self.samples = [raw]
            return DwellResult(active=True, elapsed=0.0, anchor=raw)

        if self._last is not None:
            step = math.dist(self._smooth, self._last)
            # 小于死带的步长视为传感器抖动，不计入"一直在动"的路程
            self.path += max(0.0, step - self.path_deadband)
        self._last = self._smooth

        disp = math.dist(raw, self.anchor)
        # 位移超容差，或一直在动（累计路程超上限）：都算新的一次起手
        if disp > self.tol or self.path > self.path_max:
            self.anchor = raw
            self.t0 = now
            self.fired = False
            self.path = 0.0
            self.samples = [raw]
            return DwellResult(active=True, elapsed=0.0, anchor=raw,
                               displacement=disp)

        self.samples.append(raw)
        # 注意：t0=0.0 时不能用 `or`，否则 0.0 被当成假值、elapsed 永远为 0
        elapsed = now - (self.t0 if self.t0 is not None else now)
        triggered = False
        if elapsed >= self.dwell and not self.fired:
            triggered = True
            self.fired = True
        return DwellResult(active=True, triggered=triggered, elapsed=elapsed,
                           progress=min(1.0, elapsed / max(self.dwell, 1e-6)),
                           anchor=self.anchor, displacement=disp,
                           point=self.median_point() if triggered else None)


class GestureHold:
    """手势保持 T_GESTURE_HOLD 后才算稳定，过滤瞬时误判。"""

    def __init__(self, hold_ms: float = C.T_GESTURE_HOLD):
        self.hold = hold_ms / 1000.0
        self.current: str | None = None
        self.since: float | None = None
        self.stable: str | None = None

    def update(self, gesture: str | None, now: float) -> str | None:
        if gesture is None:
            self.current = None
            self.since = None
            self.stable = None
            return None
        if gesture != self.current:
            self.current = gesture
            self.since = now
            self.stable = None
            return None
        if self.since is not None and now - self.since >= self.hold:
            self.stable = gesture
        return self.stable


@dataclass
class PinchEvent:
    pressed: bool = False       # 本帧刚捏合（开→合）
    released: bool = False      # 本帧刚松开
    tap: bool = False           # 快速捏合-松开
    holding: bool = False       # 当前处于捏合保持
    ratio: float | None = None


class PinchTapDetector:
    """捏合/轻点判定：滞回 + 连续帧确认 + 冷却，避免抖动误触。

    ratio 由手部检测层给出：拇指尖-食指尖距离 / 掌心尺度（与手远近无关）。
    合上阈值 ON 小于松开阈值 OFF，形成滞回；连续 HOLD_FRAMES 帧才确认，
    触发后 COOLDOWN 秒内不重复；合上后快速松开标成 tap（仅用于日志/演示）。
    """

    def __init__(self, on_ratio: float = C.PINCH_ON_RATIO,
                 off_ratio: float = C.PINCH_OFF_RATIO,
                 hold_frames: int = C.PINCH_HOLD_FRAMES,
                 cooldown_s: float = C.PINCH_COOLDOWN_S,
                 tap_max_s: float = C.PINCH_TAP_MAX_S):
        self.on = float(on_ratio)
        self.off = max(float(off_ratio), self.on + 0.01)
        self.hold_frames = max(1, int(hold_frames))
        self.cooldown = max(0.0, float(cooldown_s))
        self.tap_max = max(0.0, float(tap_max_s))
        self.closed = False
        self._closed_frames = 0
        self._closed_since: float | None = None
        self._last_fire: float | None = None

    def reset(self):
        self.closed = False
        self._closed_frames = 0
        self._closed_since = None

    def update(self, ratio: float | None, now: float) -> PinchEvent:
        if ratio is None:
            self.reset()
            return PinchEvent()
        ratio = float(ratio)
        if not self.closed and ratio <= self.on:
            self._closed_frames += 1
            if self._closed_frames >= self.hold_frames:
                self.closed = True
                self._closed_since = now
        elif self.closed and ratio >= self.off:
            self.closed = False
            self._closed_frames = 0
            closed_for = now - (self._closed_since or now)
            self._closed_since = None
            return PinchEvent(released=True, tap=closed_for <= self.tap_max,
                              ratio=ratio)
        elif not self.closed:
            self._closed_frames = 0

        pressed = False
        if (self.closed and self._closed_since is not None
                and now - self._closed_since < 1e-6):
            if self._last_fire is None or now - self._last_fire >= self.cooldown:
                pressed = True
                self._last_fire = now
        return PinchEvent(pressed=pressed, holding=self.closed, ratio=ratio)


class HybridHandTracker:
    """MediaPipe 优先；单指/手掌不全时回退 ONNX/肤色轮廓。"""

    source = "hybrid"

    def __init__(self, primary, fallback):
        self.primary = primary
        self.fallback = fallback

    def detect(self, frame):
        try:
            hr = self.primary.detect(frame)
        except Exception:                            # noqa: BLE001
            hr = None
        if hr is not None:
            return hr
        try:
            return self.fallback.detect(frame)
        except Exception:                            # noqa: BLE001
            return None


def create_tracker(backend: str | None = None):
    """按配置创建手部跟踪器；MediaPipe 不可用时自动回退现有 ONNX/肤色。"""
    want = (backend or C.HAND_BACKEND).strip().lower()
    if want in ("auto", "mediapipe"):
        try:
            from . import hand_mp
            if hand_mp.available():
                return HybridHandTracker(hand_mp.MediaPipeHandTracker(),
                                         HandTracker())
            if want == "mediapipe":
                print("[hand] MediaPipe 权重/依赖不可用，回退 ONNX")
        except Exception as exc:                     # noqa: BLE001
            print(f"[hand] MediaPipe 初始化失败，回退 ONNX：{exc}")
    return HandTracker()
