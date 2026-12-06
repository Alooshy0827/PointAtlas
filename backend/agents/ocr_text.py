"""页面文字 OCR：行级框 → 字级框（供拼音原位注音）。

为什么需要：`pinyin_label` 想把拼音贴在**原印刷字**正上方（小学注音教材那样），
就必须知道每个字在页面上的位置。VLM 只给物件框，拿不到字框，所以这里用 OCR：

- 引擎：`rapidocr-onnxruntime`（onnxruntime CPU，模型随包，不占显存、不联网）；
- 单字级定位：OCR 只给「整行」的四边形。把行矫正成水平条后看墨迹竖向投影，
  以字与字之间的空白缝为界分块，再按字身先验（汉字 1 格、ASCII 半格）把块
  分配给字符。竖排、艺术字、宽字距都跟真实墨迹走，不再"按字数等分再吸附"；
- 输出坐标就是原图像素坐标，直接可以画、可以直接做点击命中。

实测（本机 CPU，1200×800、三行 56 px）：
    引擎加载 0.30 s（进程内只加载一次）；整页识别 0.58 s；行置信度 0.99
"""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from .pinyin_label import HAN_RE, PUNCT

_LOCK = threading.Lock()
_ENGINE = None
_ENGINE_FAIL: str | None = None


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def engine():
    global _ENGINE, _ENGINE_FAIL
    if _ENGINE is not None:
        return _ENGINE
    if _ENGINE_FAIL:
        raise RuntimeError(_ENGINE_FAIL)
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:                     # pragma: no cover - 取决于环境
        _ENGINE_FAIL = f"未安装 rapidocr-onnxruntime：{exc}"
        raise RuntimeError(_ENGINE_FAIL) from exc
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = RapidOCR()
    return _ENGINE


def _load(image) -> np.ndarray:
    from PIL import Image

    if isinstance(image, (str, Path)):
        with Image.open(image) as im:
            return np.asarray(im.convert("RGB"))
    if isinstance(image, Image.Image):
        return np.asarray(image.convert("RGB"))
    return np.asarray(image)


def _is_fullwidth_punct(ch: str) -> bool:
    """中日韩标点占一个字身（全角）。用码位判断，别再靠手写集合。

    早先只列了 `，。！？（）`，`《》` 漏在集合外，落进 0.6 格的兜底分支；
    一行里出现「》、《」之后，后面的字框整体左移，最多漂移整整一格。
    """
    o = ord(ch)
    return (0x3000 <= o <= 0x303F        # 、。《》「」『』【】〜
            or 0xFF00 <= o <= 0xFFEF      # ，！？：；（）ＡＢ
            or ch in "“”‘’…—～·")


def _units(text: str) -> list[float]:
    """逐字的"字身宽度"先验（以 1 个汉字宽为 1.0 格）。

    中文排版里全角标点占满一格。ASCII 一律半格；真正的误差交给
    _snap_cuts 用墨迹校正，但先验必须先对——先验差一整格时，
    吸附的 ±35% 搜索窗根本够不到真正的字缝。
    """
    out = []
    for ch in text:
        if HAN_RE.match(ch):
            out.append(1.0)
        elif ch.isascii():
            out.append(0.5)
        elif _is_fullwidth_punct(ch) or ch in PUNCT:
            out.append(1.0)
        else:
            out.append(0.6)
    return out


def _lerp(p, q, t):
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def _slice(quad, a: float, b: float) -> tuple[int, int, int, int]:
    """在行四边形上取横向 [a,b] 区间，返回其外接矩形。"""
    tl, tr, br, bl = quad[0], quad[1], quad[2], quad[3]
    pts = [_lerp(tl, tr, a), _lerp(tl, tr, b),
           _lerp(bl, br, a), _lerp(bl, br, b)]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, y0 = int(round(min(xs))), int(round(min(ys)))
    x1, y1 = int(round(max(xs))), int(round(max(ys)))
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def split_chars(quad, text: str, gray=None) -> list[dict]:
    """把一行切成逐字框：[{"char","box"}]，box=(x,y,w,h)。

    有 gray（整页灰度图）时走单字级定位：行矫正 → 墨迹竖向投影 → 以字缝
    分块 → 按字身先验分配。没有 gray 时退回纯几何的字身切分，供无图场景用。
    """
    units = _units(text)
    if not text:
        return []
    if gray is not None and len(text) > 1:
        boxes = _glyph_boxes(quad, text, units, gray)
        if boxes is not None:
            return [{"char": ch, "box": b} for ch, b in zip(text, boxes)]
    return _split_by_units(quad, text, units)


