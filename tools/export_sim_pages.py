"""把三本真实绘本导出成投影模拟器（tools/projection_sim.html）能直接用的素材。

每个跨页一份 1344×960 的图 + 逐字的框与拼音，模拟器据此做"点字朗读"。
输出目录 tools/sim_pages/，模拟器启动时读同目录的 index.json。

用法：
    python tools/export_sim_pages.py --per-book 4
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config as C                      # noqa: E402
from backend.agents import ocr_text, pinyin_label  # noqa: E402
from tools.sim_books import (                    # noqa: E402
    BOOK_PX_H, BOOK_PX_W, HAN_RE, PAGE_BOOK_W,
    find_content_pages, fit, open_pdfs, render,
)

OUT = ROOT / "tools" / "sim_pages"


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


def extract(spread: Image.Image) -> tuple[list[dict], list[dict]]:
    """逐行 OCR → 逐字框 + 拼音。坐标一律归一化到 0~1。"""
    rows = ocr_text.lines(spread)
    chars: list[dict] = []
    lines: list[dict] = []
    W, H = spread.size
    for li, row in enumerate(rows):
        quads = np.asarray(row["box"], np.float64)
        lines.append({
            "text": row["text"],
            "x": round(float(quads[:, 0].min()) / W, 4),
            "y": round(float(quads[:, 1].min()) / H, 4),
            "w": round(float(np.ptp(quads[:, 0])) / W, 4),
            "h": round(float(np.ptp(quads[:, 1])) / H, 4),
        })
        toks = pinyin_label.tokens(row["text"])
        for tok, cell in zip(toks, row["chars"]):
            if not HAN_RE.match(tok["char"]):
                continue
            x, y, w, h = cell["box"]
            chars.append({
                "c": tok["char"],
                "py": tok["pinyin"],
                "x": round(x / W, 4), "y": round(y / H, 4),
                "w": round(w / W, 4), "h": round(h / H, 4),
                "l": li,
            })
    return chars, lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-book", type=int, default=4, help="每本导出的跨页数")
    ap.add_argument("--quality", type=int, default=84)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    import pypdfium2 as pdfium

    spreads = []
    for name, path in open_pdfs():
        doc = pdfium.PdfDocument(path)
        n = len(doc)
        starts = find_content_pages(doc, args.per_book * 2)
        # 两两配成跨页；不足时退回均匀抽样
        picks = [(starts[k], min(starts[k + 1], n - 1))
                 for k in range(0, len(starts) - 1, 2)][: args.per_book]
        for k, (i, j) in enumerate(picks):
            spread = build_spread(doc, i, j)
            sid = f"{name}_{i:03d}"
            spread.save(OUT / f"{sid}.jpg", quality=args.quality, optimize=True)
            chars, lines = extract(spread)
            spreads.append({
                "id": sid, "book": name, "left": i, "right": j,
                "image": f"{sid}.jpg",
                "chars": chars, "lines": lines,
            })
            print(f"  {name} p{i}-{j}：{len(lines)} 行 / {len(chars)} 个可点字")

    index = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "canvas": [BOOK_PX_W, BOOK_PX_H],
        "spreads": spreads,
    }
    path = OUT / "index.json"
    path.write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")
    size = path.stat().st_size / 1024
    print(f"\n{len(spreads)} 个跨页 → {path}（{size:.0f} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
