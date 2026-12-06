"""验证逐页 OCR 并行：同一批英文书页，顺序 vs 4 线程。

用法：
    python -m tools.bench_parallel_ocr --book-id 27f6adcfbbbe --workers 4
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", default="27f6adcfbbbe")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="data/reports/parallel_ocr_bench.json")
    args = ap.parse_args(argv)

    from backend import book_store
    from backend.agents import ocr_text

    manifest = book_store.load_manifest(args.book_id) or {}
    pages = [p for p in (manifest.get("pages") or [])
             if p.get("image_path") and Path(p["image_path"]).exists()]
    if args.limit:
        pages = pages[:args.limit]
    if not pages:
        print("[ocr] 没有页面")
        return 2

    def one(p):
        t0 = time.perf_counter()
        rows = ocr_text.lines(p["image_path"])
        return {"page": p.get("pdf_page_number"),
                "ms": round((time.perf_counter() - t0) * 1000, 1),
                "rows": len(rows),
                "chars": sum(len(str(r.get("text") or "")) for r in rows)}

    # 预热模型，避免第一页把加载时间算进去
    ocr_text.lines(pages[0]["image_path"])

    t0 = time.perf_counter()
    seq = [one(p) for p in pages]
    seq_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        par = list(ex.map(one, pages))
    par_s = time.perf_counter() - t0

    seq_chars = sum(x["chars"] for x in seq)
    par_chars = sum(x["chars"] for x in par)
    report = {
        "book_id": args.book_id, "pages": len(pages),
        "workers": args.workers,
        "sequential_s": round(seq_s, 2),
        "parallel_s": round(par_s, 2),
        "speedup": round(seq_s / par_s, 2) if par_s else None,
        "sequential_ms_p50": statistics.median(x["ms"] for x in seq),
        "parallel_ms_p50": statistics.median(x["ms"] for x in par),
        "chars_ratio": round(par_chars / seq_chars, 4) if seq_chars else None,
        "per_page": {"sequential": seq, "parallel": par},
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_page"},
                     ensure_ascii=False, indent=2))
    print(f"[ocr] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
