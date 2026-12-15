"""书页检测、透视矫正、翻页/遮挡判定（纯 OpenCV，CPU 可跑）。

输出给主循环的东西分两类：
  1. 几何：书在相机画面里的四角 quad，用于把指尖/锚点换算到页坐标；
  2. 内容：矫正后的书页图，交给能力层做 VLM 页档案。

翻页阈值不再依赖人工标定：文档里没有这个数值（⚠️待实测），固定值换个
光照/换本书就失效。这里改成自适应——滑动窗口收集帧差，用 Otsu 把
"同页噪声"和"翻页跳变"两簇分开；单峰分布不判翻页。阈值仍需连续
T_PAGE_STABLE 满足才触发，压住手入画、阴影扫过这类瞬时跳变。
config.PAGE_DIFF_THRESHOLD 给数值时退回固定阈值（L0 对照实测用）。
"""

from __future__ import annotations

import os
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import config as C
from . import calib


# ---------- 基础几何 ----------

def order_quad(points) -> np.ndarray:
    """左上、右上、右下、左下。与 calib.order_quad 同口径。"""
    return calib.order_quad(points, dtype=np.float32)


def quad_area(quad) -> float:
    q = order_quad(quad)
    return float(cv2.contourArea(q.reshape(-1, 1, 2)))


def page_homography(quad, size=(C.BOOK_PX_W, C.BOOK_PX_H)) -> np.ndarray:
    """相机像素 → 页图像像素（BOOK_PX_W × BOOK_PX_H）。"""
    dst = np.array([
        [0, 0], [size[0] - 1, 0], [size[0] - 1, size[1] - 1], [0, size[1] - 1]
    ], dtype=np.float32)
    return cv2.getPerspectiveTransform(order_quad(quad), dst)


def warp_page(frame: np.ndarray, quad,
              size=(C.BOOK_PX_W, C.BOOK_PX_H)) -> np.ndarray:
    return cv2.warpPerspective(frame, page_homography(quad, size), size)


def camera_to_page(quad, points) -> np.ndarray:
    """相机像素 → 页归一化坐标 (u, v)，均在 0~1。"""
    H = page_homography(quad)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    homo = np.hstack([pts, np.ones((len(pts), 1))])
    out = homo @ H.T
    w = np.where(np.abs(out[:, 2:3]) < 1e-12, 1e-12, out[:, 2:3])
    page_px = out[:, :2] / w
    return page_px / np.array([C.BOOK_PX_W - 1, C.BOOK_PX_H - 1],
                              dtype=np.float64)


def page_to_camera(quad, uv) -> np.ndarray:
    """页归一化坐标 (u, v) → 相机像素（精确逆单应，不是双线性）。"""
    H = page_homography(quad)
    try:
        H_inv = np.linalg.inv(H)
    except np.linalg.LinAlgError:
        return np.full((len(uv), 2), np.nan)
    uv = np.asarray(uv, dtype=np.float64).reshape(-1, 2)
    page_px = uv * np.array([C.BOOK_PX_W - 1, C.BOOK_PX_H - 1])
    homo = np.hstack([page_px, np.ones((len(page_px), 1))])
    out = homo @ H_inv.T
    w = np.where(np.abs(out[:, 2:3]) < 1e-12, 1e-12, out[:, 2:3])
    return out[:, :2] / w


# ---------- 检测 ----------

def _kernel(shape, base: int):
    """形态学核按帧宽缩放：1080p 的 21 px 在 4K 上要 42 px 才等效。"""
    scale = max(1.0, float(max(shape[0], shape[1])) / 1920.0)
    k = max(3, int(round(base * scale)) | 1)
    return cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))


def _mask_bright(gray: np.ndarray) -> np.ndarray:
    """浅色书页掩膜（白纸绘本）。

    不能只用 Otsu：当书页里有一大块深色插图时，Otsu 会在"深色插图/灰桌面"
    之间分割，把桌面并进书页。这里用 p50/p90 的中点作为亮度下限，保证
    "白书页 vs 灰桌面"始终分开；均匀桌面（p90≈p50）会得到空掩膜。
    """
    blur = cv2.GaussianBlur(gray, (7, 7), 0)
    p50, p90 = np.percentile(blur, [50, 90])
    otsu, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    auto = int((p50 + p90) / 2.0)
    thr = int(max(otsu, auto))
    _, mask = cv2.threshold(blur, thr, 255, cv2.THRESH_BINARY)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _kernel(gray.shape, 9),
                            iterations=2)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, _kernel(gray.shape, 5))


def _mask_gradient(gray: np.ndarray) -> np.ndarray:
    """满版插画书掩膜：不看填充亮度，只看"书边 vs 垫板"这条缝。

    绘本一旦满版出血、颜色又深，纸面在灰度上可能比灰垫板还暗，
    亮度掩膜会把整页判成背景。梯度掩膜只关心边界：只要书和垫板之间
    存在亮度差，就闭合成一块。
    """
    blur = cv2.GaussianBlur(gray, (9, 9), 0)
    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    ref = float(np.percentile(mag, 99)) or 1.0
    mask = ((mag / ref * 255.0) > 40).astype(np.uint8) * 255
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _kernel(gray.shape, 21),
                            iterations=2)


def _best_quad(mask: np.ndarray, shape, border: int = 0) -> np.ndarray | None:
    """从掩膜里挑最像书的那块四边形（面积、宽高比双重校验）。

    用 RETR_LIST 而不是 RETR_EXTERNAL：梯度掩膜得到的是一条「边带」，
    书和垫板各有一圈，外圈会把内圈包住；只取最外层时书的边会被吃掉。
    """
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None

    min_area_px = C.BOOK_MIN_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    max_area_px = C.BOOK_MAX_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    frame_area = float(shape[0] * shape[1])
    best = None
    best_area = 0.0
    for c in contours:
        area = cv2.contourArea(c)
        # 先按轮廓面积粗筛；真正的书/垫板判定用下面四边形的实际面积。
        # 只用 contourArea 会漏掉一种情况：桌面/背景的凹形轮廓面积不大，
        # 但 minAreaRect/approx 出来的四边形可以覆盖大半幅画面（实机走查
        # 里出现过 0.216 m² 的背景四边形，远超书的 0.176 m² 上限）。
        if area < min_area_px * 0.6 or area > frame_area * 0.95:
            continue
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            quad = approx.reshape(4, 2).astype(np.float32)
        else:
            # 书页被手遮挡/边缘不直时退化为最小外接矩形
            quad = cv2.boxPoints(cv2.minAreaRect(c)).astype(np.float32)

        q_area = quad_area(quad)
        if (q_area < min_area_px
                or q_area > min(max_area_px, frame_area * 0.90)
                or q_area <= best_area):
            continue
        # ROI 裁剪后的图像边缘是裁切边界，不是书边；贴边的候选一律丢掉，
        # 否则整块 ROI 会被当成一本大书。
        if border > 0:
            xs, ys = quad[:, 0], quad[:, 1]
            if (xs.min() < border or xs.max() > shape[1] - 1 - border
                    or ys.min() < border or ys.max() > shape[0] - 1 - border):
                continue
        w = np.linalg.norm(quad[0] - quad[1])
        h = np.linalg.norm(quad[1] - quad[2])
        if h < 1e-6:
            continue
        aspect = max(w, h) / min(w, h)
        if not (C.BOOK_ASPECT_MIN <= aspect <= C.BOOK_ASPECT_MAX):
            continue
        best = quad
        best_area = q_area

    return best


