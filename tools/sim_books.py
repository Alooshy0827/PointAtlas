"""三本真实绘本的离线仿真自检。

不需要相机、不需要投影仪、不需要 GPU：把 PDF 页渲染成图，合成"相机看到的一帧"，
再跑真实链路里的纯 CPU 模块，量化每一项能不能用。

覆盖：
  1. 书页检测   合成相机帧 → app.page.PageTracker → 四角误差(mm)、面积、误遮挡率
  2. 翻页判定   连续页的 page_diff 分布 → 给出 PAGE_DIFF_THRESHOLD 的实测建议值
  3. OCR        672×960 书页（设备实际拿到的分辨率）→ 行数/置信度/耗时/分辨率损失
  4. 字级切分   等宽切分 vs 墨迹投影的实际字位 → 偏移率、空框率
  5. 拼音注音   逐字取音覆盖率、annotate_inplace 耗时、小字行挤叠风险
  6. 指物锚点   15 mm 半径 + 下缘 1/3 热区规则下的命中率
  7. 讲读回环   CPU TTS 合成 → CPU ASR 回读 → 字符错误率
  8. 投影可用性 文字所在背景的反射率 → 加色注音是否还看得见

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

from app import config as C                      # noqa: E402
from app import page as book_page                # noqa: E402
from app.state import nearest_anchor             # noqa: E402
from backend.agents import ocr_text, pinyin_label  # noqa: E402

HAN_RE = pinyin_label.HAN_RE
PDF_GLOB = str(Path.home() / ".trae-cn" / "attachments" / "**" / "*.pdf")
OUT_DIR = ROOT / "data" / "output" / "sim_books"
REPORT_DIR = ROOT / "data" / "reports"

# 相机视野（与 app/config.py 同口径）
CAM_PX_PER_M = C.CAM_PX_PER_M                    # 2823 px/m
SPREAD_W_PX = round(C.BOOK_W * CAM_PX_PER_M)     # 1186
SPREAD_H_PX = round(C.BOOK_H * CAM_PX_PER_M)     # 847
PAGE_W_PX = SPREAD_W_PX // 2                     # 593，单页在相机里的宽
BOOK_PX_W, BOOK_PX_H = C.BOOK_PX_W, C.BOOK_PX_H   # 1344×960 阅读态画布
PAGE_BOOK_W = BOOK_PX_W // 2                     # 672，单页在页空间里的宽
PAGE_MM_W = C.BOOK_W * 1000.0 / 2                # 210 mm
PAGE_MM_H = C.BOOK_H * 1000.0                    # 300 mm
RHO_WHITE = 0.85                                 # 白纸反射率标定
# 翻页阈值：取「最小真实翻页差」与「同页噪声」的几何中点实测值（见报告 §2）
TURN_THRESHOLD = 0.010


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


# ---------------------------------------------------------------- 合成相机帧

def synth_camera_frame(left: Image.Image | None, right: Image.Image | None,
                       jitter_px: int = 0, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """合成一帧相机画面：灰桌面 + 灰垫板 + 摊开的书（可带透视抖动）。"""
    rng = np.random.default_rng(seed)
    frame = np.full((C.CAM_H, C.CAM_W, 3), 60, np.uint8)

    pw, ph = round(C.CARD_W * CAM_PX_PER_M), round(C.CARD_H * CAM_PX_PER_M)
    px0, py0 = (C.CAM_W - pw) // 2, (C.CAM_H - ph) // 2
    cv2.rectangle(frame, (px0, py0), (px0 + pw, py0 + ph), (88, 88, 88), -1)

    spread = Image.new("RGB", (SPREAD_W_PX, SPREAD_H_PX), (250, 250, 250))
    if left is not None:
        spread.paste(fit(left, (PAGE_W_PX, SPREAD_H_PX)), (0, 0))
    if right is not None:
        spread.paste(fit(right, (PAGE_W_PX, SPREAD_H_PX)), (PAGE_W_PX, 0))
    canvas = cv2.cvtColor(np.asarray(spread), cv2.COLOR_RGB2BGR)

    sx, sy = (C.CAM_W - SPREAD_W_PX) // 2, (C.CAM_H - SPREAD_H_PX) // 2
    src = np.float32([[0, 0], [SPREAD_W_PX, 0], [SPREAD_W_PX, SPREAD_H_PX], [0, SPREAD_H_PX]])
    dst = src.copy()
    if jitter_px:
        dst += rng.integers(-jitter_px, jitter_px + 1, size=(4, 2)).astype(np.float32)
    dst[:, 0] += sx
    dst[:, 1] += sy

    H = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(canvas, H, (C.CAM_W, C.CAM_H),
                                 borderValue=(250, 250, 250))
    mask = cv2.warpPerspective(np.full((SPREAD_H_PX, SPREAD_W_PX), 255, np.uint8),
                               H, (C.CAM_W, C.CAM_H), flags=cv2.INTER_NEAREST)
    frame[mask > 0] = warped[mask > 0]

    frame = cv2.GaussianBlur(frame, (3, 3), 0.8)
    noise = rng.normal(0, 3.0, frame.shape)
    frame = np.clip(frame.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    return frame, dst


def corner_error_mm(a: np.ndarray, b: np.ndarray) -> float:
    qa, qb = book_page.order_quad(a), book_page.order_quad(b)
    return float(np.mean(np.linalg.norm(qa - qb, axis=1))) / CAM_PX_PER_M * 1000.0


def turn_test(doc, base: int, threshold: float) -> list[dict]:
    """翻页时序：A 页两帧 → B 页两帧，看 500 ms 稳定后能不能报 page_changed。"""
    n = len(doc)
    a = (render(doc, base, PAGE_W_PX), render(doc, min(base + 1, n - 1), PAGE_W_PX))
    b = (render(doc, min(base + 2, n - 1), PAGE_W_PX),
         render(doc, min(base + 3, n - 1), PAGE_W_PX))
    tr = book_page.PageTracker(diff_threshold=threshold)
    out = []
    for t, pair in ((0.0, a), (0.10, a), (0.30, b), (0.90, b)):
        frame, _ = synth_camera_frame(pair[0], pair[1], seed=5)
        obs = tr.update(frame, t)
        out.append({"t": t,
                    "page_diff": round(obs.page_diff, 4) if obs.page_diff is not None else None,
                    "changed": obs.page_changed,
                    "occluded": obs.occluded})
    return out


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


def background_rho(gray: np.ndarray, row: dict) -> float | None:
    quad = np.asarray(row["box"], np.float64)
    H, W = gray.shape
    x0 = int(max(0, np.floor(quad[:, 0].min())))
    x1 = int(min(W, np.ceil(quad[:, 0].max()) + 1))
    y0 = int(max(0, np.floor(quad[:, 1].min())))
    y1 = int(min(H, np.ceil(quad[:, 1].max()) + 1))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    crop = gray[y0:y1, x0:x1]
    try:
        thr, _ = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    except cv2.error:
        return None
    dark = crop < thr
    bg = ~dark if dark.mean() <= 0.5 else dark
    if bg.mean() < 0.05:
        return None
    return float(np.median(crop[bg])) / 255.0 * RHO_WHITE


# ---------------------------------------------------------------- 单页分析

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

    offs, blanks, ncells, rhos = [], 0, 0, []
    tiny_rows = 0
    for r in rows:
        a = cut_quality(gray, r)
        offs += a.get("scores", [])
        blanks += a.get("blanks", 0)
        ncells += a.get("n", 0)
        rho = background_rho(gray, r)
        if rho is not None:
            rhos.append(rho)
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
        "bg_rho_med": round(float(np.median(rhos)), 3) if rhos else None,
        "dark_rows": sum(1 for r in rhos if r < 0.20),
        "dark_area": round(float((gray / 255.0 * RHO_WHITE < 0.15).mean()), 3),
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

    # 锚点：字框当"点字朗读"锚点，测 15 mm 命中。热区已取消（全页可交互），
    # 这里只统计锚点覆盖到页面的哪个高度区间，留作记录。
    anchors = []
    for r in rows:
        for cell in r["chars"]:
            if not HAN_RE.match(cell["char"]):
                continue
            x, y, w, h = cell["box"]
            anchors.append({"name": cell["char"],
                            "bbox": [x / PAGE_BOOK_W, y / BOOK_PX_H,
                                     w / PAGE_BOOK_W, h / BOOK_PX_H]})
    radius_norm = C.POINT_HIT_RADIUS_MM / PAGE_MM_W      # 15/210 = 0.0714
    rng = np.random.default_rng(7)
    hit = miss = correct = total = 0
    for a in anchors:
        x, y, w, h = a["bbox"]
        cu, cv_ = x + w / 2, y + h / 2
        for du, dv in zip(rng.normal(0, 3.0 / PAGE_MM_W, 24),
                          rng.normal(0, 3.0 / PAGE_MM_H, 24)):
            total += 1
            got = nearest_anchor(anchors, cu + du, cv_ + dv, radius_norm)
            if got:
                hit += 1
                if got is a:
                    correct += 1
            else:
                miss += 1
    rec.update({
        "anchors": len(anchors),
        "hit_rate": round(hit / (hit + miss), 3) if (hit + miss) else None,
        # 命中 ≠ 命中对了：字号小于命中直径时，邻近字会把最近邻抢走
        "hit_correct": round(correct / total, 3) if total else None,
        "char_pitch_mm": round(float(np.median([a["bbox"][2] * PAGE_MM_W
                                                for a in anchors])), 2) if anchors else None,
    })
    return rec


# ---------------------------------------------------------------- 页差分布

def page_diff_survey(book: str, doc, step: int = 1) -> dict:
    same, turn = [], []
    prev = None
    n = 0
    for i in range(0, len(doc) - 1, step):
        spread = Image.new("RGB", (BOOK_PX_W, BOOK_PX_H), (250, 250, 250))
        spread.paste(fit(render(doc, i, PAGE_W_PX), (PAGE_BOOK_W, BOOK_PX_H)), (0, 0))
        spread.paste(fit(render(doc, i + 1, PAGE_W_PX), (PAGE_BOOK_W, BOOK_PX_H)),
                     (PAGE_BOOK_W, 0))
        sig = book_page.page_signature(cv2.cvtColor(np.asarray(spread), cv2.COLOR_RGB2BGR))
        if prev is not None:
            turn.append(book_page.page_diff(prev, sig))
        prev = sig
        n += 1
    # 同页静止帧：只加读出噪声
    base = book_page.page_signature(cv2.cvtColor(
        np.asarray(fit(render(doc, min(10, len(doc) - 1), PAGE_W_PX),
                       (PAGE_BOOK_W, BOOK_PX_H))), cv2.COLOR_RGB2BGR))
    rng = np.random.default_rng(1)
    for _ in range(60):
        same.append(float(np.abs(base - np.clip(
            base + rng.normal(0, 1.2, base.shape), 0, 255)).mean()) / 255.0)
    return {"book": book, "pages": len(doc), "spreads": n,
            "turn_med": round(pct(turn, 50), 4),
            "turn_p10": round(pct(turn, 10), 4),
            "turn_p1": round(pct(turn, 1), 4),
            "turn_min": round(min(turn), 4) if turn else None,
            "same_med": round(pct(same, 50), 5),
            "same_p99": round(pct(same, 99), 5)}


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
    ap.add_argument("--survey-step", type=int, default=1)
    ap.add_argument("--skip-survey", action="store_true")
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
              "books": [], "pages": [], "speech": [], "pagesurvey": []}

    # ---- 1. 书页检测 ----
    print("\n[1] 书页检测（每本抽 3 个跨页：前 / 中 / 后）")
    for name, path in books:
        doc = pdfium.PdfDocument(path)
        n = len(doc)
        rec = {"book": name, "pages": n, "spreads": []}
        for tag, base in (("front", int(n * 0.15)), ("mid", n // 2), ("back", int(n * 0.8))):
            base = max(0, min(n - 2, base))
            left, right = render(doc, base, PAGE_W_PX), render(doc, base + 1, PAGE_W_PX)
            for jitter in (0, 8):
                frame, gt = synth_camera_frame(left, right, jitter_px=jitter, seed=3)
                if jitter == 0:
                    book_page.save_image(frame, OUT_DIR / f"cam_{name}_{tag}.jpg")
                tr = book_page.PageTracker()
                t0 = time.perf_counter()
                obs = tr.update(frame, 0.0)
                rec["spreads"].append({
                    "at": tag, "page": base, "jitter_px": jitter,
                    "found": obs.found,
                    "corner_err_mm": round(corner_error_mm(obs.quad, gt), 2) if obs.found else None,
                    "area_m2": round(obs.area_m2, 4) if obs.found else None,
                    "occluded": obs.occluded,
                    "skin_ratio": round(book_page.skin_ratio(frame), 4),
                    "occl_ratio": round(book_page.occlusion_ratio(frame, gt), 4),
                    "blurry": obs.blurry,
                    "seconds": round(time.perf_counter() - t0, 3),
                })
        # 遮手：孩子的手约 10×15 cm，在 0.68×0.40 m 视野里约占 5%。
        # 走真实时序：先喂 3 帧无手画面建好轨迹，再让手贴到书的下缘。
        base = n // 2
        tr = book_page.PageTracker(diff_threshold=TURN_THRESHOLD)
        for i in range(3):
            tr.update(synth_camera_frame(render(doc, base, PAGE_W_PX),
                                         render(doc, base + 1, PAGE_W_PX), seed=20 + i)[0],
                      i * 0.033)
        frame, _ = synth_camera_frame(render(doc, base, PAGE_W_PX),
                                      render(doc, base + 1, PAGE_W_PX), seed=30)
        hh, ww = frame.shape[:2]
        cv2.ellipse(frame, (ww // 2, hh - 110), (200, 130), 0, 0, 360, (150, 180, 220), -1)
        obs = tr.update(frame, 0.2)
        rec["hand"] = {"occluded": obs.occluded, "found": obs.found,
                       "skin_ratio": round(book_page.skin_ratio(frame), 4),
                       "occl_ratio": round(book_page.occlusion_ratio(frame, obs.quad), 4)}
        rec["turn"] = turn_test(doc, max(0, min(n - 4, n // 2)), TURN_THRESHOLD)
        report["books"].append(rec)
        ok = sum(1 for s in rec["spreads"] if s["found"])
        print(f"  {name}: 检出 {ok}/{len(rec['spreads'])}  遮手判定={rec['hand']}")
        print(f"      翻页时序 {rec['turn']}")

    # ---- 2. 页差普查 ----
    if not args.skip_survey:
        print("\n[2] 页差普查（全量）")
        for name, path in books:
            s = page_diff_survey(name, pdfium.PdfDocument(path), step=args.survey_step)
            report["pagesurvey"].append(s)
            print(f"  {name}: 翻页 p1={s['turn_p1']} p10={s['turn_p10']} "
                  f"中位={s['turn_med']} | 同页噪声 p99={s['same_p99']}")

    # ---- 3-6. 单页内容链路 ----
    print("\n[3-6] 单页内容链路")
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
                  f"命中={rec['hit_correct']} "
                  f"字距={rec['char_pitch_mm']}mm "
                  f"ρbg={rec['bg_rho_med']} 暗区={rec['dark_area']}")

    # ---- 7. 讲读回环 ----
    print("\n[7] 讲读回环")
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
    hs = [p["hit_rate"] for p in ps if p["hit_rate"] is not None]
    report["summary"] = {
        "pages_sampled": len(report["pages"]),
        "pages_with_text": len(ps),
        "ocr_score_mean": round(float(np.mean([p["ocr_score_mean"] for p in ps])), 3) if ps else None,
        "ocr_seconds_mean": round(float(np.mean([p["ocr_seconds"] for p in ps])), 3) if ps else None,
        "cer_vs_fullres": round(float(np.mean([p["cer_vs_fullres"] for p in ps])), 3) if ps else None,
        "cut_med": round(float(np.median([p["cut_med"] for p in ps
                                          if p["cut_med"] is not None])), 3) if ps else None,
        "hit_rate": round(float(np.mean(hs)), 3) if hs else None,
        "hit_correct": round(float(np.mean([p["hit_correct"] for p in ps
                                            if p["hit_correct"] is not None])), 3) if ps else None,
        "char_pitch_mm": round(float(np.median([p["char_pitch_mm"] for p in ps
                                                if p["char_pitch_mm"] is not None])), 2) if ps else None,
        "tiny_row_ratio": round(float(np.mean([
            p["tiny_rows"] / max(1, p["ocr_lines"]) for p in ps])), 3) if ps else None,
        "detect_rate": round(float(np.mean([s["found"] for b in report["books"]
                                            for s in b["spreads"]])), 3),
        "false_occlusion": round(float(np.mean([s["occluded"] for b in report["books"]
                                                for s in b["spreads"][::2]])), 3),
        "hand_detect": round(float(np.mean([b["hand"]["occluded"]
                                            for b in report["books"]])), 3),
    }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = REPORT_DIR / f"sim_books_{ts}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n汇总：{json.dumps(report['summary'], ensure_ascii=False)}")
    print(f"原始数据：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
