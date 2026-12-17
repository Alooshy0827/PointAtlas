"""离线 OCR 测试，测量合成字卡在不同清晰度和亮度下的字符错误率。

运行 python -m tools.deep_ocr，追加 --books 可检查真实 PDF。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from tools._console import harden_stdio
from backend.agents import ocr_text
from tools.sim_books import BOOK_PX_H, HAN_RE, PAGE_BOOK_W, cer, fit, open_pdfs, render

ROOT = Path(__file__).resolve().parent.parent
FONT = "C:/Windows/Fonts/msyh.ttc"
# 内容安全的中性儿童短句（自造，非任何受版权保护文本），含纯中文与中英数混排。
GT_LINES = [
    "小猫钓鱼。今天天气真好。",
    "我们一起去公园玩。",
    "树上有一只小鸟。",
    "ABC 123 你好世界",
]
GT_TEXT = "".join(GT_LINES)


def make_card(lines, font_px=64, w=1100, h=760, bg=255, fg=0):
    """渲染一张已知文字卡，返回 (RGB numpy, 精确 ground truth 串)。"""
    img = Image.new("RGB", (w, h), (bg, bg, bg))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, font_px)
    y = 60
    for ln in lines:
        d.text((60, y), ln, font=font, fill=(fg, fg, fg))
        y += font_px + 40
    return np.asarray(img), "".join(lines)


def _ocr(arr):
    t0 = time.perf_counter()
    rows = ocr_text.lines(arr)
    dt = time.perf_counter() - t0
    hyp = "".join(r["text"] for r in rows)
    scores = [r["score"] for r in rows]
    # CER 去空白：中文 OCR 不还原排版空格，按字符比对才公平
    ref = "".join(GT_TEXT.split())
    hyp_ns = "".join(hyp.split())
    return {
        "cer": round(cer(ref, hyp_ns), 4),
        "hyp": hyp,
        "n_lines": len(rows),
        "mean_score": round(float(np.mean(scores)), 4) if scores else 0.0,
        "ms": round(dt * 1000, 1),
    }


def _degrade(arr, kind, level):
    """按低清相机的真实退化方式加重一项。返回退化后的 RGB 图。"""
    h, w = arr.shape[:2]
    if kind == "downscale":
        nw = max(80, int(w * level))
        small = cv2.resize(arr, (nw, int(h * level)), interpolation=cv2.INTER_AREA)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    if kind == "blur":
        k = int(level) * 2 + 1
        return cv2.GaussianBlur(arr, (k, k), level)
    if kind == "noise":
        n = np.random.default_rng(0).normal(0, level, arr.shape)
        return np.clip(arr.astype(np.float32) + n, 0, 255).astype(np.uint8)
    if kind == "bright":
        return np.clip(arr.astype(np.float32) * level, 0, 255).astype(np.uint8)
    if kind == "contrast":
        return np.clip((arr.astype(np.float32) - 128) * level + 128, 0, 255).astype(np.uint8)
    if kind == "persp":
        j = level
        src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        dst = src + np.float32([[j, j], [-j, j * 0.5], [j * 0.5, -j], [-j, -j * 0.5]])
        M = cv2.getPerspectiveTransform(src, dst)
        return cv2.warpPerspective(arr, M, (w, h), borderValue=(255, 255, 255))
    return arr


# 退化轴：(名称, [level...])，level 语义见 _degrade
SWEEP = [
    ("downscale", [1.0, 0.6, 0.4, 0.3, 0.2]),   # 1.0=1100px 宽，0.2=220px
    ("blur", [0.0, 1.0, 2.0, 3.0, 4.0]),         # 高斯 σ
    ("noise", [0.0, 5.0, 12.0, 25.0]),           # 高斯噪声 std
    ("bright", [1.0, 0.7, 0.5, 0.35]),           # 亮度乘子（环境光不足）
    ("contrast", [1.0, 0.7, 0.5, 0.35]),         # 对比度
    ("persp", [0, 20, 50, 90]),                  # 透视抖动 px（俯拍倾斜）
]


def synth(out: Path):
    print("==== A. 合成已知字卡基线 ====")
    if not ocr_text.available():
        print("  rapidocr 不可用，跳过 OCR 探针")
        return None
    card, gt = make_card(GT_LINES)
    Image.fromarray(card).save(out / "ocr_card_clean.png")
    base = _ocr(card)
    print(f"  干净字卡 {card.shape[1]}x{card.shape[0]}：CER={base['cer']} "
          f"行数={base['n_lines']} 置信={base['mean_score']} 耗时={base['ms']}ms")
    print(f"  识别='{base['hyp']}'")
    # 字级框质量（供拼音原位注音）：空框率 / 是否保序
    rows = ocr_text.lines(card)
    n_char = n_empty = 0
    for r in rows:
        for cb in r["chars"]:
            n_char += 1
            x, y, w, h = cb["box"]
            if w <= 1 or h <= 1:
                n_empty += 1
    base["char_boxes"] = n_char
    base["empty_box_rate"] = round(n_empty / max(1, n_char), 4)
    print(f"  字框 {n_char} 个，空框率={base['empty_box_rate']}")

    print("==== B. 退化扫描（低清相机 operating envelope）====")
    sweep = {}
    for kind, levels in SWEEP:
        row = []
        for lv in levels:
            deg = _degrade(card, kind, lv)
            m = _ocr(deg)
            row.append({"level": lv, **m})
        sweep[kind] = row
        cells = "  ".join(f"{r['level']}→CER{r['cer']:.2f}" for r in row)
        print(f"  {kind:10s} {cells}")
    Image.fromarray(_degrade(card, "downscale", 0.3)).save(out / "ocr_card_downscale0.3.png")
    return {"baseline": base, "sweep": sweep, "gt": gt}


def books(out: Path, per_book=2):
    print("==== C. 真实 PDF 书页（organizer 样本）====")
    pdfs = open_pdfs()
    if not pdfs:
        print("  未找到 organizer PDF，跳过")
        return None
    import pypdfium2 as pdfium
    res = []
    for label, path in pdfs[:3]:
        doc = pdfium.PdfDocument(path)
        # 抽中间一页（避开封面），渲染到单页样本分辨率
        idx = len(doc) // 2
        img = fit(render(doc, idx, 800), (PAGE_BOOK_W, BOOK_PX_H))
        arr = np.asarray(img)
        t0 = time.perf_counter()
        rows = ocr_text.lines(arr)
        dt = (time.perf_counter() - t0) * 1000
        scores = [r["score"] for r in rows]
        n_han = sum(1 for r in rows for ch in r["text"] if HAN_RE.match(ch))
        rec = {"book": label, "page": idx, "n_lines": len(rows), "n_han": n_han,
               "mean_score": round(float(np.mean(scores)), 4) if scores else 0.0,
               "ms": round(dt, 1)}
        res.append(rec)
        print(f"  {label} p{idx}: 行={rec['n_lines']} 汉字={n_han} "
              f"置信={rec['mean_score']} 耗时={rec['ms']}ms")
        img.save(out / f"ocr_book_{label}_p{idx}.png")
        doc.close()
    return res


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--books", action="store_true", help="追加真实 PDF 书页统计")
    ap.add_argument("--out", default="data/diag")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    report = {"synth": synth(out)}
    if a.books:
        report["books"] = books(out)
    p = out / "deep_ocr.json"
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[deep_ocr] 报告 -> {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