def _is_projection_panel(quad: np.ndarray) -> bool:
    """是否像已知 60×33.75 cm 灰垫板，而不是上面的摊开书。"""
    q = order_quad(quad)
    w = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2.0
    h = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2.0
    if min(w, h) < 1e-6:
        return False
    aspect = max(w, h) / min(w, h)
    panel_aspect = max(C.CARD_W, C.CARD_H) / min(C.CARD_W, C.CARD_H)
    area_m2 = quad_area(q) / (C.CAM_PX_PER_M ** 2)
    # 相机可能裁掉垫板外圈；见过一半以上面积且比例吻合时，不再当书。
    return (area_m2 >= C.CARD_W * C.CARD_H * 0.55
            and abs(aspect - panel_aspect) / panel_aspect <= 0.12)


def _largest_book_contour(gray: np.ndarray,
                          reference: np.ndarray | None = None,
                          border: int = 0,
                          allow_edge: bool = False) -> np.ndarray | None:
    """返回最像书的四角（4×2）；两种掩膜都不成立返回 None。

    亮度掩膜优先（白纸绘本最常见、最干净）。但面积门槛下调后，它可能先认出
    书面**内部**的一块亮色插画（比整本书小），直接返回会把 warp/锚点框错。
    故仅当亮度结果已达"整本书"置信面积（名义 80%，即旧门槛）时才短路返回；
    否则再算梯度掩膜，跨两者取面积更大者——整本书轮廓总是 >= 内部色块。
    已跟踪到书时，优先保留仍贴合上一帧的候选：投影增强灰布边缘后，梯度掩膜
    可能把灰布当成更大的"书"，不能让它抢走仍在原位的白纸轮廓。
    """
    bright = _best_quad(_mask_bright(gray), gray.shape, border=border)
    if bright is not None and _is_projection_panel(bright):
        bright = None
    full_book_px = C.BOOK_W * C.BOOK_H * 0.8 * (C.CAM_PX_PER_M ** 2)
    if bright is not None and quad_area(bright) >= full_book_px:
        return bright
    grad = _best_quad(_mask_gradient(gray), gray.shape, border=border)
    if grad is not None and _is_projection_panel(grad):
        grad = None
    cands = [q for q in (bright, grad) if q is not None]
    if reference is not None and cands and C.QUAD_STAB_OUTLIER_PX > 0:
        scale = max(1.0, float(max(gray.shape)) / 1920.0)
        tolerance = C.QUAD_STAB_OUTLIER_PX * scale
        ref = order_quad(reference)
        near = [q for q in cands
                if np.linalg.norm(order_quad(q) - ref, axis=1).max() <= tolerance]
        if near:
            return max(near, key=quad_area)
    if cands:
        return max(cands, key=quad_area)
    if not allow_edge:
        return None
    # 低对比度场景（灰垫板上的浅色绘本、宽视野小书）亮度和梯度掩膜都可能
    # 失败；改用"插画边缘密度"找书。书页里的漫画/插画会产生密集边缘，
    # 灰垫板和桌面只有外框，能干净分开。只在有 ROI 的真机链路启用，
    # 避免无标定的全局搜索引入桌面/背景误检。
    edge = _edge_book_quad(gray, border=border)
    if edge is not None and not _is_projection_panel(edge):
        return edge
    return None


def _cream_book_quad(bgr: np.ndarray, border: int = 0) -> np.ndarray | None:
    """从灰垫板上的米白/奶油色书页找书（ROI 链路的颜色兜底）。

    实机宽视野下，灰垫板有时比书页还"亮"且饱和（绿灰色），亮度/梯度掩膜
    都会失败；但书页是低饱和、高亮度的米白，和垫板/桌面能分开。
    仅作为 ROI 内的兜底，不参与无标定的全局搜索。
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([18, 25, 145]), np.array([45, 68, 205]))
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k, iterations=3)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    min_area_px = C.BOOK_MIN_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    max_area_px = C.BOOK_MAX_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    frame_area = float(bgr.shape[0] * bgr.shape[1])
    best = None
    best_area = 0.0
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w * h < min_area_px * 0.4 or w * h > frame_area * 0.95:
            continue
        aspect = max(w, h) / max(1, min(w, h))
        if not (C.BOOK_ASPECT_MIN <= aspect <= C.BOOK_ASPECT_MAX):
            continue
        # 奶油色掩膜只覆盖书页留白，通常比整本书小；扩 6% 补上页边。
        mx, my = int(w * 0.06), int(h * 0.06)
        x0 = max(border, x - mx)
        y0 = max(border, y - my)
        x1 = min(bgr.shape[1] - 1 - border, x + w + mx)
        y1 = min(bgr.shape[0] - 1 - border, y + h + my)
        quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                        dtype=np.float32)
        q_area = quad_area(quad)
        if (q_area < min_area_px
                or q_area > min(max_area_px, frame_area * 0.90)
                or q_area <= best_area):
            continue
        best = quad
        best_area = q_area
    return best


def _edge_book_quad(gray: np.ndarray, border: int = 0) -> np.ndarray | None:
    """用 Canny 边缘密度找插画书的外接四边形（低对比度兜底）。"""
    edges = cv2.Canny(gray, 50, 150)
    k = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(9, int(gray.shape[1] * 0.012)) | 1,
                         max(9, int(gray.shape[1] * 0.012)) | 1))
    edges = cv2.dilate(edges, k, iterations=2)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, k, iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    min_area_px = C.BOOK_MIN_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    max_area_px = C.BOOK_MAX_AREA_M2 * (C.CAM_PX_PER_M ** 2)
    frame_area = float(gray.shape[0] * gray.shape[1])
    best = None
    best_area = 0.0
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < 8 or h < 8:
            continue
        # 边缘区域通常比整页小；先用宽松下界，扩边后再按书面积复核。
        if w * h < min_area_px * 0.55 or w * h > frame_area * 0.95:
            continue
        aspect = max(w, h) / min(w, h)
        if not (C.BOOK_ASPECT_MIN <= aspect <= C.BOOK_ASPECT_MAX):
            continue
        mx, my = int(w * 0.08), int(h * 0.08)
        x0 = max(border, x - mx)
        y0 = max(border, y - my)
        x1 = min(gray.shape[1] - 1 - border, x + w + mx)
        y1 = min(gray.shape[0] - 1 - border, y + h + my)
        quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                        dtype=np.float32)
        q_area = quad_area(quad)
        if (q_area < min_area_px
                or q_area > min(max_area_px, frame_area * 0.90)
                or q_area <= best_area):
            continue
        best = quad
        best_area = q_area
    return best


def skin_mask(frame: np.ndarray) -> np.ndarray:
    """肤色二值掩膜（0/255）。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    m1 = cv2.inRange(hsv, np.array(C.SKIN_HSV_LOWER), np.array(C.SKIN_HSV_UPPER))
    m2 = cv2.inRange(hsv, np.array(C.SKIN_HSV_LOWER2), np.array(C.SKIN_HSV_UPPER2))
    mask = cv2.bitwise_or(m1, m2)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)


