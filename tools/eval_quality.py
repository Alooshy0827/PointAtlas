"""三维评测汇总：延迟 P50/P95、QA 正确率、生成质量 rubric。

用法：
  python tools/eval_quality.py                    # 自动取最新 book_smoke 报告
  python tools/eval_quality.py --report data/reports/book_smoke_xxx.json
  python tools/eval_quality.py --qa data/eval/qa_results.json
  python tools/eval_quality.py --rubric data/eval/quality_rubric.csv

QA 文件格式（数组）：
  [{"question": "...", "answer": "...", "expected_keywords": ["..."]}]

Rubric CSV 列：page_id,dimension,score（score 1-5）

输出：data/reports/eval_summary_<时间戳>.json
"""
import argparse
import csv
import json
import statistics
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "data" / "reports"


def percentile(values: list[float], p: float) -> float:
    """nearest-rank 百分位，样本少时也比插值好解释。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = max(1, min(len(ordered), int(round(p / 100.0 * len(ordered)))))
    return float(ordered[rank - 1])


def summarize_latency(pages: list[dict]) -> dict:
    totals = [float(p.get("seconds") or 0) for p in pages]
    stages: dict[str, list[float]] = {}
    for page in pages:
        for step in page.get("pipeline") or []:
            agent = step.get("agent") or "unknown"
            stages.setdefault(agent, []).append(float(step.get("ms") or 0))
    return {
        "pages": len(pages),
        "total_s": _stats(totals),
        "stages_ms": {k: _stats(v) for k, v in sorted(stages.items())},
    }


def _stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "n": len(values),
        "p50": round(statistics.median(values), 2),
        "p95": round(percentile(values, 95), 2),
        "max": round(max(values), 2),
    }


def summarize_qa(items: list[dict]) -> dict:
    hit = 0
    details = []
    for item in items:
        answer = str(item.get("answer") or "").lower()
        keywords = [str(k).lower() for k in item.get("expected_keywords") or []]
        ok = bool(keywords) and all(k in answer for k in keywords)
        hit += int(ok)
        details.append({"question": item.get("question", ""), "ok": ok})
    total = len(items)
    return {
        "total": total,
        "correct": hit,
        "accuracy": round(hit / total, 4) if total else 0.0,
        "details": details,
    }


def summarize_rubric(rows: list[dict]) -> dict:
    by_dim: dict[str, list[float]] = {}
    for row in rows:
        dim = str(row.get("dimension") or "").strip()
        if not dim:
            continue
        try:
            score = float(row.get("score"))
        except (TypeError, ValueError):
            continue
        by_dim.setdefault(dim, []).append(score)
    return {k: round(statistics.mean(v), 2) for k, v in sorted(by_dim.items())}


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", help="book_smoke 报告路径，缺省取最新")
    parser.add_argument("--qa", help="QA 评测结果 JSON")
    parser.add_argument("--rubric", help="生成质量评分 CSV")
    args = parser.parse_args()

    if args.report:
        report_path = Path(args.report)
    else:
        candidates = sorted(REPORTS.glob("book_smoke_*.json"))
        if not candidates:
            print("没有找到 data/reports/book_smoke_*.json")
            return 2
        report_path = candidates[-1]

    report = _load_json(report_path)
    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_report": str(report_path.relative_to(ROOT)),
        "latency": summarize_latency(report.get("pages") or []),
    }

    lat = summary["latency"]["total_s"]
    print(f"页面延迟：n={lat['n']} P50={lat['p50']}s "
          f"P95={lat['p95']}s max={lat['max']}s")
    for agent, st in summary["latency"]["stages_ms"].items():
        print(f"  {agent:<16} P50={st['p50']:>8.1f}ms "
              f"P95={st['p95']:>8.1f}ms max={st['max']:>8.1f}ms")

    if args.qa:
        qa = summarize_qa(_load_json(Path(args.qa)))
        summary["qa"] = qa
        print(f"QA 正确率：{qa['correct']}/{qa['total']} "
              f"= {qa['accuracy'] * 100:.1f}%")

    if args.rubric:
        with open(args.rubric, encoding="utf-8-sig", newline="") as f:
            rubric = summarize_rubric(list(csv.DictReader(f)))
        summary["rubric"] = rubric
        print("生成质量（1-5）：" + "，".join(
            f"{k} {v}" for k, v in rubric.items()))

    out = REPORTS / f"eval_summary_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"已写入 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
