"""C09/C08：官方测试集端到端评测（真实音频进入 ASR，不用 TXT 当答案）。

两种模式：
  --page-id  P1       走 POST /api/qa（页级）
  --video-id vid_xxx  走 POST /api/videos/{id}/interact（整书成片）

计时口径：本工具只能测到“HTTP 返回 + 首段音频可下载”的开发侧延迟；
官方 2 秒以用户实际听到首音为准，因此结果里 `audible_first_verified=false`，
需要回环录音/第三方拍摄另行核验，不能把 HTTP 时间冒充官方口径。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def run(manifest: Path, base: str, *, page_id: str = "", video_id: str = "",
        limit: int = 0, out: Path | None = None) -> dict:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    rows = data.get("rows") or []
    if limit:
        rows = rows[:limit]
    results = []
    with httpx.Client(timeout=180.0) as client:
        for row in rows:
            audio = Path(row["audio_path"])
            t0 = time.time()
            rec = {"query_id": row["query_id"], "book": row.get("book"),
                   "task_type": row.get("task_type"),
                   "required": row.get("required", False),
                   "query_language": "", "answer_language": "",
                   "actual_answer": "", "actual_actions": [],
                   "evidence": [], "speech_end": None,
                   "audible_first_answer": False,
                   "audible_first_verified": False,
                   "latency_ms": None, "failure_reason": "",
                   "http_status": None, "correctness_review": "unreviewed"}
            if not audio.is_file():
                rec["failure_reason"] = "missing_audio"
                results.append(rec)
                continue
            try:
                with open(audio, "rb") as f:
                    if video_id:
                        r = client.post(
                            f"{base}/api/videos/{video_id}/interact",
                            files={"audio": (audio.name, f, "audio/wav")},
                            data={"frame_time_ms": "0"})
                    else:
                        r = client.post(
                            f"{base}/api/qa",
                            files={"audio": (audio.name, f, "audio/wav")},
                            data={"page_id": page_id})
                rec["http_status"] = r.status_code
                if r.status_code != 200:
                    rec["failure_reason"] = f"http_{r.status_code}"
                    rec["latency_ms"] = int((time.time() - t0) * 1000)
                    results.append(rec)
                    continue
                body = r.json()
                rec["query_language"] = body.get("language", "")
                rec["answer_language"] = body.get("answer_language", "")
                rec["actual_answer"] = body.get("answer", "")
                rec["actual_actions"] = body.get("actions", [])
                rec["evidence"] = body.get("evidence", [])
                audio_url = body.get("audio_url") or body.get("url") or ""
                if audio_url:
                    # 以“首段音频可取得”作为开发侧代理，不冒充真实首音。
                    try:
                        a0 = time.time()
                        ar = client.get(base + audio_url)
                        if ar.status_code == 200:
                            rec["audible_first_answer"] = True
                            rec["latency_ms"] = int((a0 - t0) * 1000)
                    except Exception as exc:             # noqa: BLE001
                        rec["failure_reason"] = f"audio_fetch:{exc}"
                if rec["latency_ms"] is None:
                    rec["latency_ms"] = int((time.time() - t0) * 1000)
            except Exception as exc:                     # noqa: BLE001
                rec["failure_reason"] = f"{type(exc).__name__}: {exc}"
                rec["latency_ms"] = int((time.time() - t0) * 1000)
            results.append(rec)
    ok = [r for r in results if not r["failure_reason"]]
    lat = sorted(r["latency_ms"] for r in ok if r["latency_ms"] is not None)
    summary = {
        "total": len(results),
        "success": len(ok),
        "failed": len(results) - len(ok),
        "latency_ms_p50": lat[len(lat) // 2] if lat else None,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))]
        if lat else None,
        "audible_first_proxy": sum(1 for r in ok if r["audible_first_answer"]),
        "audible_first_verified": False,
        "note": "HTTP/首段音频代理计时，不等于官方“用户实际听到首音”；"
                "TXT 未注入运行时，失败行全部保留。",
    }
    report = {"manifest": str(manifest), "base": base,
              "page_id": page_id, "video_id": video_id,
              "summary": summary, "results": results}
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"[Eval] -> {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest",
                    default=str(ROOT / "data" / "eval" / "official_suite.json"))
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--page-id", default="")
    ap.add_argument("--video-id", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "data" / "reports"
                                          / "competition_e2e.json"))
    args = ap.parse_args(argv)
    if not args.page_id and not args.video_id:
        raise SystemExit("必须给 --page-id 或 --video-id")
    run(Path(args.manifest), args.base_url, page_id=args.page_id,
        video_id=args.video_id, limit=args.limit, out=Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