def skin_ratio(frame: np.ndarray) -> float:
    """手掌/皮肤占画面比例（全画面口径，仅用于展示与调试）。"""
    mask = skin_mask(frame)
    return float(np.count_nonzero(mask)) / mask.size


def occlusion_ratio(frame: np.ndarray, quad) -> float:
    """书页**之外**的皮肤占画面比例。

    暖色插画（红恐龙、橙地面）整个落在书页里，书外占比为 0；
    手伸进光路时必然有一截压在书外。实测这个口径把两者完全分开。
    """
    return occlusion_ratio_from_mask(skin_mask(frame), quad)


def _bbox_center_in_quad(bbox, quad, scale: float = 0.55) -> bool:
    """手 bbox 中心是否落在书页中央区域（用来区分扶书边 vs 手掌盖住内容）。"""
    if bbox is None or quad is None:
        return False
    x, y, w, h = bbox
    cx, cy = float(x + w / 2.0), float(y + h / 2.0)
    q = order_quad(quad)
    center = q.mean(axis=0)
    inner = center + (q - center) * float(scale)
    return cv2.pointPolygonTest(inner.astype(np.float32), (cx, cy), False) >= 0


def occlusion_ratio_from_mask(mask: np.ndarray, quad) -> float:
    if quad is None or not mask.any():
        return 0.0
    inner = np.zeros(mask.shape, np.uint8)
    cv2.fillPoly(inner, [np.asarray(quad, np.int32)], 255)
    return float(np.count_nonzero(mask & (255 - inner))) / mask.size


def blur_score(image: np.ndarray) -> float:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


# 满版深色插画页的兜底：页心纯色但整幅对比强（真页 100+，垫子/投影 ≤33）。
_WHOLE_STD_FULL_BLEED = 60.0


