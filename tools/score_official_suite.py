"""官方 300 条脚本结果判分：执行成功、动作正确、点击命中、延迟。

输入是 `tools.run_official_script` 落盘的 `official_script_<book>.json`。
判分口径（可复现，不依赖 LLM）：
- playback：必须出现 play/pause/stop 动作；
- locate/highlight：必须出现 seek/highlight/touch 动作；
- click：click.matched=true；
- qa：答案非空且不是“没找到/不知道/失败”这类兜底；
- 任何 failure_reason / skipped 直接判失败。

用法：
  python -m tools.score_official_suite --reports-dir data/reports \
      --out data/reports/official_suite_score.json
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path


def _kind(text: str) -> str:
    low = str(text or "").lower()
    if any(w in low for w in ("暂停", "继续", "播放", "pause", "play",
                              "resume", "continue")):
        return "playback"
    if any(w in low for w in ("找到", "查找", "高亮", "where", "find",
                              "highlight")):
        return "locate"
    if "点击" in low or "click" in low:
        return "click"
    return "qa"


def _actions(rec: dict) -> list[str]:
    return [str(a.get("type") or "") for a in (rec.get("actions") or [])
            if isinstance(a, dict)]


def _action_ok(rec: dict) -> tuple[bool, str]:
    kinds = set(_actions(rec))
    kind = rec.get("expected_action_kind") or _kind(rec.get("script_text"))
    if kind == "playback":
        ok = bool(kinds & {"play", "pause", "stop"})
        return ok, "playback" if ok else "no_playback_action"
    if kind in ("seek", "highlight", "locate"):
        ok = bool(kinds & {"seek", "highlight", "touch"})
        return ok, "locate" if ok else "no_seek_action"
    if kind == "touch":
        click = rec.get("click") or {}
        ok = bool(click.get("matched"))
        return ok, "click" if ok else "click_miss"
    answer = str(rec.get("answer") or "").strip()
    bad = ("没看清", "再指一次", "不知道", "失败", "error",
           "抱歉", "没看清楚")
    ok = len(answer) >= 4 and not any(b in answer for b in bad)
    return ok, "answer" if ok else "empty_or_fallback"


def score(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for rec in data.get("results") or []:
        if rec.get("skipped"):
            rows.append({**rec, "ok": False, "why": "skipped"})
            continue
        if rec.get("failure_reason"):
            rows.append({**rec, "ok": False,
                         "why": rec["failure_reason"]})
            continue
        ok, why = _action_ok(rec)
        if ok and rec.get("has_click"):
            click = rec.get("click") or {}
            if not click.get("matched"):
                ok, why = False, "click_miss"
        rows.append({**rec, "ok": ok, "why": why})
    lat = sorted(int(r["latency_ms"]) for r in rows
                 if r.get("ok") and r.get("latency_ms") is not None)
    by_kind: dict[str, dict] = {}
    for r in rows:
        k = r.get("expected_action_kind") or _kind(r.get("script_text"))
        b = by_kind.setdefault(k, {"total": 0, "ok": 0})
        b["total"] += 1
        b["ok"] += 1 if r["ok"] else 0
    return {
        "book": data.get("summary", {}).get("book") or path.stem,
        "video_id": data.get("summary", {}).get("video_id", ""),
        "total": len(rows),
        "ok": sum(1 for r in rows if r["ok"]),
        "failed": [{"query_id": r.get("query_id"),
                    "script_text": r.get("script_text"),
                    "why": r.get("why")} for r in rows if not r["ok"]],
        "by_kind": by_kind,
        "latency_ms_p50": statistics.median(lat) if lat else None,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))]
        if lat else None,
        "within_2s": sum(1 for x in lat if x <= 2000),
        "rows": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports-dir", default="data/reports")
    ap.add_argument("--pattern", default="official_script_*.json")
    ap.add_argument("--out", default="data/reports/official_suite_score.json")
    ap.add_argument("--md", default="data/reports/official_suite_score.md")
    ap.add_argument("--books", default=(
        "中文绘本01,中文绘本02,中文绘本03,英文绘本01,英文绘本02,英文绘本03"))
    args = ap.parse_args()
    wanted = {b.strip() for b in args.books.split(",") if b.strip()}
    paths = sorted(Path(args.reports_dir).glob(args.pattern))
    latest: dict[str, Path] = {}
    for p in paths:
        try:
            book = json.loads(p.read_text(encoding="utf-8")).get(
                "summary", {}).get("book")
        except Exception:                            # noqa: BLE001
            continue
        if book in wanted:
            latest[book] = p                 # 同名书只取最后修改的一份
    books = [score(latest[b]) for b in sorted(latest)]
    total = sum(b["total"] for b in books)
    ok = sum(b["ok"] for b in books)
    lat = sorted(int(r["latency_ms"]) for b in books for r in b["rows"]
                 if r.get("ok") and r.get("latency_ms") is not None)
    report = {"books": books, "summary": {
        "books": len(books), "total": total, "ok": ok,
        "failed": total - ok,
        "within_2s": sum(1 for x in lat if x <= 2000),
        "latency_ms_p50": statistics.median(lat) if lat else None,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))]
        if lat else None,
    }}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    lines = ["# 官方 300 条脚本判分", "",
             f"- 书：{len(books)} 本；执行成功 {ok}/{total}；"
             f"失败 {total-ok}",
             f"- 延迟 P50 {report['summary']['latency_ms_p50']} ms，"
             f"P95 {report['summary']['latency_ms_p95']} ms，"
             f"≤2s {report['summary']['within_2s']}/{total}", "",
             "| 书 | 成功/总数 | playback | locate | qa | 失败项 |",
             "|---|---|---|---|---|---|"]
    for b in books:
        bk = b["by_kind"]
        def rate(k):
            x = bk.get(k)
            return f"{x['ok']}/{x['total']}" if x else "-"
        fails = "、".join(f"{x['query_id']}({x['why']})"
                          for x in b["failed"][:5]) or "-"
        lines.append(f"| {b['book']} | {b['ok']}/{b['total']} | "
                     f"{rate('playback')} | {rate('locate')} | "
                     f"{rate('qa')} | {fails} |")
    Path(args.md).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[score] {ok}/{total} → {out} / {args.md}")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
