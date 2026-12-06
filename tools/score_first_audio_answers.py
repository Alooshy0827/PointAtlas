"""把回环录音报告里的 ASR 问题 + 系统回答按 0/1 判分（端到端口径）。

- qa：回答命中 `data/eval/answer_key.json` 关键词记 1；
- playback/locate/click：HTTP 成功且未报 no_sound 记 1（动作执行已在
  `run_official_script` 里单独验证）。
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-audio", required=True)
    ap.add_argument("--book", required=True)
    ap.add_argument("--suite", default=str(ROOT / "data" / "eval"
                                           / "official_suite.json"))
    ap.add_argument("--key", default=str(ROOT / "data" / "eval"
                                         / "answer_key.json"))
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    report = json.loads(Path(args.first_audio).read_text(encoding="utf-8"))
    suite = json.loads(Path(args.suite).read_text(encoding="utf-8"))
    key = (json.loads(Path(args.key).read_text(encoding="utf-8"))
           .get(args.book) or {})
    meta = {r["query_id"]: r for r in suite.get("rows") or []
            if r.get("book") == args.book}
    rows = []
    for item in report.get("results") or []:
        qid = item.get("query_id") or ""
        m = meta.get(qid) or {}
        expected = key.get(qid) or {}
        typ = m.get("task_type") or "qa"
        ans = str(item.get("answer") or "")
        if typ == "qa" and expected.get("keywords"):
            kws = [str(k).lower() for k in expected["keywords"]]
            score = int(bool(ans and any(k in ans.lower() for k in kws)))
            reason = "" if score else "回答未命中关键词"
        else:
            score = int(bool(item.get("ok")))
            reason = "" if score else (item.get("failure_reason") or "失败")
        rows.append({
            "query_id": qid, "order": m.get("script_order"), "type": typ,
            "script_text": item.get("script_text"),
            "asr_query": item.get("query"), "answer": ans,
            "expected": expected.get("expected", ""),
            "latency_ms": item.get("latency_ms"), "score": score,
            "reason": reason,
        })
    total = len(rows)
    correct = sum(r["score"] for r in rows)
    qa = [r for r in rows if r["type"] == "qa"]
    out = Path(args.out) if args.out else (
        ROOT / "data" / "reports" / f"first_audio_score_{args.book}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "book": args.book, "total": total, "correct": correct,
        "accuracy": round(correct / total, 4) if total else None,
        "qa_total": len(qa), "qa_correct": sum(r["score"] for r in qa),
        "qa_accuracy": round(sum(r["score"] for r in qa) / len(qa), 4)
        if qa else None,
        "avg_latency_ms": round(sum(r["latency_ms"] or 0 for r in rows)
                                / max(1, total), 1),
        "rows": rows,
    }
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    with open(out.with_suffix(".csv"), "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["query_id", "order", "type", "script_text", "asr_query",
                     "answer", "expected", "latency_ms", "score", "reason"])
        for r in rows:
            wr.writerow([r[k] for k in ("query_id", "order", "type",
                                        "script_text", "asr_query", "answer",
                                        "expected", "latency_ms", "score",
                                        "reason")])
    print(json.dumps({k: summary[k] for k in (
        "book", "total", "correct", "accuracy", "qa_total", "qa_correct",
        "qa_accuracy", "avg_latency_ms")}, ensure_ascii=False, indent=2))
    print(f"报告：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
