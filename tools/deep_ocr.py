"""深度探针：文字识别（OCR） operating envelope + 真机光学回环。

三层，由浅入深，全部只读 app/backend，不改判定树：
  A. 合成已知字卡（PIL+CJK 字体，ground truth 精确已知）→ rapidocr → CER 基线；
  B. 退化扫描：把字卡按低清相机的真实退化（降采样/模糊/噪声/透视/亮度/对比度）
     逐项加重，量出 CER 随退化的曲线 —— 这就是"低清相机能不能识字"的边界；
  C. --live 真机回环：把同一张字卡投到投影面(display 2) → 相机(idx1)抓帧 → OCR，
     量端到端 CER（投影+桌面反射+相机+镜头+曝光整条光学链的文字保真度）。
  另：若 organizer 的 PDF 绘本在位，抽真实书页报行数/置信度/耗时/字框质量。

只写 data/diag/，不碰生产 calib.json / 缓存。
用法：
    python -m tools.deep_ocr                 # 仅合成 A+B（无设备也能跑）
    python -m tools.deep_ocr --live          # 追加 C 真机回环（接管投影）
    python -m tools.deep_ocr --books         # 追加真实 PDF 书页统计
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app import config as C
from app import camera as cam
from app import display, page
from app._console import harden_stdio
from backend.agents import ocr_text
from tools.sim_books import cer, fit, open_pdfs, render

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
    ("contrast", [1.0, 0.7, 0.5, 0.35]),         # 对比度（投影发灰）
    ("persp", [0, 20, 50, 90]),                  # 透视抖动 px（俯拍倾斜）
]


def synth(out: Path):
    print("==== A. 合成已知字卡基线 ====")
    if not ocr_text.available():
        print("  rapidocr 不可用，跳过 OCR 探针")
        return None
    card, gt = make_card(GT_LINES)
    page.save_image(cv2.cvtColor(card, cv2.COLOR_RGB2BGR), out / "ocr_card_clean.png")
    base = _ocr(card)
    print(f"  干净字卡 {card.shape[1]}x{card.shape[0]}：CER={base['cer']} "
          f"行数={base['n_lines']} 置信={base['mean_score']} 耗时={base['ms']}ms")
    print(f"  识别='{base['hyp']}'")
    # 字级框质量（供拼音原位注音）：空框率 / 是否保序
    rows = ocr_text.lines(card)
    gray = cv2.cvtColor(card, cv2.COLOR_RGB2GRAY)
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
    page.save_image(cv2.cvtColor(_degrade(card, "downscale", 0.3), cv2.COLOR_RGB2BGR),
                    out / "ocr_card_downscale0.3.png")
    return {"baseline": base, "sweep": sweep, "gt": gt}


def books(out: Path, per_book=2):
    print("==== D. 真实 PDF 书页（organizer 样本）====")
    pdfs = open_pdfs()
    if not pdfs:
        print("  未找到 organizer PDF，跳过")
        return None
    import pypdfium2 as pdfium
    res = []
    for label, path in pdfs[:3]:
        doc = pdfium.PdfDocument(path)
        # 抽中间一页（避开封面），渲染到设备实际拿到的单页分辨率
        idx = len(doc) // 2
        img = fit(render(doc, idx, 800), (C.BOOK_PX_W // 2, C.BOOK_PX_H))
        arr = np.asarray(img)
        t0 = time.perf_counter()
        rows = ocr_text.lines(arr)
        dt = (time.perf_counter() - t0) * 1000
        scores = [r["score"] for r in rows]
        n_han = sum(1 for r in rows for ch in r["text"] if page.HAN_RE.match(ch)) \
            if hasattr(page, "HAN_RE") else sum(
                1 for r in rows for ch in r["text"] if "\u4e00" <= ch <= "\u9fff")
        rec = {"book": label, "page": idx, "n_lines": len(rows), "n_han": n_han,
               "mean_score": round(float(np.mean(scores)), 4) if scores else 0.0,
               "ms": round(dt, 1)}
        res.append(rec)
        print(f"  {label} p{idx}: 行={rec['n_lines']} 汉字={n_han} "
              f"置信={rec['mean_score']} 耗时={rec['ms']}ms")
        page.save_image(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR),
                        out / f"ocr_book_{label}_p{idx}.png")
        doc.close()
    return res


def _capture(idx, settle=1.2, n=10):
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None
    cam._configure(cap, C.CAM_CAPTURE_W, C.CAM_CAPTURE_H, C.CAM_CAPTURE_FPS, C.CAM_FOURCC)
    time.sleep(settle)
    frame = None
    for _ in range(n):
        ok, f = cap.read()
        if ok and f is not None:
            frame = f
    cap.release()
    return frame


def live(out: Path, disp=2, idx=1):
    import pygame
    print(f"==== C. 真机光学回环：投影字卡→相机{idx}→OCR ====")
    card, gt = make_card(GT_LINES, font_px=92, w=1600, h=1000)
    screen, size = display.open_on_monitor(disp)
    try:
        rgb = cv2.cvtColor(card, cv2.COLOR_RGB2BGR)
        surf = pygame.surfarray.make_surface(rgb.transpose(1, 0, 2))
        if surf.get_size() != tuple(size):
            surf = pygame.transform.scale(surf, tuple(size))
        screen.blit(surf, (0, 0))
        pygame.display.flip()
        pygame.event.pump()
        frame = _capture(idx)
    finally:
        pygame.quit()
    if frame is None:
        print(f"  相机{idx}打不开，回环跳过")
        return None
    work = frame if frame.shape[1] == C.CAM_W else cv2.resize(
        frame, (C.CAM_W, C.CAM_H), interpolation=cv2.INTER_AREA)
    page.save_image(work, out / "ocr_live_capture.png")
    m = _ocr(work)
    print(f"  抓帧 {work.shape[1]}x{work.shape[0]}：CER={m['cer']} 行={m['n_lines']} "
          f"置信={m['mean_score']} 耗时={m['ms']}ms")
    print(f"  识别='{m['hyp']}'")
    print(f"  期望='{gt}'")
    return {"capture": m, "gt": gt, "cam": idx, "display": disp}


def main() -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="追加真机投影→相机→OCR 回环")
    ap.add_argument("--books", action="store_true", help="追加真实 PDF 书页统计")
    ap.add_argument("--display", type=int, default=2)
    ap.add_argument("--camera", type=int, default=1)
    ap.add_argument("--out", default="data/diag")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    report = {"synth": synth(out)}
    if a.books:
        report["books"] = books(out)
    if a.live:
        report["live"] = live(out, a.display, a.camera)
    p = out / "deep_ocr.json"
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[deep_ocr] 报告 -> {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())