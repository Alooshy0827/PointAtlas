"""官方六本绘本一次性全量导入 + 成片 + 索引，产出可复核报告。

用法：
    python -m tools.fullrun_official_books --fresh
    python -m tools.fullrun_official_books --books 中文绘本02,英文绘本02
    python -m tools.fullrun_official_books --data-dir data/official_fullrun

每本独立计时；失败不中断后续书，最后汇总 data/reports/official_fullrun.json。
默认快速成片（静态页 + 旁白），零人工、零 GPU 动画，保证 8 分钟内可完成。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BOOK_DIR = ROOT / "data" / "official_books"
BOOKS = ("中文绘本01", "中文绘本02", "中文绘本03",
         "英文绘本01", "英文绘本02", "英文绘本03")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--books", default=",".join(BOOKS))
    ap.add_argument("--data-dir", default="data/official_fullrun")
    ap.add_argument("--fresh", action="store_true", help="清空数据目录后重跑")
    ap.add_argument("--out", default="data/reports/official_fullrun.json")
    args = ap.parse_args(argv)

    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    if args.fresh and data_dir.exists():
        import shutil
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["POINTATLAS_DATA_DIR"] = str(data_dir)
    os.environ.setdefault("BOOK_VIDEO_MODE", "fast")
    os.environ.setdefault("BOOK_AI_VIDEO", "0")
    os.environ.setdefault("BOOK_IMPORT_OCR_ALL", "1")
    os.environ.setdefault("POINTATLAS_OCR_SR", "off")

    from backend import book_pipeline, book_store
    from backend.agents import book_import
    from backend import book_db

    books = [b.strip() for b in args.books.split(",") if b.strip()]
    report = {"data_dir": str(data_dir), "started": time.time(),
              "books": [], "summary": {}}
    for name in books:
        pdf = BOOK_DIR / f"{name}.pdf"
        item = {"book": name, "pdf": str(pdf), "ok": False}
        if not pdf.exists():
            item["error"] = "pdf_missing"
            report["books"].append(item)
            continue
        lang = "en" if name.startswith("英文") else "zh"
        t0 = time.time()
        try:
            manifest = book_import.import_pdf(pdf, language=lang, title=name)
            item["import_s"] = round(time.time() - t0, 2)
            item["book_id"] = manifest.get("book_id")
            item["pages"] = manifest.get("body_page_count")
            job = book_pipeline.start(
                manifest["book_id"], manifest,
                idempotency_key=f"official_fullrun:{manifest['book_id']}")
            current = book_store.load_current(manifest["book_id"]) or {}
            item.update({
                "job_id": job.get("job_id"),
                "state": job.get("state"),
                "total_s": round(time.time() - t0, 2),
                "video_id": current.get("video_id"),
                "duration_s": current.get("duration_s"),
                "width": current.get("width"),
                "height": current.get("height"),
                "fps": current.get("fps"),
                "media_ready": bool(current.get("media_ready")),
                "interaction_ready": bool(current.get("interaction_ready")),
                "coverage_missing": (current.get("coverage") or {}).get("missing"),
                "timings": current.get("timings"),
                "errors": job.get("errors") or [],
                "ok": bool(current.get("media_ready")
                           and current.get("interaction_ready")),
            })
        except Exception as exc:                     # noqa: BLE001
            item["error"] = f"{type(exc).__name__}: {exc}"
            item["trace"] = traceback.format_exc()[-1200:]
        report["books"].append(item)
        print(f"[fullrun] {name}: ok={item.get('ok')} "
              f"{item.get('total_s', '?')}s {item.get('error', '')}")

    ok = [b for b in report["books"] if b.get("ok")]
    report["summary"] = {
        "books": len(report["books"]), "ok": len(ok),
        "failed": len(report["books"]) - len(ok),
        "pages": sum(int(b.get("pages") or 0) for b in ok),
        "total_s": round(sum(float(b.get("total_s") or 0) for b in ok), 1),
        "db": book_db.status(),
    }
    report["finished"] = time.time()
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"[fullrun] {len(ok)}/{len(books)} 本就绪 → {out}")
    return 0 if len(ok) == len(books) else 1


if __name__ == "__main__":
    raise SystemExit(main())
