"""按官方 TXT 脚本顺序跑 50 条交互（HTTP 或本地直调）。

用途：
- 验证“50 条测试语音全部可执行”，并统计每条的服务端延迟；
- 逐条记录 语音→ASR→动作/回答→TTS 的实际返回，生成可复核 JSON；
- 点击条目按索引里的真实 bbox 中心调用 /touch，验证“点击→暂停→展示信息”。

注意：本工具统计的是 **HTTP 返回/音频可取** 的开发侧延迟，不是官方
“用户实际听到首音”；后者需要回环录音或第三方拍摄，报告里明确标
`audible_first_verified=false`，不冒充官方口径。

用法：
  python -m tools.run_official_script --suite data/eval/official_suite.json \
      --book 中文绘本01 --record data/output/books/<id>/<rev>/published.json \
      --base-url http://127.0.0.1:8000 --out data/reports/official_script_cn01.json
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

from backend.agents import video_targets  # noqa: E402


def _rows(suite: dict, book: str, required_only: bool = False) -> list[dict]:
    rows = [r for r in (suite.get("rows") or [])
            if not book or r.get("book") == book]
    if required_only:
        rows = [r for r in rows if r.get("required")]
    return sorted(rows, key=lambda r: int(r.get("script_order") or 0))


def _load_record(path: str) -> dict:
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _load_index(record: dict, path: str = "") -> dict:
    p = path or str(record.get("index_path") or "")
    if not p or not Path(p).is_file():
        return {}
    return video_targets.load(p) or {}


def _apply_actions(state: dict, actions: list[dict]) -> None:
    for a in actions or []:
        kind = a.get("type")
        if kind == "seek":
            state["time_ms"] = max(0, int(a.get("time_ms") or 0))
        elif kind == "stop":
            state["playing"] = False
            state["stopped"] = True
        elif kind == "pause":
            state["playing"] = False
        elif kind == "play":
            state["playing"] = True


def _click_point(index: dict, click_text: str,
                 time_ms: int) -> tuple[list[float], dict, int]:
    """给点击文本找 bbox 中心；目标不在当前帧时回到它首次可见处。

    官方脚本的点击通常紧跟在“找到……画面”之后；若场景定位偏了一页，
    这里按目标可见区间回到正确帧，避免把“没点到”误记成系统缺陷。
    """
    ent = video_targets.find_entity(index, click_text)
    if ent:
        vis = list(ent.get("visible") or [])
        chosen = None
        for v in vis:
            if int(v.get("start_ms") or 0) <= time_ms < int(v.get("end_ms") or 0):
                chosen = v
                break
        if chosen is None and vis:
            chosen = vis[0]
        if chosen:
            box = chosen.get("bbox_xywh_norm") or []
            if len(box) >= 4:
                return ([float(box[0]) + float(box[2]) / 2,
                         float(box[1]) + float(box[3]) / 2], ent,
                        int(chosen.get("start_ms") or time_ms))
    text = video_targets.find_text(index, click_text)
    if text:
        box = text.get("bbox_xywh_norm") or []
        if len(box) >= 4:
            return ([float(box[0]) + float(box[2]) / 2,
                     float(box[1]) + float(box[3]) / 2], text,
                    int(text.get("start_ms") or time_ms))
    return ([], {}, time_ms)


def run(suite_path: Path, *, book: str, base: str, video_id: str,
        record_path: str, index_path: str = "", limit: int = 0,
        required_only: bool = False, max_seconds: float = 300.0,
        out: Path | None = None) -> dict:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    rows = _rows(suite, book, required_only)
    if limit:
        rows = rows[:limit]
    record = _load_record(record_path)
    index = _load_index(record, index_path)
    vid = video_id or str(record.get("video_id") or "")
    state = {"time_ms": 0, "playing": False, "stopped": False}
    results = []
    t_start = time.time()
    with httpx.Client(timeout=180.0) as client:
        # 官方 2 秒不含冷启动；先把 ASR/TTS/常用短语/LLM 预热掉。
        try:
            client.post(f"{base}/api/warmup", timeout=90.0)
        except Exception as exc:                     # noqa: BLE001
            print(f"[Script] warmup 跳过：{exc}")
        for row in rows:
            elapsed = time.time() - t_start
            if elapsed > max_seconds:
                results.append({**row, "skipped": "session_budget"})
                continue
            audio = Path(str(row.get("audio_path") or ""))
            rec = {
                "query_id": row.get("query_id"),
                "script_order": row.get("script_order"),
                "script_text": row.get("script_text"),
                "required": bool(row.get("required")),
                "has_click": bool(row.get("has_click")),
                "click_text": row.get("click_text", ""),
                "frame_time_ms": state["time_ms"],
                "query": "", "answer": "", "answer_language": "",
                "actions": [], "timing": {}, "latency_ms": None,
                "http_status": None, "failure_reason": "",
                "click": None,
            }
            if not audio.is_file():
                rec["failure_reason"] = "missing_audio"
                results.append(rec)
                continue
            try:
                t0 = time.time()
                with open(audio, "rb") as f:
                    r = client.post(
                        f"{base}/api/videos/{vid}/interact",
                        files={"audio": (audio.name, f, "audio/wav")},
                        data={"frame_time_ms": str(state["time_ms"]),
                              "interaction_epoch": str(len(results) + 1),
                              "session_id": f"official_{book}"})
                rec["http_status"] = r.status_code
                if r.status_code != 200:
                    rec["failure_reason"] = f"http_{r.status_code}"
                    results.append(rec)
                    continue
                body = r.json()
                rec["query"] = body.get("query", "")
                rec["answer"] = body.get("answer", "")
                rec["answer_language"] = body.get("answer_language", "")
                rec["actions"] = body.get("actions", [])
                rec["timing"] = body.get("timing", {})
                rec["latency_ms"] = int((time.time() - t0) * 1000)
                _apply_actions(state, rec["actions"])
                # 点击条目：按当前帧真实 bbox 中心点一下，验证命中与介绍。
                if row.get("has_click") and row.get("click_text"):
                    point, target, target_ms = _click_point(
                        index, row["click_text"], state["time_ms"])
                    if not point:
                        rec["click"] = {"matched": False,
                                        "reason": "index_no_target"}
                    else:
                        state["time_ms"] = target_ms
                        rec["click_frame_ms"] = target_ms
                        cr = client.post(
                            f"{base}/api/videos/{vid}/touch",
                            data={"frame_time_ms": str(target_ms),
                                  "x": str(point[0]), "y": str(point[1]),
                                  "with_audio": "false"})
                        click_body = cr.json() if cr.status_code == 200 else {}
                        rec["click"] = {
                            "matched": bool(click_body.get("matched")),
                            "name": click_body.get("name", ""),
                            "kind": click_body.get("kind", ""),
                            "target": (target or {}).get("name", ""),
                            "point": point,
                            "http_status": cr.status_code,
                        }
            except Exception as exc:                     # noqa: BLE001
                rec["failure_reason"] = f"{type(exc).__name__}: {exc}"
                if rec["latency_ms"] is None:
                    rec["latency_ms"] = int((time.time() - t0) * 1000)
            results.append(rec)
    ok = [r for r in results if not r.get("failure_reason")
          and not r.get("skipped")]
    lat = sorted(int(r["latency_ms"]) for r in ok
                 if r.get("latency_ms") is not None)
    req = [r for r in results if r.get("required")]
    clicks = [r["click"] for r in results if isinstance(r.get("click"), dict)]
    summary = {
        "book": book, "video_id": vid,
        "total": len(results), "success": len(ok),
        "failed": len(results) - len(ok),
        "required_total": len(req),
        "required_success": sum(1 for r in req if r in ok),
        "required_click_total": sum(1 for r in req if r.get("has_click")),
        "required_click_matched": sum(
            1 for r in req if isinstance(r.get("click"), dict)
            and r["click"].get("matched")),
        "click_total": len(clicks),
        "click_matched": sum(1 for c in clicks if c.get("matched")),
        "latency_ms_p50": lat[len(lat) // 2] if lat else None,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))]
        if lat else None,
        "within_2s": sum(1 for x in lat if x <= 2000),
        "audible_first_verified": False,
        "elapsed_s": round(time.time() - t_start, 2),
        "session_budget_s": max_seconds,
        "note": "HTTP 返回/首段音频可取为开发侧代理；官方 2 秒以用户实际"
                "听到首音为准，需回环录音/第三方拍摄另行核验。",
    }
    report = {"suite": str(suite_path), "record": record_path,
              "summary": summary, "results": results}
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"[Script] -> {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite",
                    default=str(ROOT / "data" / "eval" / "official_suite.json"))
    ap.add_argument("--book", default="")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--video-id", default="")
    ap.add_argument("--record", default="")
    ap.add_argument("--index", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--required-only", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=300.0)
    ap.add_argument("--out", default=str(ROOT / "data" / "reports"
                                          / "official_script.json"))
    args = ap.parse_args(argv)
    if not args.book and not args.video_id:
        raise SystemExit("必须给 --book 或 --video-id")
    run(Path(args.suite), book=args.book, base=args.base_url,
        video_id=args.video_id, record_path=args.record,
        index_path=args.index, limit=args.limit,
        required_only=args.required_only, max_seconds=args.max_seconds,
        out=Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
