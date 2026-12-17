"""多帧选帧 / 对齐中值融合（纯逻辑，可离线单测）。

为什么不是“多帧平均”：OCR 对运动、反光、重影极敏感；无对齐的平均常把
字边缘糊掉。默认策略是**选最清晰的一帧**；`median` 仅作为可选去噪，
并且只在同尺寸、已矫正的书页图上做中值，失败自动退回选帧。
"""
from __future__ import annotations

import os

import cv2
import numpy as np

CAPTURE_FUSION = os.getenv("POINTATLAS_CAPTURE_FUSION", "smart").strip().lower()


def _gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def noise_score(img: np.ndarray) -> float:
    """估计高频噪声：与 3×3 中值滤波的残差均值（0~1，越大越脏）。"""
    gray = _gray(img)
    med = cv2.medianBlur(gray, 3)
    return float(np.mean(cv2.absdiff(gray, med))) / 255.0


def sharpness(img: np.ndarray) -> float:
    """去噪后的边缘强度：先轻度高斯抑制传感器噪声，再算 Laplacian。"""
    gray = _gray(img)
    smooth = cv2.GaussianBlur(gray, (5, 5), 1.2)
    return float(cv2.Laplacian(smooth, cv2.CV_64F).var())


def exposure_score(img: np.ndarray) -> float:
    gray = _gray(img)
    mean = float(gray.mean())
    # 过暗/过曝都惩罚；中间调给 1.0。
    return max(0.0, 1.0 - abs(mean - 127.5) / 127.5)


def score(img: np.ndarray) -> float:
    """清晰度 × 曝光 × 噪声惩罚；避免“噪点越多 Laplacian 越大”的误选。"""
    noise = noise_score(img)
    return sharpness(img) * (0.5 + 0.5 * exposure_score(img)) / (1.0 + 40.0 * noise)


def select_best(items) -> np.ndarray | None:
    """items: [(t, img)] → 最清晰的一帧；全空返回 None。"""
    best = None
    for _, img in items or []:
        if img is None or getattr(img, "size", 0) == 0:
            continue
        s = score(img)
        if best is None or s > best[0]:
            best = (s, img)
    return None if best is None else best[1]


def smart_pick(items, margin: float = 1.15) -> np.ndarray | None:
    """默认策略：只有“明显更清晰”才换帧，否则用最新帧。

    纯选最高分会在清晰度接近时频繁换到旧帧：旧帧可能对应上一页/手指遮挡，
    而分数只差几个百分点。给最新帧一个 15% 的守门优势，既保留“糊帧时救回来”
    的收益，又避免无意义换帧（离线 A/B 中 select 的平均收益为 0）。
    """
    valid = [(t, img) for t, img in items or []
             if img is not None and getattr(img, "size", 0) > 0]
    if not valid:
        return None
    latest = valid[-1][1]
    best = select_best(valid)
    if best is None or best is latest:
        return latest
    return best if score(best) >= score(latest) * max(1.0, margin) else latest


def align_to(ref: np.ndarray, img: np.ndarray) -> np.ndarray:
    """把 img 以欧氏变换对齐到 ref；失败原样返回（绝不抛给主链路）。"""
    try:
        g1 = _gray(ref)
        g2 = _gray(img)
        h, w = g1.shape[:2]
        # 半分辨率做 ECC，够稳且省时；warp 再放大回原尺寸坐标。
        s = 0.5 if max(h, w) > 480 else 1.0
        if s != 1.0:
            g1s = cv2.resize(g1, (int(w * s), int(h * s)),
                             interpolation=cv2.INTER_AREA)
            g2s = cv2.resize(g2, (int(w * s), int(h * s)),
                             interpolation=cv2.INTER_AREA)
        else:
            g1s, g2s = g1, g2
        warp = np.eye(2, 3, dtype=np.float32)
        crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 1e-4)
        _, warp = cv2.findTransformECC(g1s, g2s, warp, cv2.MOTION_EUCLIDEAN,
                                       crit, None, 5)
        if s != 1.0:
            warp[0, 2] /= s
            warp[1, 2] /= s
        return cv2.warpAffine(img, warp, (w, h),
                              flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_REPLICATE)
    except Exception:                                # noqa: BLE001
        return img


def median_fusion(items) -> np.ndarray | None:
    """同尺寸帧先对齐再逐像素中值；尺寸不一致或不足 3 帧时退回选帧。"""
    frames = [img for _, img in items or [] if img is not None and img.size]
    if len(frames) < 3:
        return select_best(items)
    ref = select_best(items)
    if ref is None:
        return None
    shape = ref.shape
    frames = [f for f in frames if f.shape == shape]
    if len(frames) < 3:
        return select_best(items)
    aligned = [ref] + [align_to(ref, f) for f in frames if f is not ref][:4]
    stack = np.stack(aligned, axis=0)
    return np.median(stack, axis=0).astype(np.uint8)


def fuse(items, mode: str | None = None) -> np.ndarray | None:
    mode = (mode or CAPTURE_FUSION).lower()
    if mode == "off":
        return items[-1][1] if items else None
    if mode == "median":
        return median_fusion(items)
    if mode == "select":
        return select_best(items)
    return smart_pick(items)