def _split_by_units(quad, text: str, units: list[float]) -> list[dict]:
    """按字身比例切分（无图像时的几何估计）。"""
    total = sum(units) or 1.0
    cuts, acc = [0.0], 0.0
    for u in units:
        acc += u
        cuts.append(acc / total)
    return [{"char": ch, "box": _slice(quad, a, b)}
            for ch, a, b in zip(text, cuts[:-1], cuts[1:])]


def _line_homography(quad):
    """行四边形 → 水平条的单应，返回 (M, Minv, W, H)。

    竖排（左边缘明显长于上边缘）时把"沿列方向"当成水平条的字序方向，
    于是横排/竖排共用同一套投影切分。
    """
    q = np.asarray(quad, dtype=np.float64).reshape(4, 2)
    tl, tr, br, bl = q
    top = float(np.linalg.norm(tr - tl))
    left = float(np.linalg.norm(bl - tl))
    vertical = left > top * 1.25
    src = np.array([tl, bl, br, tr] if vertical else [tl, tr, br, bl],
                   dtype=np.float32)
    w, h = (left, top) if vertical else (top, left)
    W, H = max(16, int(round(w))), max(12, int(round(h)))
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]],
                   dtype=np.float32)
    M = cv2.getPerspectiveTransform(src, dst)
    return M, np.linalg.inv(M), W, H


