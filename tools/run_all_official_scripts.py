"""一次跑完官方六本 × 50 条脚本，输出统一命名的报告。

前置：后端已在 --base-url 启动，且 data/reports/official_fullrun.json 已有六本
book_id / video_id。

用法：
    python -m tools.run_all_official_scripts --base-url http://127.0.0.1:8010
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import run_official_script  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8010")
    ap.add_argument("--suite", default="data/eval/official_suite.json")
    ap.add_argument("--fullrun", default="data/reports/official_fullrun.json")
    ap.add_argument("--out-dir", default="data/reports")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--book", default="", help="只跑一本（书名，如 英文绘本03）")
    args = ap.parse_args(argv)

    fullrun = json.loads(Path(args.fullrun).read_text(encoding="utf-8"))
    books = [b for b in fullrun.get("books") or [] if b.get("ok")]
    if args.book:
        books = [b for b in books if b.get("book") == args.book]
    if not books:
        print("[all] 没有已就绪的书")
        return 2
    base = args.base_url.rstrip("/")
    for _ in range(60):
        try:
            if httpx.get(f"{base}/api/health", timeout=2).status_code == 200:
                break
        except Exception:                            # noqa: BLE001
            time.sleep(2)
    else:
        print(f"[all] 后端不可用：{base}")
        return 3

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_ok = True
    for b in books:
        book = b["book"]
        book_id = b["book_id"]
        record = ROOT / "data" / "official_fullrun" / "books" / "imported" \
            / book_id / "current.json"
        if not record.exists():
            print(f"[all] {book} 缺少 current.json：{record}")
            all_ok = False
            continue
        out = out_dir / f"official_script_{book}.json"
        print(f"[all] {book} ...")
        result = run_official_script.run(
            Path(args.suite), book=book, base=base,
            video_id=b.get("video_id", ""), record_path=str(record),
            limit=args.limit, max_seconds=900.0, out=out)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        s = result.get("summary") or {}
        print(f"[all] {book}: {s.get('success')}/{s.get('total')} "
              f"p50={s.get('latency_ms_p50')}ms")
        all_ok = all_ok and s.get("success") == s.get("total")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
