"""送 I2V 前把页面文字修掉：文字是画面崩坏的最大来源。

为什么必须去掉
--------------
实测（nihaochi_p008）：整页文字在生成中被重绘成模糊色块，到 f79 干脆糊成
一片马赛克——这是最刺眼的失败模式，比角色变形更难接受。原因很直接：文字是
高频、低冗余的符号，扩散模型重建不出字形，只能给出"像字的纹理"。

用户已明确允许去掉文字以保证画面效果。

怎么检测
--------
**只用 OCR 的检测框，不用形态学**。一开始加了一层形态学兜底（黑帽 + 水平闭运算
抓"细长深色笔画行"），实测把甲龙背上的深色背刺当成文字行，整块填成背景色，
直接把角色挖掉一大块——比留文字更糟。绘本插画里的毛发、鳞片、栅栏、屋瓦都符合
"细长深色"的特征，纯几何特征无法与文字行区分。OCR 是语义检测，不会犯这种错，
漏检的代价只是"少去几个字"，可以接受。

置信度门槛 0.6：低于此值的输出多是画面细节误检（实测甲龙身上的花纹被认成
"#"和"D"，conf 0.38/0.57），处理它们等于破坏插画。

怎么修
------
曾经是"合并 OCR 框 → 整块填纸色"，遇到斜向水印时外接矩形横跨大片插画，
页面上会留下整块纯色白斑（2026-11-15 用户在 p3 上实测否决）。

现在是按 **OCR 原始四边形** 做 mask，逐框裁一块带上下文的局部图送 LaMa
修复（512 输入，修完缩回原尺寸再羽化贴回）。局部裁切保证插画分辨率不被
整页缩放拖糊；四边形 mask 只覆盖真正的文字像素，不再出现矩形色块。
面积小于 0.15% 页面的小字只做笔画级 inpaint，省时且完全不动框内插画。
LaMa 模型缺失或推理失败时整体退化为笔画级 inpaint，**绝不整块填色**。
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

_OCR = None
_LAMA = None
_LAMA_FAILED = False

# 单框面积超过页面这个比例才走 LaMa；小字用笔画级 inpaint 足够且更保真
_LAMA_AREA_RATIO = 0.0015
_LAMA_INPUT = 512


def _ocr():
    """RapidOCR 单例——每次构造约 1 s，批处理时不能反复建。"""
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR(box_thresh=0.25, text_score=0.3, unclip_ratio=1.9)
    return _OCR


def _ocr_quads(img, min_conf: float = 0.6) -> list[np.ndarray]:
    """OCR 检测框 → 原始四边形（N×2 像素坐标）。失败返回空列表。"""
    import cv2

    try:
        res, _ = _ocr()(img)
    except Exception as exc:
        print(f"[notext] OCR 不可用：{exc}")
        return []
    out: list[np.ndarray] = []
    for item in res or []:
        pts, conf = item[0], (item[2] if len(item) > 2 else 1.0)
        if float(conf) < min_conf:
            continue
        q = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
        if len(q) < 3:
            continue
        x, y, w, h = cv2.boundingRect(q.astype(np.int32))
        if w >= 8 and h >= 8:
            out.append(q.astype(np.int32))
    return out


def _ocr_boxes(img, min_conf: float = 0.6) -> list[tuple[int, int, int, int]]:
    """OCR 检测框 → (x, y, w, h)，保留给外部脚本使用。"""
    import cv2

    return [cv2.boundingRect(q) for q in _ocr_quads(img, min_conf)]


def _morph_boxes(img) -> list[tuple[int, int, int, int]]:
    """形态学兜底：黑帽突出深色细笔画，水平闭运算连成行。"""
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 3))
    bh = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, k)
    _, binary = cv2.threshold(bh, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    closed = cv2.morphologyEx(
        binary, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (30, 2)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed, 8)
    H, W = gray.shape
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if w < max(40, W * 0.04) or not (8 <= h <= max(20, H * 0.05)):
            continue
        if area < 150 or w / max(h, 1) < 3:
            continue
        # 纯色块边缘/边框会被黑帽选中，用"填充率"排掉：文字行填充率低
        if area / max(w * h, 1) > 0.62:
            continue
        out.append((int(x), int(y), int(w), int(h)))
    return out


def _stroke_mask(img, quads: list[np.ndarray], dilate: int = 3) -> np.ndarray:
    """只在文字框内找笔画：自适应阈值 + 与框内主色差门控。

    大面积整块 mask 会把插画一起修糊，这里只覆盖真正的笔画像素，
    框内的插画/纸纹原样保留。
    """
    import cv2

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    adap = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                 cv2.THRESH_BINARY_INV, 15, 8)
    m = np.zeros(gray.shape, np.uint8)
    for q in quads:
        x, y, w, h = cv2.boundingRect(q)
        roi = img[y:y + h, x:x + w]
        if not roi.size:
            continue
        med = np.median(roi.reshape(-1, 3), axis=0)
        diff = np.abs(roi.astype(np.int16) - med.astype(np.int16)).max(axis=2)
        local = ((adap[y:y + h, x:x + w] > 0) & (diff > 18)).astype(np.uint8) * 255
        qm = np.zeros((h, w), np.uint8)
        cv2.fillPoly(qm, [q - [x, y]], 255)
        m[y:y + h, x:x + w] = np.maximum(
            m[y:y + h, x:x + w], cv2.bitwise_and(local, qm))
    return cv2.dilate(m, np.ones((dilate, dilate), np.uint8), iterations=1)


def _lama_session():
    """LaMa ONNX 单例；模型缺失/加载失败返回 None（调用方退笔画级）。"""
    global _LAMA, _LAMA_FAILED
    if _LAMA is not None or _LAMA_FAILED:
        return _LAMA
    if os.getenv("PAGE_INPAINT", "1").strip().lower() in ("0", "false", "off", "no"):
        _LAMA_FAILED = True
        return None
    path = Path(os.getenv("PAGE_INPAINT_MODEL", "").strip()
                or Path(__file__).resolve().parents[2] / "models" / "lama" / "lama_fp32.onnx")
    if not path.exists():
        print(f"[notext] 缺 LaMa 模型 {path}，退笔画级修复")
        _LAMA_FAILED = True
        return None
    try:
        import onnxruntime as ort
        avail = ort.get_available_providers()
        prov = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider")
                if p in avail]
        _LAMA = ort.InferenceSession(str(path), providers=prov or None)
    except Exception as exc:                          # noqa: BLE001
        print(f"[notext] LaMa 加载失败：{exc}")
        _LAMA_FAILED = True
    return _LAMA


def _inpaint_quad(img: np.ndarray, quad: np.ndarray, pad: int = 5):
    """裁局部 → LaMa 修复 → 缩回原尺寸 → 羽化贴回。失败返回 None。"""
    import cv2

    sess = _lama_session()
    if sess is None:
        return None
    H, W = img.shape[:2]
    x, y, w, h = cv2.boundingRect(quad)
    side = float(max(w, h))
    # 上下文按框尺寸的 55% 取，最少 48 px；方形裁切保证 LaMa 不拉伸
    half = int(round(side * (0.5 + 0.55) + 48))
    cx, cy = x + w / 2.0, y + h / 2.0
    x0, x1 = max(0, int(cx - half)), min(W, int(cx + half))
    y0, y1 = max(0, int(cy - half)), min(H, int(cy + half))
    crop = img[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]
    if ch < 8 or cw < 8:
        return None

    mask = np.zeros((ch, cw), np.uint8)
    cv2.fillPoly(mask, [quad - np.array([x0, y0])], 255)
    if pad > 0:
        mask = cv2.dilate(mask, np.ones((pad, pad), np.uint8), iterations=1)

    im = cv2.resize(crop, (_LAMA_INPUT, _LAMA_INPUT),
                    interpolation=cv2.INTER_LINEAR)
    mk = cv2.resize(mask, (_LAMA_INPUT, _LAMA_INPUT),
                    interpolation=cv2.INTER_NEAREST)
    names = [i.name for i in sess.get_inputs()]
    # 该 ONNX 输入 RGB 0-1，输出 0-255 RGB
    im_t = (im[:, :, ::-1].astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    mk_t = (mk.astype(np.float32) / 255.0)[None, None]
    out = sess.run(None, {names[0]: im_t, names[1]: mk_t})[0][0]
    out = np.clip(out, 0, 255).astype(np.uint8).transpose(1, 2, 0)[:, :, ::-1]
    out = cv2.resize(out, (cw, ch), interpolation=cv2.INTER_LINEAR)

    a = (cv2.GaussianBlur(mask, (9, 9), 0).astype(np.float32) / 255.0)[..., None]
    res = img.copy()
    res[y0:y1, x0:x1] = (crop.astype(np.float32) * (1 - a)
                         + out.astype(np.float32) * a)
    return np.clip(res, 0, 255).astype(np.uint8)


def strip_text(src: str | Path, dst: str | Path | None = None,
               pad: int = 5) -> tuple[str, int]:
    """修掉页面文字，返回 (输出路径, 处理的文字块数)。

    失败时原样返回输入路径，调用方无需特殊处理。
    """
    import cv2

    src = Path(src)
    if not src.exists():
        return str(src), 0
    img = cv2.imread(str(src))
    if img is None:
        return str(src), 0

    quads = _ocr_quads(img)
    if not quads:
        return str(src), 0

    H, W = img.shape[:2]
    page_area = float(H * W)
    small, big = [], []
    for q in quads:
        x, y, w, h = cv2.boundingRect(q)
        (big if (w * h) / page_area >= _LAMA_AREA_RATIO else small).append(q)

    out = img.copy()
    if small:
        out = cv2.inpaint(out, _stroke_mask(out, small), 3, cv2.INPAINT_TELEA)

    done_lama = 0
    for q in big:
        rep = None
        try:
            rep = _inpaint_quad(out, q, pad=pad)
        except Exception as exc:                      # noqa: BLE001
            print(f"[notext] LaMa 局部修复失败，退笔画级：{exc}")
        if rep is None:
            out = cv2.inpaint(out, _stroke_mask(out, [q]), 4, cv2.INPAINT_TELEA)
        else:
            out, done_lama = rep, done_lama + 1

    if dst is None:
        dst = src.with_name(src.stem + "_notext" + src.suffix)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dst), out, [cv2.IMWRITE_JPEG_QUALITY, 95])
    print(f"[notext] 修掉 {len(quads)} 处文字（LaMa {done_lama} / 笔画 "
          f"{len(small) + len(big) - done_lama}）-> {dst.name}")
    return str(dst), len(quads)


def enabled() -> bool:
    return os.getenv("PAGE_STRIP_TEXT", "1").strip().lower() not in (
        "0", "false", "off", "no")