def has_page_content(image: np.ndarray) -> bool:
    """几何矩形内是否有可读内容，排除灰垫/空白板/投影画面。

    只看整幅图会被"垫板拼缝/投影框"骗过：一条长直边就能把 std 拉到 30+，
    边缘密度刚好越过旧门槛 0.002（实测伪书页 std 32.7 / edge 0.0027）。
    真实书页的文字和插画集中在页心，所以只看中心 70% 区域并把边缘门槛
    抬高：实拍真页中心 edge≈0.041，垫子/投影 UI 只有 0.0005~0.0021。

    例外：满版深色插画页的页心可能是纯色块（std 很低），但整页与纸边/
    亮部对比很强；此时用整幅 std 兜底（真页高对比场景 100+，垫子/投影
    最高只有 33）。
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    m = 0.15
    core = gray[int(h * m):max(int(h * (1 - m)), int(h * m) + 1),
                int(w * m):max(int(w * (1 - m)), int(w * m) + 1)]
    if core.size == 0:
        core = gray
    core_std = float(core.std())
    core_edge = float((cv2.Canny(core, 60, 160) > 0).mean())
    if core_std >= C.BOOK_CONTENT_STD_MIN and core_edge >= C.BOOK_CONTENT_EDGE_MIN:
        return True
    return float(gray.std()) >= _WHOLE_STD_FULL_BLEED


def page_signature(image: np.ndarray, size: int = 64) -> np.ndarray:
    """把书页压成 64×64 灰度图，用于帧差；比感知哈希更直观地反映翻页。"""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (size, size), interpolation=cv2.INTER_AREA)
    return small.astype(np.int16)


def page_signature_center(image: np.ndarray, size: int = 64,
                          margin: float = 0.12) -> np.ndarray:
    """只取书页中央区域做签名：手扶在书边/抓书时，边缘皮肤不参与翻页判定。"""
    h, w = image.shape[:2]
    m = int(min(h, w) * max(0.0, min(0.30, margin)))
    crop = image[m:h - m, m:w - m]
    if crop.size == 0:
        crop = image
    return page_signature(crop, size)


def page_diff(a: np.ndarray | None, b: np.ndarray | None,
              align: bool = False) -> float | None:
    if a is None or b is None or a.shape != b.shape:
        return None
    af = a.astype(np.float32)
    bf = b.astype(np.float32)
    if align and min(af.shape) >= 16:
        # 书被手扶着时四角会有几像素漂移；先做平移对齐再算差，
        # 避免“整页挪了一点”被当成翻页。
        try:
            warp = np.float32([[1, 0, 0], [0, 1, 0]])
            crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 1e-4)
            _, warp = cv2.findTransformECC(
                af, bf, warp, cv2.MOTION_TRANSLATION, crit)
            bf = cv2.warpAffine(
                bf, warp, (af.shape[1], af.shape[0]),
                flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        except cv2.error:
            pass
    return float(np.abs(af - bf).mean()) / 255.0


def page_feature_inliers(a: np.ndarray | None, b: np.ndarray | None) -> int:
    """ORB 特征匹配 + 单应性内点数：两帧页图是不是同一物理页。

    灰度帧差/dHash 对自动曝光、失焦、手影、微位移都敏感（真人闭环一晚 5 次
    假翻页，diff 0.05-0.10 渐爬、dHash 差 5-16 bit），而物理内容一致时 ORB
    仍能凑出几百个几何一致的特征点（同页 286-495 vs 异页 0-14，实证）。
    只在翻页决策点调用（不是每帧），缩小到 672×480 后代价可忽略。
    特征太少（空白页/纯文字低纹理）时返回 0，交由旧判定处理。
    """
    if a is None or b is None:
        return 0
    try:
        ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    except cv2.error:
        return 0
    ga = cv2.resize(ga, (672, 480), interpolation=cv2.INTER_AREA)
    gb = cv2.resize(gb, (672, 480), interpolation=cv2.INTER_AREA)
    orb = cv2.ORB_create(nfeatures=800)
    ka, da = orb.detectAndCompute(ga, None)
    kb, db = orb.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 8 or len(kb) < 8:
        return 0
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, n in matches if m.distance < 0.75 * n.distance]
    if len(good) < 6:
        return 0
    src = np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    try:
        _, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    except cv2.error:
        return 0
    return int(mask.sum()) if mask is not None else 0


def is_blurry(image: np.ndarray,
              threshold: float = C.BLUR_LAPVAR_MIN) -> bool:
    return blur_score(image) < threshold


# ---------- 自适应翻页阈值 ----------

def _otsu_hist(hist: np.ndarray) -> tuple[int | None, float]:
    """直方图 Otsu：返回最佳分割 bin 与"类间方差 / 总方差"。

    ratio 用来判断分布是不是真双峰：单峰分布虽然也能切一刀，但切出来的
    两簇均值挨得很近，ratio 上不去；真双峰（同页噪声 vs 翻页跳变）接近 1。
    """
    h = np.asarray(hist, dtype=np.float64)
    total = h.sum()
    if total <= 0:
        return None, 0.0
    idx = np.arange(len(h), dtype=np.float64)
    w0 = np.cumsum(h)
    w1 = total - w0
    s0 = np.cumsum(h * idx)
    st = s0[-1]
    valid = (w0 > 0) & (w1 > 0)
    if not valid.any():
        return None, 0.0
    with np.errstate(divide="ignore", invalid="ignore"):
        mu0 = np.where(w0 > 0, s0 / w0, 0.0)
        mu1 = np.where(w1 > 0, (st - s0) / w1, 0.0)
    sb = np.where(valid, w0 * w1 * (mu0 - mu1) ** 2, 0.0)
    k = int(np.argmax(sb))
    mu_t = st / total
    var_t = float(np.sum(h * (idx - mu_t) ** 2))
    if var_t <= 1e-12:
        return k, 0.0
    return k, float(sb[k] / (total * var_t))


class AdaptivePageGate:
    """翻页阈值自适应：滑动窗口 + Otsu 双峰分割。

    为什么不能直接 Otsu：一直没翻页时窗口里只有一簇噪声，Otsu 照样能
    切一刀，阈值会把噪声判成翻页。所以再加三条门槛：
      1. 高簇（阈值以上）至少 PAGE_DIFF_MIN_HI 帧——真翻过页才有；
      2. 高簇占比不超过 PAGE_DIFF_MAX_HI_RATIO——翻页是短暂事件；
      3. 类间方差占比过 PAGE_DIFF_BIMODAL——分布得真是两簇。
    任一条不满足就返回 None，本帧不判翻页（只更新基准）。
    """

    def __init__(self, window: int | None = None, floor: float | None = None,
                 min_hi: int | None = None, max_hi_ratio: float | None = None,
                 bimodal: float | None = None):
        self.samples: deque[float] = deque(
            maxlen=int(window or C.PAGE_DIFF_WINDOW))
        self.floor = float(C.PAGE_DIFF_FLOOR if floor is None else floor)
        self.min_hi = int(C.PAGE_DIFF_MIN_HI if min_hi is None else min_hi)
        self.max_hi_ratio = float(
            C.PAGE_DIFF_MAX_HI_RATIO if max_hi_ratio is None else max_hi_ratio)
        self.bimodal = float(C.PAGE_DIFF_BIMODAL if bimodal is None else bimodal)
        self._threshold: float | None = None
        self.hi_count = 0

    def push(self, diff: float | None):
        """记一帧帧差并重估阈值（只在稳定帧调用，遮挡/模糊帧不算）。"""
        if diff is None or not np.isfinite(diff):
            return
        self.samples.append(float(diff))
        self._threshold, self.hi_count = self._estimate()

    def threshold(self) -> float | None:
        return self._threshold

    def provisional(self) -> float:
        """窗口还没形成双峰时的临时阈值（鲁棒上界）。

        没有它，翻页开始的那几帧会因为没有阈值而被当成"同页"更新基准，
        真实翻页就被吞掉了。用 p75 与 MAD 取鲁棒上界：翻页要持续 500 ms，
        高值会占到 240 帧窗口的约 12.5%，旧实现的 p90×2 会被这几帧自己
        顶到 2×跳变，反而把跳变判成"正常"。双峰形成后 Otsu 阈值会接管。
        """
        n = len(self.samples)
        if n < 8:
            return self.floor
        arr = np.fromiter(self.samples, dtype=np.float64)
        # 只用"同页噪声簇"估计上界，翻页跳变（远大于 floor）完全不参与。
        # 旧实现用全窗口的 p90/p75 ×2：翻页要连续 500 ms，窗口较小或高帧差
        # 帧占比升高时，分位数自己就落进跳变簇，阈值被顶到 2×跳变，
        # diff < thr 随即 _remember() 把新页刷成基准 → 真实翻页被永久吞掉
        # （sim_camera full 里 _change_since 已攒到 0.35 s 才被清零）。
        noise = arr[arr <= max(self.floor * 2.0, 1e-6)]
        if noise.size < 4:
            return self.floor
        med = float(np.median(noise))
        mad = float(np.median(np.abs(noise - med)))
        p90 = float(np.percentile(noise, 90))
        return max(self.floor, p90 * 2.0, med + 8.0 * 1.4826 * mad)

    def reset(self):
        self.samples.clear()
        self._threshold = None
        self.hi_count = 0

    def _estimate(self) -> tuple[float | None, int]:
        n = len(self.samples)
        if n < max(32, self.min_hi * 4):
            return None, 0
        arr = np.fromiter(self.samples, dtype=np.float64)
        top = float(np.percentile(arr, 99.0))
        span = max(top, self.floor * 6.0, 1e-6)
        hist, edges = np.histogram(np.clip(arr, 0.0, span), bins=64,
                                   range=(0.0, span))
        k, ratio = _otsu_hist(hist)
        if k is None:
            return None, 0
        # 分割点可能落进第一格（噪声全挤在 0 附近），此时夹到 floor：
        # 低于 floor 的差异无论如何都算同页。
        thr = max(float((edges[k] + edges[k + 1]) / 2.0), self.floor)
        hi = int(hist[k + 1:].sum())
        if hi < self.min_hi or hi > n * self.max_hi_ratio:
            return None, hi
        if ratio < self.bimodal:
            return None, hi
        return thr, hi


# ---------- 观测与跟踪 ----------

@dataclass
class BookObservation:
    found: bool = False
    quad: np.ndarray | None = None
    area_m2: float = 0.0
    area_ratio: float = 0.0
    center_px: tuple[float, float] | None = None
    occluded: bool = False
    blur: float | None = None
    blurry: bool | None = None
    page_diff: float | None = None
    page_changed: bool | None = None
    warped: np.ndarray | None = None
    signature: np.ndarray | None = field(default=None, repr=False)


class PageTracker:
    """逐帧跟踪书页；负责“翻页稳定 500 ms”和“模糊帧丢弃”。"""

    def __init__(self, diff_threshold: float | None = None,
                 adaptive: bool | None = None):
        # 环境变量只在 config 里解析一次（_env_float 会忽略非法值并打印）。
        # 旧实现在这里二次 os.getenv + float()：非法值直接抛 ValueError 让
        # app 启动崩溃；"0" 会变成固定阈值 0，diff >= 0 恒真 → 每帧判翻页。
        if diff_threshold is not None:
            self.diff_threshold = float(diff_threshold)
            adaptive = False
        else:
            self.diff_threshold = C.PAGE_DIFF_THRESHOLD
            if self.diff_threshold is not None and self.diff_threshold <= 0:
                self.diff_threshold = None   # 非正数不是有效阈值，回落到自适应
        if adaptive is None:
            adaptive = C.PAGE_DIFF_ADAPTIVE
        # 固定阈值优先；只有阈值为空且允许自适应时才建 gate
        self.gate = (AdaptivePageGate()
                     if self.diff_threshold is None and adaptive else None)

        self.last_signature: np.ndarray | None = None
        self.last_signature_center: np.ndarray | None = None
        # 最近一次基准页图的 dHash：帧差越阈值但页图几乎没变时，说明只是
        # 曝光/投影/手边挪动，不是翻页（现场误报 5 bit，真翻页 ≥10 bit）。
        self._last_page_hash: str | None = None
        self.last_diff_center: float | None = None
        self.last_feature_inliers: int | None = None
        self.last_center_occlusion: float | None = None
        self._last_change_t = -1e9
        self.last_warped: np.ndarray | None = None
        # 稳定帧的观测时间（perf_counter）：新会话只能提交本会话内观测到的
        # 图像，不能拿上一本书留下的 last_warped 复用（B02）。
        self.last_warped_t: float | None = None
        self.last_quad: np.ndarray | None = None
        self.last_quad_t: float | None = None
        # 书页搜索 ROI（相机像素）：由 calib.json 把“书页画布”反算到相机坐标，
        # 防止视野变宽后把灰垫板/白桌面当成书。None = 全画面搜索。
        self.roi: tuple[int, int, int, int] | None = None
        # 最近几帧矫正页图：书页稳定后选最清晰一帧（POINTATLAS_CAPTURE_FUSION）
        self._recent: list[tuple[float, np.ndarray]] = []
        self._change_since: float | None = None
        self.page_threshold: float | None = self.diff_threshold   # 诊断用
        self._stable_quad: np.ndarray | None = None   # 四角 EMA 稳定值（已排序）
        self._quad_outlier_run = 0                    # 连续离群帧计数
        self._absorb_until = 0.0                      # 投影变化吸收窗口（不判翻页）
        # 诊断：把"投影变化 → flip → 相机帧差 → 吸收结束 → changed"对齐。
        # absorb 由渲染层在 page_tracker.update 之后调用，逐帧 trace 需要能
        # 看到本帧 update 时窗口还剩多久、上一次投影变化发生在何时。
        self.absorb_rev = 0                           # 吸收续期累计次数
        self.absorb_last_t: float | None = None       # 最近一次吸收时刻
        self.absorb_last_dur: float | None = None     # 最近一次吸收时长

    def absorb(self, now: float, duration: float | None = None):
        """投影内容刚变过：接下来一小段时间只更新基准，不判翻页。

        提示语、拼音卡、状态切换都是我们自己投到书上的光，相机会把它们当成
        "页内容变了"：帧差从 0.002 跳到 0.17 并一直顶着，500 ms 后就误报翻页。
        相机缓冲与自动曝光会让投影变化延迟约 0.7 s 才反映到页签名，
        所以这段窗口要覆盖到新投影真正出现在相机里并稳定为止。
        权衡：窗口内 _remember() 逐帧刷新基准，恰在窗口里发生的真实翻页会被吞，
        因此窗口必须短且只覆盖已知投影变化，不能靠放宽阈值或全局屏蔽来替代。
        默认 1.0 s 可由 POINTATLAS_PAGE_ABSORB_S 覆盖，便于真机做 2 s A/B 对照。
        """
        dur = C.PAGE_ABSORB_S if duration is None else float(duration)
        self._absorb_until = max(self._absorb_until, now + dur)
        self.absorb_rev += 1
        self.absorb_last_t = now
        self.absorb_last_dur = dur

    @property
    def enabled(self) -> bool:
        return self.diff_threshold is not None or self.gate is not None

    def _stabilize_quad(self, quad: np.ndarray, shape) -> np.ndarray:
        """对检出的四角做时域稳定，返回排序后的稳定四角。

        单帧轮廓检测在静置书上仍有 mean 25px / p95 87px 的抖动（相机自动曝光、
        掩膜阈值逐帧波动）。warp 与指读命中都吃这份几何，抖动会让命中忽进忽出。
        书静置或缓慢移动，故用 EMA 融合；大幅离群帧先保持，连续多帧离群才
        认定书被挪动、重新播种。α>=1 时完全旁路（单一回滚开关）。
        """
        ordered = np.asarray(order_quad(quad), dtype=np.float64)
        # 夹到 [0.05,1]：env 传 0 会让 EMA 播种后永久冻结（与指尖平滑同一护栏）
        alpha = min(1.0, max(0.05, float(C.QUAD_STAB_ALPHA)))
        if alpha >= 1.0 or self._stable_quad is None:
            self._stable_quad = ordered
            self._quad_outlier_run = 0
            return ordered

        scale = max(1.0, float(max(shape[0], shape[1])) / 1920.0)
        outlier = C.QUAD_STAB_OUTLIER_PX * scale
        step = float(np.linalg.norm(ordered - self._stable_quad, axis=1).max())
        if outlier > 0 and step > outlier:
            self._quad_outlier_run += 1
            if self._quad_outlier_run >= C.QUAD_STAB_REACQUIRE:
                # 连续多帧都大幅偏离：书真被挪动了，重新播种而不是永久锁死
                self._stable_quad = ordered
                self._quad_outlier_run = 0
            return self._stable_quad
        self._quad_outlier_run = 0
        self._stable_quad = alpha * ordered + (1.0 - alpha) * self._stable_quad
        return self._stable_quad

    def set_roi_from_calib(self, cal, margin: float = 0.30):
        """用标定把书页画布反算成相机 ROI，裁掉垫板/桌面等干扰。

        书页画布是 C.BOOK_PX_W × C.BOOK_PX_H 居中块；反算到相机后向外扩
        margin，容忍孩子把书放偏一点。标定缺失/退化时退回全画面。
        """
        if cal is None:
            self.roi = None
            return
        x0 = (C.OUT_W - C.BOOK_PX_W) / 2.0
        y0 = (C.OUT_H - C.BOOK_PX_H) / 2.0
        corners = [
            [x0, y0],
            [x0 + C.BOOK_PX_W, y0],
            [x0 + C.BOOK_PX_W, y0 + C.BOOK_PX_H],
            [x0, y0 + C.BOOK_PX_H],
        ]
        try:
            cam = np.asarray(cal.frame_to_camera(corners), dtype=np.float64)
        except Exception:
            self.roi = None
            return
        if cam.shape != (4, 2) or not np.all(np.isfinite(cam)):
            self.roi = None
            return
        xs, ys = cam[:, 0], cam[:, 1]
        mx = (float(xs.max()) - float(xs.min())) * float(margin)
        my = (float(ys.max()) - float(ys.min())) * float(margin)
        rx0 = max(0, int(xs.min() - mx))
        ry0 = max(0, int(ys.min() - my))
        rx1 = min(C.CAM_W, int(xs.max() + mx))
        ry1 = min(C.CAM_H, int(ys.max() + my))
        self.roi = (rx0, ry0, rx1, ry1) if rx1 > rx0 + 8 and ry1 > ry0 + 8 else None

    def _detect_crop(self, frame: np.ndarray):
        """返回 (灰度图, 参考四角, 裁剪偏移)。有 ROI 时只检测书页区域。"""
        reference = (self._stable_quad
                     if 0 < C.QUAD_STAB_ALPHA < 1 else None)
        if self.roi is None:
            return (cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), reference, (0, 0))
        x0, y0, x1, y1 = self.roi
        crop = frame[y0:y1, x0:x1]
        if reference is not None:
            reference = np.asarray(reference, dtype=np.float64) - np.array(
                [x0, y0], dtype=np.float64)
        return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), reference, (x0, y0)

    def update(self, frame: np.ndarray, now: float,
               hand_bbox: tuple[int, int, int, int] | None = None,
               hand_present: bool | None = None) -> BookObservation:
        obs = BookObservation()
        if frame is None or frame.size == 0:
            return obs

        skin = skin_mask(frame)
        crop = None
        if self.roi is not None:
            x0, y0, x1, y1 = self.roi
            crop = frame[y0:y1, x0:x1]
        gray, reference, offset = self._detect_crop(frame)
        quad = _largest_book_contour(
            gray, reference=reference, border=6 if self.roi is not None else 0,
            allow_edge=False)
        if quad is None and crop is not None:
            quad = _cream_book_quad(crop, border=6)
            if quad is not None and _is_projection_panel(quad):
                # 奶油色兜底最容易把灰垫板/亮边认成书；与其它检测路径同口径排除。
                quad = None
        if quad is None and crop is not None:
            quad = _edge_book_quad(gray, border=6)
            if quad is not None and _is_projection_panel(quad):
                quad = None
        if quad is not None and offset != (0, 0):
            quad = quad + np.array(offset, dtype=np.float32)

        # 遮挡用「最后一次可信的四角」判定：手贴在书边时会把新检出的轮廓
        # 一起撑大，拿被撑大的四角去证明"手在书外"是自证不清的。
        ref = self.last_quad if self.last_quad is not None else quad
        obs.occluded = (ref is not None
                        and occlusion_ratio_from_mask(skin, ref) >= C.OCCLUSION_OUTSIDE_RATIO)

        hand_on_last = False
        # 只有"刚刚还检出过书"才允许按手遮挡冻结四角。旧实现不检查
        # last_quad_t 新鲜度，且冻结时把 last_quad_t 重置为 now：书推走后
        # 手（或肤色图形）落在旧书区域内就会被永久当成"书还在"，
        # 探索态里直接触发 book_back_stable → 提前退出（sim_camera full 复现）。
        # hand_present=False 是调用方"这一帧明确没检出手"：此时肤色像素只能
        # 来自暖色垫板/插画，不能再拿它冻结书页（真机无书时的自锁环）。
        quad_fresh = (self.last_quad_t is not None
                      and now - self.last_quad_t <= C.T_QUAD_HOLD)
        if (quad is None and self.last_quad is not None
                and hand_present is not False and skin.any() and quad_fresh):
            inner = np.zeros(skin.shape, np.uint8)
            cv2.fillPoly(inner, [np.asarray(self.last_quad, np.int32)], 255)
            inside_px = np.count_nonzero(skin & inner)
            hand_on_last = inside_px >= max(20.0, quad_area(self.last_quad) * 0.0005)

        held_quad = False
        if quad is None:
            # 轮廓消失但手仍压在最后可信书页内时按持续遮挡冻结，手离开再超时释放。
            if hand_on_last:
                quad = self.last_quad
                held_quad = True
                self.last_quad_t = now
                obs.occluded = True
            elif (self.last_quad is not None and self.last_quad_t is not None
                    and now - self.last_quad_t <= C.T_QUAD_HOLD):
                quad = self.last_quad
                held_quad = True
            else:
                self._change_since = None
                self._stable_quad = None      # 书真不见了：清空稳定器，回来即重新播种
                self._quad_outlier_run = 0
                return obs
        else:
            self.last_quad_t = now
            if obs.occluded and self.last_quad is not None:
                quad = self.last_quad   # 手挡住时冻结几何，别让四角跟着手跑

        # 时域稳定：单帧轮廓抖动大（静置书 p95 87px），warp/指读命中都吃这份
        # 几何，先 EMA 融合再用。保持/冻结帧喂回的已是稳定值，融合后不变。
        quad = self._stabilize_quad(quad, frame.shape)

        obs.found = True
        obs.quad = quad
        area_px = quad_area(quad)
        obs.area_m2 = area_px / (C.CAM_PX_PER_M ** 2)
        obs.area_ratio = area_px / float(frame.shape[0] * frame.shape[1])
        obs.center_px = (float(quad[:, 0].mean()), float(quad[:, 1].mean()))

        warped = warp_page(frame, quad)
        obs.warped = warped
        if not held_quad and not has_page_content(warped):
            # 外框像书但内部没有页面内容（真机灰垫/投影框）：不能交给 OCR/VLM。
            # 不再用 occluded/hand_present 跳过这项检查——无书时垫板上的投影
            # 会让肤色/遮挡信号失真，跳过等于把投影当书页，形成"找书→书放好了
            # →想去想象"的自激循环。真有手压书时页心仍有纸面/插画，能通过。
            # 清掉几何保持，避免空垫在 T_QUAD_HOLD 内反复“复活”。
            obs.found = False
            self.last_quad = None
            self.last_quad_t = None
            self._stable_quad = None
            self._change_since = None
            return obs
        # 帧质量按整幅相机画面评估，不用矫正后的页图：
        # 拉普拉斯方差反映的是高频细节，儿童绘本整页大色块时页图几乎没有高频，
        # 即使对焦完美也会被判成“模糊”。文档 S1 的 BLUR_LAPVAR_MIN 本来也是
        # 抓帧质量口径（整帧），对焦失效时桌面、书边一起变糊，仍然能被检出。
        obs.blur = blur_score(frame)
        obs.blurry = obs.blur < C.BLUR_LAPVAR_MIN

        sig = page_signature(warped)
        sig_c = page_signature_center(warped)
        diff = page_diff(self.last_signature, sig, align=True)
        diff_c = page_diff(self.last_signature_center, sig_c, align=True)
        self.last_diff_center = diff_c
        obs.page_diff = diff
        obs.signature = sig

        if obs.blurry:
            self._change_since = None
            obs.page_changed = False
            return obs

        if obs.occluded:
            # 加载动画/提示语正在投到书页上：先吸收，别让它触发翻页。
            # 否则加载层每变一次就请求一次新页，inflight 永远不结束。
            if now < self._absorb_until:
                self._remember(sig, warped, quad, now)
                self._change_since = None
                obs.page_changed = False
                return obs
            # 手扶着书边时 obs.occluded 会长期为真。旧逻辑直接 return，翻页永远
            # 判不出来。现在按“手是否真的在画面里”分层：
            #   hand_present=False：没有手，肤色来自书封/插画 -> 不阻断翻页；
            #   hand_present=True 且 bbox 中心压到书页中央 -> 手掌盖住内容，暂停；
            #   hand_present=True 但手在书边 -> 用中央签名继续判翻页；
            #   None（旧调用/测试）-> 保持旧的“遮挡即暂停”语义。
            if hand_present is False:
                self.last_center_occlusion = 0.0
                # 不 return：继续走普通整页 diff（没有手，不需要中央裁剪）
            elif hand_present is None:
                self._change_since = None
                obs.page_changed = False
                return obs
            else:
                if _bbox_center_in_quad(hand_bbox, quad):
                    self.last_center_occlusion = 1.0
                    self._change_since = None
                    obs.page_changed = False
                    return obs
                self.last_center_occlusion = 0.0
                if self.last_signature_center is None:
                    self._remember(sig, warped, quad, now)
                    obs.page_changed = False
                    return obs
                thr = self.page_threshold
                if thr is None and self.gate is not None and diff is not None:
                    self.gate.push(diff)
                    thr = self.gate.threshold() or self.gate.provisional()
                self.page_threshold = thr
                if diff_c is not None and thr is not None and diff_c >= thr:
                    if self._change_since is None:
                        self._change_since = now
                    elif now - self._change_since >= C.T_PAGE_STABLE / 1000.0:
                        self._change_since = None
                        if (not self._hash_far_enough(warped)
                                or self._feature_same_page(warped)):
                            # 哈希相近或 ORB 判同页：曝光/投影/失焦/手边扰动，
                            # 不是翻页。刷新基准吸收当前光照，不再累积误报。
                            self._remember(sig, warped, quad, now)
                            obs.page_changed = False
                        elif now - self._last_change_t >= 1.0:
                            obs.page_changed = True
                            self._last_change_t = now
                            self._remember(sig, warped, quad, now)
                        else:
                            obs.page_changed = False
                else:
                    self._change_since = None
                    obs.page_changed = False
                return obs

        if now < self._absorb_until:
            self._remember(sig, warped, quad, now)
            self._change_since = None
            obs.page_changed = False
            return obs

        # 阈值来源：固定值，或自适应 gate（双峰未形成时用鲁棒上界兜底）
        thr = self.diff_threshold
        if thr is None and self.gate is not None and diff is not None:
            self.gate.push(diff)
            thr = self.gate.threshold() or self.gate.provisional()
        self.page_threshold = thr

        if diff is None or thr is None:
            # 首次出现，或还没形成可信阈值：只更新基准，不判翻页
            self._remember(sig, warped, quad, now)
            self._change_since = None
            return obs

        if diff >= thr:
            if self._change_since is None:
                self._change_since = now
            elif now - self._change_since >= C.T_PAGE_STABLE / 1000.0:
                self._change_since = None
                if (not self._hash_far_enough(warped)
                        or self._feature_same_page(warped)):
                    # 哈希相近或 ORB 判同页：曝光/投影/失焦/手边扰动，
                    # 不是翻页。刷新基准吸收当前光照，不再累积误报。
                    self._remember(sig, warped, quad, now)
                    obs.page_changed = False
                elif now - self._last_change_t >= 1.0:
                    obs.page_changed = True
                    self._last_change_t = now
                    self._remember(sig, warped, quad, now)
                else:
                    obs.page_changed = False
            else:
                obs.page_changed = False
        else:
            self._change_since = None
            obs.page_changed = False
            self._remember(sig, warped, quad, now)

        return obs

    def _hash_far_enough(self, warped) -> bool:
        """页图 dHash 与基准差得够远才算换了页；阈值 0 时完全旁路。"""
        need = int(getattr(C, "PAGE_HASH_MIN_DIFF", 0) or 0)
        if need <= 0 or warped is None or self._last_page_hash is None:
            return True
        try:
            dist = (int(page_hash(warped), 16)
                    ^ int(self._last_page_hash, 16)).bit_count()
        except (TypeError, ValueError):
            return True
        return dist >= need

    def _feature_same_page(self, warped) -> bool:
        """ORB 内容复核：判定当前帧与基准是不是同一物理页（光影/失焦扰动）。"""
        self.last_feature_inliers = None
        if not getattr(C, "PAGE_FEATURE_GUARD", 0):
            return False
        try:
            inl = page_feature_inliers(self.last_warped, warped)
        except Exception:
            return False
        self.last_feature_inliers = inl
        return inl >= int(getattr(C, "PAGE_FEATURE_MIN_INLIERS", 40) or 40)

    def _remember(self, sig, warped, quad, now: float | None = None):
        """把当前帧记为新的比较基准。"""
        self.last_signature = sig
        self.last_signature_center = (page_signature_center(warped)
                                      if warped is not None else None)
        if warped is not None and getattr(warped, "size", 0):
            self._last_page_hash = page_hash(warped)
        self.last_warped = warped
        self.last_warped_t = now if now is not None else self.last_warped_t
        self.last_quad = quad
        if warped is not None and getattr(warped, "size", 0):
            if (self._recent
                    and self._recent[-1][1].shape != warped.shape):
                self._recent.clear()
            self._recent.append((self.last_warped_t or 0.0, warped))
            max_n = max(1, int(getattr(C, "CAPTURE_RECENT_N", 5)))
            if len(self._recent) > max_n:
                del self._recent[:-max_n]

    def snapshot_best(self, not_before: float | None = None) -> np.ndarray | None:
        """从最近稳定帧里挑最清晰的一帧（或中值融合）；失败回退 snapshot。"""
        if (getattr(C, "CAPTURE_FUSION", "select").lower() == "off"
                or not self._recent):
            return self.snapshot(not_before)
        from . import frame_fusion
        items = [(t, img) for t, img in self._recent
                 if not_before is None or t >= not_before]
        if not items:
            return self.snapshot(not_before)
        best = frame_fusion.fuse(items)
        return best if best is not None else self.snapshot(not_before)

    def snapshot(self, not_before: float | None = None) -> np.ndarray | None:
        """最近一次稳定的书页矫正图（用于重跑页档案）。

        not_before 给定时，只返回该时刻之后观测到的帧；新会话开始前留下的
        旧图不满足条件，调用方应等待下一帧（B02）。
        """
        if self.last_warped is None:
            return None
        if (not_before is not None
                and (self.last_warped_t is None
                     or self.last_warped_t < not_before)):
            return None
        return self.last_warped

    def reset_page(self):
        """强制把当前页当成新页（/api/regen 或手动重识别时用）。"""
        self.last_signature = None
        self._change_since = None


# ---------- 页身份与多页缓存 ----------

def page_hash(image: np.ndarray) -> str:
    """书页内容的 dHash（与能力层 page_id_from_image 同口径）。

    同一页每次抓帧的 JPEG 字节不同，不能用文件 MD5；dHash 对曝光/压缩的
    小变化不敏感，换一本书也会自然得到不同的 id，不会串页。
    """
    gray = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            if image.ndim == 3 else image)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return f"{value:016x}"


def hash_image_file(path: str | Path) -> str | None:
    raw = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    return page_hash(img)


@dataclass
class PageProfile:
    """投影端缓存的页档案摘要（不含大图，只有讲述/锚点/配音路径）。"""

    page_id: str
    objects: list[dict] = field(default_factory=list)
    characters: list[dict] = field(default_factory=list)  # [{name,desc}]，无 bbox
    story: str = ""
    text: str = ""                 # 页面原文（"读这一页"/拼音卡片只认它）
    open_question: str = ""        # 读后开放小问题（随页档案一起缓存）
    audio_path: str | None = None
    book: str = ""                 # 书标识（可选，仅用于统计/分组）


class PageStore:
    """多本书、多页档案的 LRU 缓存。

    为什么投影端还要自己缓存：能力层按 dHash 持久化档案，但每次翻回去仍要
    走一趟 HTTP/direct 和 JSON 反序列化；S3/S5 会被这几十~几百毫秒拖慢。
    本地 LRU 命中就能立刻恢复讲述与锚点，失败/未命中再回落能力层。
    容量 = PAGE_CACHE_N × PAGE_CACHE_BOOKS，换书不会把上一本的最近页挤掉。
    """

    def __init__(self, capacity: int | None = None):
        self.capacity = int(capacity or C.PAGE_CACHE_N * C.PAGE_CACHE_BOOKS)
        self._items: "OrderedDict[str, PageProfile]" = OrderedDict()

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, page_id: str) -> bool:
        return page_id in self._items

    def put(self, profile: PageProfile) -> PageProfile:
        if not isinstance(profile, PageProfile):
            raise TypeError("PageStore.put 需要 PageProfile")
        self._items.pop(profile.page_id, None)
        self._items[profile.page_id] = profile
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)
        return profile

    def get(self, page_id: str) -> PageProfile | None:
        p = self._items.get(page_id)
        if p is not None:
            self._items.move_to_end(page_id)
        return p

    def ids(self) -> list[str]:
        """按最近使用排序（旧 → 新）。"""
        return list(self._items.keys())

    def books(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for page_id, p in self._items.items():
            out.setdefault(p.book or "default", []).append(page_id)
        return out

    def clear(self):
        self._items.clear()


def save_image(image: np.ndarray, path: str | Path) -> Path:
    """用 imencode 写盘，兼容 Windows 中文路径。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(path.suffix or ".jpg", image)
    if not ok:
        raise RuntimeError(f"图片编码失败: {path}")
    buf.tofile(str(path))
    return path
