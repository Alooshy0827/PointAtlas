"""用 PDF 抽样检查 OCR、字框、拼音和语音回环。

用法：
    python tools/sim_books.py                 # 每本抽 8 页
    python tools/sim_books.py --per-book 4    # 快速跑
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agents import ocr_text, pinyin_label  # noqa: E402

HAN_RE = pinyin_label.HAN_RE
PDF_GLOB = str(Path.home() / ".trae-cn" / "attachments" / "**" / "*.pdf")
OUT_DIR = ROOT / "data" / "output" / "sim_books"
REPORT_DIR = ROOT / "data" / "reports"

# 沿用既有离线评测的单页采样宽度与双页画布尺寸。
PAGE_W_PX = 593
BOOK_PX_W, BOOK_PX_H = 1344, 960
PAGE_BOOK_W = BOOK_PX_W // 2


# ---------------------------------------------------------------- 文本工具

def cer(ref: str, hyp: str) -> float:
    """字符错误率 = 编辑距离 / 参考长度。"""
    n, m = len(ref), len(hyp)
    if n == 0:
        return 0.0 if m == 0 else 1.0
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[m] / n


def han_ratio(s: str) -> float:
    return sum(1 for ch in s if HAN_RE.match(ch)) / max(1, len(s))


def pct(xs, q):
    return float(np.percentile(xs, q)) if len(xs) else float("nan")


# ---------------------------------------------------------------- PDF 渲染

def open_pdfs():
    files = sorted(glob.glob(PDF_GLOB, recursive=True))
    want = {"小王子": "小王子", "三个和尚": "三个和尚", "很好吃": "你看起来好像很好吃"}
    out = []
    for f in files:
        name = Path(f).name
        for key, label in want.items():
            if key in name:
                out.append((label, f))
                break
    order = {"小王子": 0, "三个和尚": 1, "你看起来好像很好吃": 2}
    return sorted(out, key=lambda t: order[t[0]])


def render(doc, idx: int, width: int) -> Image.Image:
    pg = doc[idx]
    w_pt, _ = pg.get_size()
    return pg.render(scale=width / w_pt).to_pil().convert("RGB")


def fit(img: Image.Image, size: tuple[int, int],
        fill=(255, 255, 255)) -> Image.Image:
    canvas = Image.new("RGB", size, fill)
    fitted = ImageOps.contain(img, size, Image.LANCZOS)
    canvas.paste(fitted, ((size[0] - fitted.width) // 2,
                          (size[1] - fitted.height) // 2))
    return canvas


def find_content_pages(doc, want: int, min_han: int = 15) -> list[int]:
    """均匀抽样并跳过没字的页（封面/版权/纯插画）。"""
    total = len(doc)
    stride = max(1, total // max(1, want * 4))
    out = []
    for i in range(0, total, stride):
        rows = ocr_text.lines(fit(render(doc, i, 400), (PAGE_BOOK_W, BOOK_PX_H)))
        n_han = sum(1 for r in rows for ch in r["text"] if HAN_RE.match(ch))
        if n_han >= min_han:
            out.append(i)
        if len(out) >= want:
            break
    return out


def build_spread(doc, i: int, j: int) -> Image.Image:
    """左页 i、右页 j 拼成一个跨页，中间压一条书脊暗影。"""
    spread = Image.new("RGB", (BOOK_PX_W, BOOK_PX_H), (250, 250, 250))
    spread.paste(fit(render(doc, i, PAGE_BOOK_W), (PAGE_BOOK_W, BOOK_PX_H)), (0, 0))
    spread.paste(fit(render(doc, j, PAGE_BOOK_W), (PAGE_BOOK_W, BOOK_PX_H)),
                 (PAGE_BOOK_W, 0))
    arr = cv2.cvtColor(np.asarray(spread), cv2.COLOR_RGB2BGR).astype(np.float32)
    x = np.arange(BOOK_PX_W, dtype=np.float32)
    shade = 1.0 - 0.30 * np.exp(-((x - BOOK_PX_W / 2) / 26.0) ** 2)
    arr *= shade[None, :, None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)[:, :, ::-1])


# ---------------------------------------------------------------- 字框精度

def cut_quality(gray: np.ndarray, row: dict) -> dict:
    """切点落在字缝上的程度：切点处墨迹投影 / 全行平均。

    早先用的是"横向扫找墨迹覆盖率最高的偏移"，那个指标会饱和——像「一」这种
    横向墨迹均匀的字，任意偏移覆盖率都一样，argmax 直接顶到搜索窗边缘，
    报出来的 0.29 是假的。改成量切点本身：真的切在字缝上时接近 0。
    """
    quad = np.asarray(row["box"], np.float64)
    H, W = gray.shape
    x0 = int(max(0, min(quad[0][0], quad[3][0])))
    x1 = int(min(W, int(max(quad[1][0], quad[2][0])) + 1))
    y0 = int(max(0, min(quad[0][1], quad[1][1])))
    y1 = int(min(H, int(max(quad[2][1], quad[3][1])) + 1))
    if x1 - x0 < 8 or y1 - y0 < 4:
        return {}
    band = gray[y0:y1, x0:x1]
    try:
        thr, _ = cv2.threshold(band, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    except cv2.error:
        return {}
    ink = band < thr
    if ink.mean() > 0.5:                     # 黑底白字时墨迹是亮的那一类
        ink = ~ink
    prof = ink.mean(axis=0)
    base = float(prof.mean())
    if base <= 0 or prof.size < 4:
        return {}

    span = float(quad[1][0] - quad[0][0]) or 1.0
    scores, blanks, n = [], 0, 0
    for cell in row["chars"]:
        _x, _y, w, _h = cell["box"]
        n += 1
        if w < 4:
            continue
        t = (_x + w - quad[0][0]) / span
        j = int(round(t * prof.size))
        if j <= 1 or j >= prof.size - 2:
            continue
        scores.append(float(prof[j - 1:j + 2].min()) / base)
    return {"scores": scores, "blanks": blanks, "n": n}


def analyze_page(img_cam: Image.Image, book: str, idx: int,
                 full: Image.Image) -> dict:
    warped = fit(img_cam, (PAGE_BOOK_W, BOOK_PX_H))
    warped.save(OUT_DIR / f"{book}_{idx:03d}_warped.png")
    gray = cv2.cvtColor(np.asarray(warped), cv2.COLOR_RGB2GRAY)

    t0 = time.perf_counter()
    rows = ocr_text.lines(warped)
    ocr_s = time.perf_counter() - t0

    # 分辨率损失：全分辨率 OCR 当参考（PDF 原生 1224 px 宽）
    hi = fit(full, (PAGE_BOOK_W * 2, BOOK_PX_H * 2))
    hi_text = "".join(r["text"] for r in ocr_text.lines(hi))
    lo_text = "".join(r["text"] for r in rows)

    n_chars = len(lo_text)
    scores = [r["score"] for r in rows]

    offs, blanks, ncells = [], 0, 0
    tiny_rows = 0
    for r in rows:
        a = cut_quality(gray, r)
        offs += a.get("scores", [])
        blanks += a.get("blanks", 0)
        ncells += a.get("n", 0)
        # 行高太小 → 拼音字号被压到 9 px 以下，会挤成一团
        h = max(c["box"][3] for c in r["chars"]) if r["chars"] else 0
        if 0 < h < 22:
            tiny_rows += 1

    rec = {
        "book": book, "page": idx,
        "ocr_lines": len(rows), "ocr_chars": n_chars,
        "han_ratio": round(han_ratio(lo_text), 3),
        "ocr_score_mean": round(float(np.mean(scores)), 3) if scores else None,
        "ocr_seconds": round(ocr_s, 3),
        "cer_vs_fullres": round(cer(hi_text, lo_text), 3),
        "char_cells": ncells,
        "cut_med": round(pct(offs, 50), 3) if offs else None,
        "cut_p90": round(pct(offs, 90), 3) if offs else None,
        "char_blank_ratio": round(blanks / ncells, 3) if ncells else None,
        "tiny_rows": tiny_rows,
        "white_paper": round(float((gray > 200).mean()), 3),
        "text": lo_text,
    }

    # 拼音：覆盖率 + 原位注音耗时
    if rows:
        toks = pinyin_label.tokens(lo_text)
        han = [t for t in toks if HAN_RE.match(t["char"])]
        rec["pinyin_han"] = len(han)
        rec["pinyin_covered"] = sum(1 for t in han if t["pinyin"])
        t0 = time.perf_counter()
        try:
            ann = pinyin_label.annotate_inplace(warped)
            rec["pinyin_seconds"] = round(time.perf_counter() - t0, 3)
            rec["pinyin_glyphs"] = len(ann.glyphs)
            pinyin_label.compose(warped, ann).save(
                OUT_DIR / f"{book}_{idx:03d}_pinyin.png")
        except Exception as exc:
            rec["pinyin_seconds"] = round(time.perf_counter() - t0, 3)
            rec["pinyin_error"] = f"{type(exc).__name__}: {exc}"

    return rec


# ---------------------------------------------------------------- 讲读回环

def speech_loop(samples: list[tuple[str, str]]) -> list[dict]:
    import soundfile as sf

    from backend.agents import asr_cpu, tts_cpu
    out = []
    tts_dir = OUT_DIR / "audio"
    tts_dir.mkdir(parents=True, exist_ok=True)
    if not tts_cpu.available():
        return [{"error": "tts_cpu 不可用"}]
    for i, (book, text) in enumerate(samples):
        wav = tts_dir / f"say_{i}.wav"
        t0 = time.perf_counter()
        try:
            tts_cpu.synthesize_to_file(text, wav)
        except Exception as exc:
            out.append({"book": book, "text": text,
                        "error": f"{type(exc).__name__}: {exc}"})
            continue
        tts_s = time.perf_counter() - t0
        info = sf.info(str(wav))
        t0 = time.perf_counter()
        hyp = asr_cpu.transcribe_text(wav) if asr_cpu.available() else ""
        asr_s = time.perf_counter() - t0
        out.append({"book": book, "text": text, "chars": len(text),
                    "tts_s": round(tts_s, 3),
                    "audio_s": round(info.duration, 2),
                    "rtf": round(tts_s / max(info.duration, 1e-6), 3),
                    "asr_s": round(asr_s, 3),
                    "asr_text": hyp,
                    "cer": round(cer(text, hyp), 3)})
    return out


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-book", type=int, default=8)
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    import pypdfium2 as pdfium
    books = open_pdfs()
    if not books:
        print("没找到 PDF")
        return 1
    print(f"发现 {len(books)} 本：" + "、".join(b[0] for b in books))

    report = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"),
              "pages": [], "speech": []}

    print("\n[1] 单页内容链路")
    for name, path in books:
        doc = pdfium.PdfDocument(path)
        picks = find_content_pages(doc, args.per_book)
        print(f"  {name}: 抽样页 {picks}")
        for i in picks:
            rec = analyze_page(render(doc, i, PAGE_W_PX), name, i,
                               render(doc, i, 1224))
            report["pages"].append(rec)
            print(f"    p{i}: 行={rec['ocr_lines']} 字={rec['ocr_chars']} "
                  f"分={rec['ocr_score_mean']} 分辨率CER={rec['cer_vs_fullres']} "
                  f"字框偏移={rec['cut_med']} 小字行={rec['tiny_rows']} "
                  f"白纸比例={rec['white_paper']}")

    print("\n[2] 讲读回环")
    samples = []
    for name, path in books:
        doc = pdfium.PdfDocument(path)
        pick = None
        for i in range(len(doc)):
            rows = ocr_text.lines(fit(render(doc, i, PAGE_W_PX),
                                      (PAGE_BOOK_W, BOOK_PX_H)))
            cand = [r["text"] for r in rows
                    if 10 <= len(r["text"]) <= 32 and han_ratio(r["text"]) >= 0.85]
            if cand:
                pick = cand[len(cand) // 2]
                break
        samples.append((name, pick or "小兔子在草地上跑来跑去。"))
    report["speech"] = speech_loop(samples)
    for s in report["speech"]:
        print(f"  {s.get('book')}: {s.get('chars')}字 tts={s.get('tts_s')}s "
              f"rtf={s.get('rtf')} asr={s.get('asr_s')}s CER={s.get('cer')}")

    # ---- 汇总 ----
    ps = [p for p in report["pages"] if p["ocr_lines"]]
    report["summary"] = {
        "pages_sampled": len(report["pages"]),
        "pages_with_text": len(ps),
        "ocr_score_mean": round(float(np.mean([p["ocr_score_mean"] for p in ps])), 3) if ps else None,
        "ocr_seconds_mean": round(float(np.mean([p["ocr_seconds"] for p in ps])), 3) if ps else None,
        "cer_vs_fullres": round(float(np.mean([p["cer_vs_fullres"] for p in ps])), 3) if ps else None,
        "cut_med": round(float(np.median([p["cut_med"] for p in ps
                                          if p["cut_med"] is not None])), 3) if ps else None,
        "tiny_row_ratio": round(float(np.mean([
            p["tiny_rows"] / max(1, p["ocr_lines"]) for p in ps])), 3) if ps else None,
    }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = REPORT_DIR / f"sim_books_{ts}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n汇总：{json.dumps(report['summary'], ensure_ascii=False)}")
    print(f"原始数据：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
