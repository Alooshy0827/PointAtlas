"""按官方 50 条脚本做离线 0/1 判分（不跑 ASR/LLM）。

口径：
- playback：播放/暂停/继续/结束是否产生正确动作；
- locate：是否真的 seek/highlight 到某个画面（目标页正确性另见
  `scene_caption`，供人工复核）；
- qa：先走 interaction 确定性回答，答不了再用 book_qa.fast_answer；
  按 `data/eval/answer_key.json` 的关键词做 0/1；没有 LLM 兜底，避免
  用不可复现的模型输出冒充可复现分数；
- click：按 click_text 找目标框中心调用 interaction.touch，命中才得分。

用法：
  python -m tools.score_official_answers --book 中文绘本01 \
    --record data/books/imported/0d57a51e6575/current.json
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import book_qa, interaction  # noqa: E402
from backend.agents import video_targets  # noqa: E402

PLAYBACK_EXPECT = {
    "播放": "play", "play": "play",
    "暂停": "pause", "pause": "pause",
    "继续": "play", "continue": "play",
    "结束播放": "stop", "stop": "stop",
}


def _tokens(text: str) -> set[str]:
    out = set(re.findall(r"[a-z]{2,}", str(text or "").lower()))
    for seg in re.findall(r"[\u3400-\u9fff]+", str(text or "")):
        for n in (2, 3):
            for i in range(max(0, len(seg) - n + 1)):
                out.add(seg[i:i + n])
    return out


def _click_target(text: str) -> str:
    part = str(text or "").split("|")[0]
    return re.sub(r"^\s*点击\s*", "", part).strip()


def _visible_box(ent: dict, current: int) -> tuple[int, list[float]] | None:
    best = None
    for v in ent.get("visible") or []:
        start, end = int(v.get("start_ms") or 0), int(v.get("end_ms") or 0)
        box = v.get("bbox_xywh_norm") or []
        if len(box) < 4:
            continue
        if start <= current < end:
            return current, box
        if best is None:
            best = (start + 100, box)
    return best


def _touch_target(index: dict, target: str, current: int,
                  language: str) -> dict:
    ent = video_targets.find_entity(index, target, language)
    if ent:
        got = _visible_box(ent, current)
        if got:
            t, box = got
            x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
            hit = interaction.touch(index, t, [x, y])
            return {"ok": bool(hit.get("matched")), "time_ms": t,
                    "name": hit.get("name") or "", "box": box,
                    "kind": "entity"}
    hit_text = video_targets.find_text(index, target)
    if hit_text:
        box = hit_text.get("bbox_xywh_norm") or []
        t = int(hit_text.get("start_ms") or current)
        if len(box) >= 4:
            x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
            hit = interaction.touch(index, t, [x, y])
            return {"ok": bool(hit.get("matched")), "time_ms": t,
                    "name": hit.get("name") or "", "box": box,
                    "kind": "text"}
    return {"ok": False, "time_ms": current, "name": "", "box": [],
            "kind": ""}


def score_book(book: str, record: dict, suite: dict, answer_key: dict) -> dict:
    index = json.loads(Path(record["index_path"]).read_text(encoding="utf-8"))
    rows = [r for r in suite.get("rows") or [] if r.get("book") == book]
    rows.sort(key=lambda r: int(r.get("script_order") or 0))
    memory: dict = {}
    current = 0
    out = []
    for row in rows:
        qid = str(row.get("query_id") or "")
        q = str(row.get("script_text") or "")
        lang = str(row.get("query_language") or "zh")
        typ = str(row.get("task_type") or "qa")
        expected_kind = str(row.get("expected_action_kind") or "answer")
        key = answer_key.get(qid) or {}
        rec = {"query_id": qid, "script_order": row.get("script_order"),
               "task_type": typ, "query": q, "language": lang,
               "required": bool(row.get("required")),
               "expected": key.get("expected", ""), "actual": "",
               "score": 0, "reason": "", "scene_caption": "",
               "click": "", "click_ok": None, "needs_llm": False,
               "frame_time_ms": 0}
        if typ == "playback":
            rec["frame_time_ms"] = current
            res = interaction.respond(index, q, frame_time_ms=current,
                                      language=lang, video_record=record,
                                      memory=memory)
            kinds = [a.get("type") for a in res.get("actions") or []]
            want = next((PLAYBACK_EXPECT[k] for k in sorted(
                PLAYBACK_EXPECT, key=len, reverse=True)
                if k in q.lower()), "")
            rec["actual"] = "/".join(str(k) for k in kinds) or str(
                res.get("answer") or "")
            rec["score"] = int(bool(want and want in kinds))
            rec["reason"] = "" if rec["score"] else f"缺动作 {want}"
        elif typ == "locate" and expected_kind == "seek":
            scene = video_targets.find_scene(index, q, lang)
            if scene:
                current = int(scene.get("start_ms") or 0) + 100
                rec["scene_caption"] = str(scene.get("caption") or "")[:120]
            res = interaction.respond(index, q, frame_time_ms=current,
                                      language=lang, video_record=record,
                                      memory=memory)
            kinds = [a.get("type") for a in res.get("actions") or []]
            rec["actual"] = "/".join(str(k) for k in kinds) or str(
                res.get("answer") or "")
            rec["score"] = int("seek" in kinds)
            rec["reason"] = "" if rec["score"] else "未产生 seek"
        elif typ == "locate":
            res = interaction.respond(index, q, frame_time_ms=current,
                                      language=lang, video_record=record,
                                      memory=memory)
            kinds = [a.get("type") for a in res.get("actions") or []]
            rec["actual"] = "/".join(str(k) for k in kinds) or str(
                res.get("answer") or "")
            rec["score"] = int(any(k in ("highlight_text", "highlight_entity")
                                   for k in kinds))
            rec["reason"] = "" if rec["score"] else "未产生 highlight"
        else:
            rec["frame_time_ms"] = current
            res = interaction.respond(index, q, frame_time_ms=current,
                                      language=lang, video_record=record,
                                      memory=memory)
            ans = str(res.get("answer") or "").strip()
            source = "interaction"
            if res.get("needs_llm") or not ans:
                ans = book_qa.fast_answer(
                    record, index, q, frame_time_ms=current,
                    language=lang, memory=memory) or ""
                source = "fast"
            rec["actual"] = ans
            rec["source"] = source
            kws = [str(k) for k in (key.get("keywords") or [])]
            low = ans.lower()
            rec["score"] = int(bool(ans and any(k.lower() in low
                                                for k in kws)))
            rec["reason"] = "" if rec["score"] else (
                "无答案" if not ans else "答案未命中关键词")
            rec["needs_llm"] = not bool(ans)
        if row.get("click_text"):
            target = _click_target(row.get("click_text"))
            use_lang = "en" if re.search(r"[A-Za-z]", target) else "zh"
            hit = _touch_target(index, target, current, use_lang)
            rec["click"] = target
            rec["click_ok"] = hit["ok"]
            if hit["ok"]:
                current = hit["time_ms"]
                if hit.get("kind") == "entity" and hit.get("name"):
                    memory["last_entity_name"] = hit["name"]
            if not hit["ok"] and rec["score"]:
                rec["score"] = 0
                rec["reason"] = f"点击未命中：{target}"
        out.append(rec)
    total = len(out)
    correct = sum(r["score"] for r in out)
    required = [r for r in out if r["required"]]
    by_type = {}
    for t in ("playback", "locate", "qa"):
        items = [r for r in out if r["task_type"] == t]
        by_type[t] = {
            "total": len(items),
            "correct": sum(r["score"] for r in items),
            "accuracy": round(sum(r["score"] for r in items) / len(items), 4)
            if items else None,
        }
    return {
        "book": book,
        "record": record.get("video_id"),
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else None,
        "required_total": len(required),
        "required_correct": sum(r["score"] for r in required),
        "required_accuracy": round(
            sum(r["score"] for r in required) / len(required), 4)
        if required else None,
        "by_type": by_type,
        "needs_llm": sum(1 for r in out if r["needs_llm"]),
        "rows": out,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True)
    ap.add_argument("--record", required=True)
    ap.add_argument("--suite", default=str(ROOT / "data" / "eval"
                                           / "official_suite.json"))
    ap.add_argument("--key", default=str(ROOT / "data" / "eval"
                                         / "answer_key.json"))
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    record = json.loads(Path(args.record).read_text(encoding="utf-8"))
    suite = json.loads(Path(args.suite).read_text(encoding="utf-8"))
    key = json.loads(Path(args.key).read_text(encoding="utf-8"))
    report = score_book(args.book, record, suite, key.get(args.book) or {})
    out = Path(args.out) if args.out else (
        ROOT / "data" / "reports"
        / f"answer_eval_{args.book}_{record.get('video_id', '')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    csv_path = out.with_suffix(".csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["query_id", "order", "type", "query", "expected",
                     "actual", "score", "reason", "click", "click_ok"])
        for r in report["rows"]:
            wr.writerow([r["query_id"], r["script_order"], r["task_type"],
                         r["query"], r["expected"], r["actual"], r["score"],
                         r["reason"], r["click"], r["click_ok"]])
    summary = {k: report[k] for k in (
        "book", "total", "correct", "accuracy", "required_total",
        "required_correct", "required_accuracy", "by_type", "needs_llm")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"报告：{out}\nCSV：{csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
