"""构图锁定：把长帧数生成中的"相机推拉/漂移"配准回首帧（默认关闭，见下）。

⚠️ 实测结论（2026-11-13，14B/81 帧样片）：本模块对 Wan 的 I2V 输出**无效**，
因此默认关闭（VIDEO_STABILIZE=1 才启用）。

原因不是实现问题，而是诊断结论被推翻：最初看到"角色逐帧放大右移"，
以为是相似变换漂移，于是写了这套 ECC 配准。但实测三项指标：
  * 红色袈裟面积 43362 → 41711（-4%），质心 354.9 → 353.6（不动）
  * 背景四角模板匹配的最佳位置与原始位置完全一致（20,20 / 530,20 / 531,658）
  * 首尾帧灰度差 41.9，但逐帧 LAB 明度显示 f0=232、f10 起稳定在 193~195
说明画面**没有位移**，41.9 的 drift 来自"首帧按原图重建、后续帧整体压暗"的
色调跳变。该问题已由 style_transfer 的 alpha=1.0 解决（41.9 → 5.4）。
ECC 在均匀纸纹上也确实退化为单位矩阵（scale 恒为 1.0000），保留本模块只为
真实相机抖动/翻拍场景备用，不接入主链路。

原始设计说明
------------
以首帧为参考，逐帧估计"缩放+旋转+平移"（partial affine，4 自由度），
然后把每帧 warp 回参考坐标系：

  * 只用**背景像素**参与估计：红色袈裟（角色）被掩掉，避免挥手动作带偏结果；
  * 输出前把参考画面内缩 `crop` 比例再映射，从而不出现 warp 黑边；
  * 对变换序列做时间中值平滑 + 合法性钳制，单帧估计失败时沿用上一帧，
    避免一帧算错导致整体跳变。

角色相对背景的动作（挥手、抬头）不在背景配准里，因此被完整保留。
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np


def enabled() -> bool:
    return (os.getenv("VIDEO_STABILIZE") or "0").strip().lower() not in (
        "0", "false", "off", "no", "")


def _character_mask(img: np.ndarray) -> np.ndarray:
    """红色袈裟区域的掩码（True=角色），用于把角色排除出背景配准。

    绘本里角色穿红色袈裟，HSV 中 H 贴近 0/180 且饱和度高，与米黄纸背景、
    灰绿乌龟区分明显。找不到红色时返回全 False（退化为整帧配准）。
    """
    import cv2
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (0, 90, 60), (14, 255, 255))
    m |= cv2.inRange(hsv, (166, 90, 60), (180, 255, 255))
    if m.sum() == 0:
        return np.zeros(img.shape[:2], np.uint8)
    k = np.ones((25, 25), np.uint8)
    m = cv2.dilate(m, k, iterations=1)          # 膨胀，连手臂/袖子一起掩掉
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k)
    return m


def _estimate(ref_gray, frame_gray, mask, warp_init):
    """ECC 估计 4 自由度相似变换（frame → ref）。失败返回 None。"""
    import cv2
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5)
    warp = warp_init.copy()
    try:
        _, warp = cv2.findTransformECC(
            ref_gray, frame_gray, warp, cv2.MOTION_EUCLIDEAN, criteria,
            mask, 5)
        return warp
    except cv2.error:
        return None


def _sane(M: np.ndarray, w: int, h: int) -> bool:
    """变换是否合理：缩放 0.85~1.20、平移不超过画面 35%。"""
    s = float(np.sqrt(abs(np.linalg.det(M[:, :2]))))
    if not (0.85 <= s <= 1.20):
        return False
    tx, ty = float(M[0, 2]), float(M[1, 2])
    return abs(tx) <= 0.35 * w and abs(ty) <= 0.35 * h


def _smooth(mats: list[np.ndarray], k: int = 5) -> list[np.ndarray]:
    """对变换参数序列做中值平滑（抑制逐帧抖动，保留整体趋势）。"""
    if len(mats) < 3:
        return mats
    arr = np.stack([m.ravel() for m in mats])       # (N, 6)
    pad = k // 2
    padded = np.pad(arr, ((pad, pad), (0, 0)), mode="edge")
    out = np.empty_like(arr)
    for i in range(arr.shape[0]):
        out[i] = np.median(padded[i:i + k], axis=0)
    return [out[i].reshape(2, 3).astype(np.float32) for i in range(arr.shape[0])]


def stabilize_video(video_path: str | Path,
                    out_path: str | Path | None = None,
                    crop: float = 0.06,
                    max_frames: int | None = None) -> str:
    """把视频逐帧配准回首帧构图。失败时原样返回输入路径。"""
    src = Path(video_path)
    if not enabled() or not src.exists():
        return str(src)
    try:
        import cv2
    except Exception as exc:
        print(f"[stab] 跳过（缺 cv2：{exc}）")
        return str(src)

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return str(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    w, h = w - w % 2, h - h % 2

    frames: list[np.ndarray] = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(cv2.resize(f, (w, h)) if f.shape[1] != w
                      else f)
        if max_frames and len(frames) >= max_frames:
            break
    cap.release()
    if len(frames) < 3:
        return str(src)

    ref = frames[0]
    ref_gray = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    mask = _character_mask(ref)
    bg = cv2.bitwise_not(mask) if mask.sum() else np.full((h, w), 255, np.uint8)
    # ECC 要求 mask 为单通道 uint8 且非零处参与计算
    bg = (bg > 0).astype(np.uint8)

    mats: list[np.ndarray] = []
    init = np.eye(2, 3, dtype=np.float32)
    prev = init.copy()
    fail = 0
    for i in range(len(frames)):
        if i == 0:
            mats.append(init.copy())
            continue
        g = cv2.cvtColor(frames[i], cv2.COLOR_BGR2GRAY)
        M = _estimate(ref_gray, g, bg, prev)
        if M is None or not _sane(M, w, h):
            fail += 1
            M = prev.copy()          # 失败沿用上一帧，保证连续
        mats.append(M.astype(np.float32))
        prev = M.astype(np.float32)

    mats = _smooth(mats, k=5)

    # 输出用"参考画面内缩 crop"的区域，这样 warp 后不留黑边
    zoom = 1.0 / max(0.5, 1.0 - 2 * crop)
    C = np.array([[zoom, 0, (w - w * zoom) / 2],
                  [0, zoom, (h - h * zoom) / 2],
                  [0, 0, 1]], dtype=np.float32)

    if out_path is None:
        out_path = src.with_name(src.stem + "_stab.mp4")
    out_path = Path(out_path)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    vw = cv2.VideoWriter(str(out_path), fourcc, fps, (w, h))
    for i, f in enumerate(frames):
        M3 = np.vstack([mats[i], [0, 0, 1]])
        M = (C @ M3)[:2]
        vw.write(cv2.warpAffine(f, M, (w, h), flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_REPLICATE))
    vw.release()

    print(f"[stab] 配准 {len(frames)} 帧（失败 {fail} 帧沿用上帧）-> {out_path.name}")
    return str(out_path)


def drift_score(video_path: str | Path) -> float:
    """首尾帧灰度平均绝对差，越小说明构图越稳。"""
    import cv2
    cap = cv2.VideoCapture(str(video_path))
    ok, first = cap.read()
    if not ok:
        cap.release()
        return -1.0
    last = first
    while True:
        ok, f = cap.read()
        if not ok:
            break
        last = f
    cap.release()
    a = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY).astype(np.float32)
    b = cv2.cvtColor(last, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    return round(float(np.abs(a - b).mean()), 3)