def _ink_runs(strip: np.ndarray, target: int | None = None) -> list[tuple[int, int]]:
    """条带上的墨迹段 [(x0, x1)]，闭区间。

    投影切分会把「川」「小」的笔画间缝也切成段——段数往往多于字数。这里
    不按固定缝宽砍，而是**已知这行有几个字**：反复合并"最窄的缝"，直到
    段数不超过 target。段数正好等于字数时，每条缝就是一个字缝。
    """
    try:
        thr, _ = cv2.threshold(strip, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    except cv2.error:
        return []
    ink = strip <= thr
    if float(np.median(strip)) < 110:      # 黑底白字时墨是亮的那一类
        ink = ~ink
    prof = ink.mean(axis=0)
    if prof.size == 0 or prof.max() <= 0:
        return []

    # 不是"有墨/没墨"的硬阈值，而是把明显低于笔画均值的列算空白，
    # 抗 JPEG 振铃与纸张透印；纯字缝通常 < 2% 的列有墨。
    on = prof >= max(0.015, float(prof.max()) * 0.05)
    runs, start = [], None
    for x, v in enumerate(on):
        if v and start is None:
            start = x
        elif not v and start is not None:
            runs.append((start, x - 1))
            start = None
    if start is not None:
        runs.append((start, len(on) - 1))

    # 已知字数 → 反复合并最窄的笔画缝，直到段数不超过字数
    if not target:
        return runs
    while len(runs) > target:
        gaps = [runs[i + 1][0] - runs[i][1] - 1 for i in range(len(runs) - 1)]
        j = int(np.argmin(gaps))
        runs[j:j + 2] = [(runs[j][0], runs[j + 1][1])]
    return runs


def _boundaries(runs, units: list[float], W: int) -> list[float]:
    """把墨迹段分配给字符，返回 n+1 个字框边界（条带 x 坐标）。"""
    n = len(units)
    if len(runs) == n:
        bounds = [0.0]
        for i in range(n - 1):
            bounds.append((runs[i][1] + runs[i + 1][0]) / 2.0)
        bounds.append(float(W - 1))
    else:
        # 块数与字数不一致（粘连/多笔画块）：按墨量做加权分位插值。
        # 段中心当墨块位置、段长当权重，字身先验给出每个边界的累计占比。
        centers = np.array([(a + b) / 2.0 for a, b in runs], dtype=np.float64)
        weights = np.array([b - a + 1 for a, b in runs], dtype=np.float64)
        cw = np.cumsum(weights) / weights.sum()
        qs = np.cumsum(units)[:-1] / (sum(units) or 1.0)
        bounds = [0.0]
        for q in qs:
            j = int(np.searchsorted(cw, q))
            if j <= 0:
                x = centers[0]
            elif j >= len(centers):
                x = centers[-1]
            else:
                w0, w1 = cw[j - 1], cw[j]
                t = (q - w0) / (w1 - w0) if w1 > w0 else 0.5
                x = centers[j - 1] + (centers[j] - centers[j - 1]) * t
            bounds.append(float(x))
        bounds.append(float(W - 1))

    # 保序 + 最小宽度，避免切出零宽或反向的框
    for k in range(1, len(bounds) - 1):
        lo = bounds[k - 1] + 1.0
        hi = bounds[-1] - (n - k) * 1.0
        bounds[k] = min(max(bounds[k], lo), max(lo, hi))
    return bounds


def _strip_box_to_image(Minv: np.ndarray, x0: float, x1: float,
                        h: int) -> tuple[int, int, int, int]:
    """条带上的 [x0,x1] 全高矩形 → 原图上的外接矩形。"""
    pts = np.array([[x0, 0], [x1, 0], [x1, h - 1], [x0, h - 1]],
                   dtype=np.float64)
    homo = np.hstack([pts, np.ones((4, 1))]) @ Minv.T
    w = homo[:, 2:3]
    w = np.where(np.abs(w) < 1e-12, 1e-12, w)
    q = homo[:, :2] / w
    X0, Y0 = int(round(q[:, 0].min())), int(round(q[:, 1].min()))
    X1, Y1 = int(round(q[:, 0].max())), int(round(q[:, 1].max()))
    return X0, Y0, max(1, X1 - X0), max(1, Y1 - Y0)


def _glyph_boxes(quad, text: str, units: list[float], gray: np.ndarray):
    """单字级定位：返回每个字的 (x,y,w,h)；找不到墨迹时返回 None。"""
    M, Minv, W, H = _line_homography(quad)
    strip = cv2.warpPerspective(gray, M, (W, H), flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_REPLICATE)
    if strip.ndim == 3:
        strip = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    runs = _ink_runs(strip, target=len(units))
    if not runs:
        return None
    bounds = _boundaries(runs, units, W)
    return [_strip_box_to_image(Minv, bounds[i], bounds[i + 1], H)
            for i in range(len(text))]


def lines(image, min_score: float = 0.45) -> list[dict]:
    """识别整页：[{"text","score","box","chars"}]，按从上到下、从左到右排序。"""
    ocr = engine()
    arr = _load(image)
    with _LOCK:
        raw = ocr(arr)
    # RapidOCR 正常返回 (rows, elapse)；失败/换版本时可能给 None 或形状不同，
    # 宁可少一行也不要把整页 OCR 抛崩（它会连带影响原位注音和 VLM 兜底）。
    result = raw[0] if isinstance(raw, (list, tuple)) and raw else None
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY) if arr.ndim == 3 else arr
    out = []
    for item in (result or []):
        try:
            box, text, score = item
        except (TypeError, ValueError):
            continue
        if not isinstance(text, str):
            continue
        text = text.strip()
        if not text:
            continue
        try:
            if score is not None and float(score) < min_score:
                continue
        except (TypeError, ValueError):
            continue
        pts = np.asarray(box, dtype=np.float64).reshape(-1, 2)
        if pts.shape[0] != 4:
            continue
        quad = [(float(p[0]), float(p[1])) for p in pts]
        try:
            chars = split_chars(quad, text, gray)
        except Exception:
            chars = _split_by_units(quad, text, _units(text))
        out.append({"text": text, "score": float(score or 0.0),
                    "box": quad, "chars": chars})
    out.sort(key=lambda d: (min(p[1] for p in d["box"]),
                            min(p[0] for p in d["box"])))
    return out


def info() -> dict:
    return {"engine": "rapidocr-onnxruntime", "available": available(),
            "loaded": _ENGINE is not None}
