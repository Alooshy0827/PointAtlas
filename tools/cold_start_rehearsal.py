"""全新 PDF 一次冷启动演练：导入 → 生成 → 验收，全程零人工。

计时口径：
    t0 = 进程启动（脚本第一行前由 run 记录）
    t_import = import_pdf 完成（逐页渲染/OCR/清单）
    t_total = book_pipeline.start 返回（成片发布 + 索引）
    冷启动预算按 t_total ≤ 480 秒判分（官方“不超过 8 分钟”）。

数据隔离：默认写到 data/coldstart_<book>_<时间>/，通过 POINTATLAS_DATA_DIR
让 backend.config 把 books/output/jobs 全部落到该目录，不碰现场演示缓存。

用法：
  python -m tools.cold_start_rehearsal \
    --pdf "<官方素材>/中文绘本02.pdf" --language zh \
    --data-dir data/coldstart_cn02 --clean
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--language", default="zh", choices=("zh", "en", "auto"))
    ap.add_argument("--title", default="")
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--clean", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    t0 = time.time()
    pdf = Path(args.pdf)
    if not pdf.is_file():
        raise SystemExit(f"PDF 不存在：{pdf}")
    data_dir = Path(args.data_dir) if args.data_dir else (
        ROOT / "data" / f"coldstart_{pdf.stem}_{time.strftime('%Y%m%d_%H%M%S')}")
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    if args.clean and data_dir.exists():
        import shutil
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["POINTATLAS_DATA_DIR"] = str(data_dir)
    # 冷启动默认走快速成片，不逐页调用 14B；现场需要 AI 页视频时另行开启。
    os.environ.setdefault("BOOK_VIDEO_MODE", "fast")
    os.environ.setdefault("BOOK_AI_VIDEO", "0")
    os.environ.setdefault("BOOK_IMPORT_OCR_ALL", "1")

    from backend import book_pipeline, book_store
    from backend.agents import book_import

    t_import0 = time.time()
    manifest = book_import.import_pdf(pdf, language=args.language,
                                      title=args.title)
    t_import = time.time() - t_import0
    book_id = manifest["book_id"]
    job = book_pipeline.start(book_id, manifest,
                              idempotency_key=f"coldstart:{book_id}")
    current = book_store.load_current(book_id) or {}
    total = time.time() - t0
    report = {
        "pdf": str(pdf),
        "book_id": book_id,
        "title": manifest.get("title"),
        "language": manifest.get("source_language"),
        "page_count": manifest.get("page_count"),
        "body_page_count": manifest.get("body_page_count"),
        "data_dir": str(data_dir),
        "job_id": job.get("job_id"),
        "state": job.get("state"),
        "import_s": round(t_import, 2),
        "total_s": round(total, 2),
        "within_8min": total <= 480,
        "video_id": current.get("video_id"),
        "duration_s": current.get("duration_s"),
        "width": current.get("width"),
        "height": current.get("height"),
        "fps": current.get("fps"),
        "media_ready": bool(current.get("media_ready")),
        "interaction_ready": bool(current.get("interaction_ready")),
        "coverage": current.get("coverage"),
        "timings": current.get("timings"),
        "errors": job.get("errors") or [],
        "mode": current.get("mode"),
        "manual_intervention": False,
    }
    out = Path(args.out) if args.out else (
        ROOT / "data" / "reports" / f"coldstart_{book_id}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"报告：{out}")
    return 0 if (report["media_ready"] and report["interaction_ready"]
                 and report["within_8min"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
