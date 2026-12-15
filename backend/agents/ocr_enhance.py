"""OCR 增强：多帧选帧之后，对低置信度文字 ROI 做 AI 超分/增强，再复识别。

策略（保守，不盲融合）：
1. 先跑一次 RapidOCR，拿到行框与置信度；
2. 只对 score < `POINTATLAS_OCR_SR_MIN_SCORE` 的行做 ROI 处理：
   - 有 `models/sr/super-resolution-10.onnx` 时走 ONNX 超分（3×，仅 Y 通道）；
   - 模型缺失/失败回退 Lanczos 2× + CLAHE + 轻锐化；
3. 复识别 ROI，只有置信度明显提升才替换原行文本（防止模型“脑补字”）。
4. 整页基线为空时，才对整页做一次增强复识别。

开关：
    POINTATLAS_OCR_ENHANCE=auto|off   默认 auto
    POINTATLAS_OCR_SR=roi|off         默认 roi（仅 ROI）
    POINTATLAS_OCR_SR_MIN_SCORE=0.80  低于此分数才超分
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import cv2
import numpy as np

from . import ocr_text

ROOT = Path(__file__).resolve().parents[2]
SR_MODEL = Path(os.getenv(
    "POINTATLAS_OCR_SR_MODEL",
    str(ROOT / "models" / "sr" / "super-resolution-10.onnx")))
ENHANCE = os.getenv("POINTATLAS_OCR_ENHANCE", "auto").strip().lower()
SR_MODE = os.getenv("POINTATLAS_OCR_SR", "off").strip().lower()
SR_MIN_SCORE = float(os.getenv("POINTATLAS_OCR_SR_MIN_SCORE", "0.80"))
# 整页置信度已经很好时不启动 ROI 超分：离线 A/B 显示收益≈0、耗时 +0.8s。
SR_PAGE_SCORE = float(os.getenv("POINTATLAS_OCR_SR_PAGE_SCORE", "0.85"))

_SR = None
_SR_FAIL: str | None = None
_LOCK = threading.Lock()


def sr_available() -> bool:
    return SR_MODEL.is_file()


def _sr_session():
    global _SR, _SR_FAIL
    if _SR is not None:
        return _SR
    if _SR_FAIL:
        raise RuntimeError(_SR_FAIL)
    try:
        import onnxruntime as ort
        _SR = ort.InferenceSession(str(SR_MODEL),
                                   providers=["CPUExecutionProvider"])
    except Exception as exc:                     # noqa: BLE001
        _SR_FAIL = str(exc)
        raise
    return _SR


def _enhance_classic(bgr: np.ndarray, scale: float = 2.0) -> np.ndarray:
    h, w = bgr.shape[:2]
    up = cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))),
                    interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(up, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    up = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)
    blur = cv2.GaussianBlur(up, (0, 0), 1.0)
    return cv2.addWeighted(up, 1.35, blur, -0.35, 0)


def _sr_line(bgr: np.ndarray) -> np.ndarray | None:
    """ONNX 3× 超分单行；固定 224 输入，按比例 pad 后裁回有效区域。"""
    if not sr_available() or SR_MODE == "off":
        return None
    try:
        session = _sr_session()
        h, w = bgr.shape[:2]
        scale = min(224.0 / max(1, w), 224.0 / max(1, h))
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        small = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((224, 224, 3), dtype=np.uint8)
        y0, x0 = (224 - nh) // 2, (224 - nw) // 2
        canvas[y0:y0 + nh, x0:x0 + nw] = small
        gray = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        inp = gray[None, None, :, :]
        name = session.get_inputs()[0].name
        with _LOCK:
            out = session.run(None, {name: inp})[0][0, 0]
        up = np.clip(out * 255.0, 0, 255).astype(np.uint8)
        up = cv2.cvtColor(up, cv2.COLOR_GRAY2BGR)
        oy, ox = y0 * 3, x0 * 3
        valid = up[oy:oy + nh * 3, ox:ox + nw * 3]
        return valid if valid.size else None
    except Exception as exc:                     # noqa: BLE001
        print(f"[OCR] AI 超分失败，回退经典增强：{exc}")
        return None


def _ocr(bgr: np.ndarray, min_score: float) -> list[dict]:
    return ocr_text.lines(bgr, min_score=min_score)


def _iou(a, b) -> float:
    ax = min(p[0] for p in a); ay = min(p[1] for p in a)
    bx = max(p[0] for p in a); by = max(p[1] for p in a)
    cx = min(p[0] for p in b); cy = min(p[1] for p in b)
    dx = max(p[0] for p in b); dy = max(p[1] for p in b)
    ix = max(0.0, min(bx, dx) - max(ax, cx))
    iy = max(0.0, min(by, dy) - max(ay, cy))
    inter = ix * iy
    union = (bx - ax) * (by - ay) + (dx - cx) * (dy - cy) - inter
    return inter / union if union > 0 else 0.0


def _crop_rect(box, shape) -> tuple[int, int, int, int]:
    xs = [p[0] for p in box]; ys = [p[1] for p in box]
    pad = 4
    x0 = max(0, int(min(xs)) - pad); y0 = max(0, int(min(ys)) - pad)
    x1 = min(shape[1], int(max(xs)) + pad); y1 = min(shape[0], int(max(ys)) + pad)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def lines(image, min_score: float = 0.45) -> list[dict]:
    """增强 OCR；返回与原 `ocr_text.lines` 相同结构。失败回退基线。"""
    if ENHANCE == "off":
        return ocr_text.lines(image, min_score=min_score)
    arr = ocr_text._load(image)
    baseline = _ocr(arr, min_score)
    if not baseline:
        enhanced = _enhance_classic(arr, 1.6)
        return _ocr(enhanced, min_score) or baseline
    if SR_MODE == "off":
        return baseline
    # 整页已经读得不错：直接返回，避免为极少数低分行付 0.8~2s 的 SR 代价。
    scores = [float(r.get("score") or 0.0) for r in baseline]
    if (sum(scores) / len(scores) >= SR_PAGE_SCORE
            and min(scores) >= 0.60):
        return baseline
    out = []
    for row in baseline:
        score = float(row.get("score") or 0.0)
        if score >= SR_MIN_SCORE:
            out.append(row)
            continue
        x, y, w, h = _crop_rect(row.get("box") or [], arr.shape)
        crop = arr[y:y + h, x:x + w]
        if crop.size == 0:
            out.append(row)
            continue
        up = _sr_line(crop) if SR_MODE != "off" else None
        if up is None:
            up = _enhance_classic(crop, 2.0)
        cand = _ocr(up, min_score=0.0)
        best = max(cand, key=lambda r: float(r.get("score") or 0.0),
                   default=None)
        if (best and float(best.get("score") or 0.0) > score + 0.05
                and len(str(best.get("text") or ""))
                >= max(2, int(len(str(row.get("text") or "")) * 0.6))):
            row = {**row, "text": best.get("text") or row.get("text"),
                   "score": float(best.get("score") or score),
                   "sr": "ai" if sr_available() and SR_MODE != "off"
                   else "classic"}
        out.append(row)
    return out


def info() -> dict:
    return {"enhance": ENHANCE, "sr_mode": SR_MODE,
            "sr_available": sr_available(),
            "sr_model": str(SR_MODEL),
            "sr_min_score": SR_MIN_SCORE}
