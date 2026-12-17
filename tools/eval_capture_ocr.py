"""离线 A/B：摄像头多帧融合 + OCR ROI 超分，对官方绘本页面图。

不依赖真实相机：把 PDF 页面渲染成清晰图，再合成“远景/抖动/模糊/JPEG/噪声”
五帧，分别跑 off / select / median 三种融合，以及 OCR 基线 vs ROI 超分。
指标：字符级 1-CER（对比 PDF 文本层）、OCR 平均置信度、端到端耗时。

用法：
    python tools/eval_capture_ocr.py --pages-per-book 6
    python tools/eval_capture_ocr.py --books 中文绘本01,英文绘本01 --pages 8
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import frame_fusion                      # noqa: E402
from backend.agents import ocr_enhance, ocr_text  # noqa: E402

BOOK_DIR = ROOT / "data" / "official_books"
OUT_JSON = ROOT / "data" / "reports" / "capture_ocr_ab.json"
OUT_MD = ROOT / "data" / "reports" / "capture_ocr_ab.md"

_KEEP = re.compile(r"[\u3400-\u9fffA-Za-z0-9]+")


def norm_text(s: str) -> str:
    """只保留中英文字母/数字，去掉标点空白，避免排版差异干扰 CER。"""
    return "".join(_KEEP.findall(str(s or ""))).lower()


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def lcs_len(a: str, b: str) -> int:
    """最长公共子序列长度（1D DP）；用于“正文被 OCR 找回多少”。"""
    if not a or not b:
        return 0
    if len(b) > len(a):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur.append(prev[j - 1] + 1)
            else:
                cur.append(max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def text_acc(ocr_text_value: str, truth: str) -> float:
    """正文召回率：truth 的字符按顺序被 OCR 找回的比例。

    页面 OCR 会额外读到水印/边栏/装饰字，用 CER 会被“多读的字”惩罚；
    对伴读场景真正重要的是正文有没有读全，所以用 LCS 召回。
    """
    t = norm_text(truth)
    if not t:
        return -1.0
    o = norm_text(ocr_text_value)
    return max(0.0, lcs_len(t, o) / max(1, len(t)))


def render_page(pdf: Path, page_no: int, width: int = 1600) -> np.ndarray:
    doc = pymupdf.open(pdf)
    try:
        page = doc[page_no]
        zoom = width / max(1.0, page.rect.width)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, 3)
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    finally:
        doc.close()


def page_text(pdf: Path, page_no: int) -> str:
    doc = pymupdf.open(pdf)
    try:
        return doc[page_no].get_text("text")
    finally:
        doc.close()


def degrade(img: np.ndarray, seed: int, hard: bool = False) -> np.ndarray:
    """模拟投影/摄像头链路：降采样、轻微透视、模糊、噪声、JPEG。"""
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    scale = float(rng.uniform(0.32, 0.48) if hard
                  else rng.uniform(0.50, 0.72))
    small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                       interpolation=cv2.INTER_AREA)
    out = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    # 轻微透视抖动（相机不完全正对）
    j = w * 0.008
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[rng.uniform(0, j), rng.uniform(0, j)],
                      [w - rng.uniform(0, j), rng.uniform(0, j)],
                      [w - rng.uniform(0, j), h - rng.uniform(0, j)],
                      [rng.uniform(0, j), h - rng.uniform(0, j)]])
    m = cv2.getPerspectiveTransform(src, dst)
    out = cv2.warpPerspective(out, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
    out = cv2.GaussianBlur(out, (0, 0), float(
        rng.uniform(1.4, 2.4) if hard else rng.uniform(0.7, 1.5)))
    noise = rng.normal(0.0, float(
        rng.uniform(4.0, 9.0) if hard else rng.uniform(2.0, 6.0)), out.shape)
    out = np.clip(out.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    q = (int(rng.integers(28, 45)) if hard
         else int(rng.integers(40, 70)))
    ok, buf = cv2.imencode(".jpg", out,
                           [int(cv2.IMWRITE_JPEG_QUALITY), q])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else out


def ocr_eval(img: np.ndarray, truth: str) -> dict:
    t0 = time.perf_counter()
    rows = ocr_text.lines(img)
    ms = (time.perf_counter() - t0) * 1000.0
    joined = "\n".join(str(r.get("text") or "") for r in rows)
    scores = [float(r.get("score") or 0.0) for r in rows]
    return {"ms": round(ms, 1), "rows": len(rows),
            "avg_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "acc": round(text_acc(joined, truth), 4), "text": joined}


def enh_eval(img: np.ndarray, truth: str) -> dict:
    t0 = time.perf_counter()
    rows = ocr_enhance.lines(img)
    ms = (time.perf_counter() - t0) * 1000.0
    joined = "\n".join(str(r.get("text") or "") for r in rows)
    scores = [float(r.get("score") or 0.0) for r in rows]
    sr_rows = sum(1 for r in rows if r.get("sr"))
    return {"ms": round(ms, 1), "rows": len(rows),
            "avg_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "acc": round(text_acc(joined, truth), 4), "sr_rows": sr_rows,
            "text": joined}


def story_truth(text: str) -> str:
    """中文绘本正文；切掉“汉字源流/阅读指导”等边栏，避免拿小字当 OCR 真值。"""
    text = str(text or "")
    for marker in ("汉字源流", "阅读指导", "口语交际", "写一写", "认一认"):
        idx = text.find(marker)
        if idx > 0:
            text = text[:idx]
    return text


def run(books: list[str], pages_per_book: int, hard: bool = False) -> dict:
    results = []
    for book in books:
        pdf = BOOK_DIR / f"{book}.pdf"
        if not pdf.exists():
            print(f"[ab] 缺少 {pdf}")
            continue
        doc = pymupdf.open(pdf)
        total = doc.page_count
        doc.close()
        # 跳过封面，均匀取正文页
        picks = [1 + int(i * (total - 2) / max(1, pages_per_book - 1))
                 for i in range(pages_per_book)]
        picks = sorted(set(min(total - 1, max(1, p)) for p in picks))
        for pno in picks:
            clean = render_page(pdf, pno)
            truth = story_truth(page_text(pdf, pno))
            truth_kind = "pdf"
            if (len(norm_text(truth)) < 12
                    or ("仅供" in truth and "参赛" in truth
                        and len(norm_text(truth)) < 60)):
                # 英文 PDF 只有水印没有正文：用原图 OCR 当“弱真值”，
                # 只衡量退化前后的保持率，不宣称绝对准确率。
                clean_rows = ocr_text.lines(clean)
                truth = "\n".join(str(r.get("text") or "") for r in clean_rows)
                truth_kind = "clean_ocr"
            if len(norm_text(truth)) < 12:
                continue
            frames = [(i * 0.04, degrade(clean, hash((book, pno, i)) & 0xFFFF,
                                         hard=hard))
                      for i in range(5)]
            modes = {}
            for mode in ("off", "select", "smart", "median"):
                img = frame_fusion.fuse(frames, mode)
                modes[mode] = ocr_eval(img, truth)
            fused = frame_fusion.fuse(frames, "smart")
            # OCR 增强：显式改模块开关，避免污染全局 .env
            old_e, old_s = ocr_enhance.ENHANCE, ocr_enhance.SR_MODE
            try:
                ocr_enhance.ENHANCE, ocr_enhance.SR_MODE = "off", "off"
                base = enh_eval(fused, truth)
                ocr_enhance.ENHANCE, ocr_enhance.SR_MODE = "auto", "roi"
                enh = enh_eval(fused, truth)
            finally:
                ocr_enhance.ENHANCE, ocr_enhance.SR_MODE = old_e, old_s
            row = {"book": book, "page": pno, "truth_kind": truth_kind,
                   "truth_chars": len(norm_text(truth)), "fusion": modes,
                   "ocr_base": base, "ocr_enhanced": enh,
                   "enhance_delta_acc": round(enh["acc"] - base["acc"], 4),
                   "enhance_delta_ms": round(enh["ms"] - base["ms"], 1)}
            results.append(row)
            print(f"[ab] {book} p{pno}({truth_kind}): "
                  f"off={modes['off']['acc']:.3f} "
                  f"select={modes['select']['acc']:.3f} "
                  f"smart={modes['smart']['acc']:.3f} "
                  f"median={modes['median']['acc']:.3f} | "
                  f"OCR {base['acc']:.3f}→{enh['acc']:.3f} "
                  f"({base['ms']:.0f}→{enh['ms']:.0f}ms)")
    return {"books": books, "pages": len(results), "rows": results,
            "hard": hard}


def summarize(report: dict) -> str:
    rows = report["rows"]
    if not rows:
        return "# 摄像头/OCR A/B\n\n没有可用页面。\n"

    def avg(path, key):
        vals = [r[path][key] for r in rows if r.get(path)]
        return sum(vals) / len(vals) if vals else 0.0

    def med(path, key):
        vals = sorted(r[path][key] for r in rows if r.get(path))
        return vals[len(vals) // 2] if vals else 0.0

    pdf_n = sum(1 for r in rows if r.get("truth_kind") == "pdf")
    weak_n = sum(1 for r in rows if r.get("truth_kind") == "clean_ocr")
    lines = ["# 摄像头多帧融合 + OCR 超分 A/B（离线页面图）", "",
             f"- 样本：{report['pages']} 页（{', '.join(report['books'])}）",
             f"- 真值：PDF 文本层 {pdf_n} 页；英文无文本层 {weak_n} 页用"
             "原图 OCR 作弱真值（只衡量保持率）",
             "- 退化："
             + ("hard（0.32–0.48 降采样 + 1.4–2.4 高斯 + JPEG 28–45）"
                if report.get("hard") else
                "normal（0.50–0.72 降采样 + 0.7–1.5 高斯 + JPEG 40–70）")
             + " + 透视抖动",
             "", "## 多帧融合（正文召回率，越高越好）", "",
             "| 模式 | 平均准确率 | 中位准确率 |", "|---|---|---|"]
    for mode in ("off", "select", "smart", "median"):
        accs = sorted(r["fusion"][mode]["acc"] for r in rows)
        lines.append(f"| {mode} | {sum(accs)/len(accs):.4f} | "
                     f"{accs[len(accs)//2]:.4f} |")
    lines += ["", "## OCR ROI 超分（select 融合后）", "",
              "| 指标 | 基线 | 超分 | 差值 |", "|---|---|---|---|",
              f"| 平均准确率 | {avg('ocr_base','acc'):.4f} | "
              f"{avg('ocr_enhanced','acc'):.4f} | "
              f"{avg('ocr_enhanced','acc')-avg('ocr_base','acc'):+.4f} |",
              f"| 中位耗时 ms | {med('ocr_base','ms'):.0f} | "
              f"{med('ocr_enhanced','ms'):.0f} | "
              f"{med('ocr_enhanced','ms')-med('ocr_base','ms'):+.0f} |",
              f"| 平均置信度 | {avg('ocr_base','avg_score'):.4f} | "
              f"{avg('ocr_enhanced','avg_score'):.4f} | "
              f"{avg('ocr_enhanced','avg_score')-avg('ocr_base','avg_score'):+.4f} |",
              "", "逐页明细见 `data/reports/capture_ocr_ab.json`。", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--books", default="中文绘本01,英文绘本01")
    ap.add_argument("--pages-per-book", type=int, default=6)
    ap.add_argument("--hard", action="store_true",
                    help="更重的退化，用于验证 ROI 超分是否值得")
    ap.add_argument("--out", default=str(OUT_JSON))
    ap.add_argument("--md", default=str(OUT_MD))
    args = ap.parse_args()
    books = [b.strip() for b in args.books.split(",") if b.strip()]
    report = run(books, max(2, args.pages_per_book), hard=args.hard)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    Path(args.md).write_text(summarize(report), encoding="utf-8")
    print(f"[ab] 报告 → {args.out} / {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
