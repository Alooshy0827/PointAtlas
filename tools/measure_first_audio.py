"""用回环录音测“话音结束 → 用户实际听到 TTS 首音”。

与 `eval_competition_e2e.py` 的区别：后者测 HTTP/音频可取，本工具真的
把 TTS 播到扬声器，再从回环设备（VB-Cable / 立体声混音 / 音频线）录回来，
以第一个非静音样本作为“听到首音”。官方 2 秒口径要求的就是这个。

准备：
1. 安装 VB-CABLE 或启用“立体声混音”，把系统播放路由到它；
2. `python -m tools.measure_first_audio --list-devices` 找到回环输入设备；
3. 运行：
   python -m tools.measure_first_audio --suite data/eval/official_suite.json \
     --book 中文绘本01 --video-id vid_xxx --record <published.json> \
     --loopback-device "CABLE Output" --out data/reports/first_audio_cn01.json

注意：设备名/索引因机器而异；没有回环设备时工具会明确退出，不会用
HTTP 时间冒充“实际听到”。
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def list_devices() -> int:
    import sounddevice as sd
    print(sd.query_devices())
    return 0


def _pick_device(name: str, kind: str):
    import sounddevice as sd
    if name:
        try:
            return int(name)
        except ValueError:
            pass
        for i, d in enumerate(sd.query_devices()):
            if name.lower() in str(d.get("name", "")).lower():
                return i
        raise SystemExit(f"没有找到设备：{name}")
    # 默认设备；回环输入通常要显式指定，避免误录麦克风。
    return None


def _first_sound(samples: np.ndarray, sr: int, start_s: float,
                 threshold: float = 0.006) -> float | None:
    start = max(0, int(start_s * sr))
    chunk = np.abs(samples[start:]).reshape(-1)
    if chunk.size == 0:
        return None
    # 10 ms 窗 RMS，避免单样本噪声误判。
    win = max(1, int(sr * 0.01))
    n = chunk.size // win
    if n <= 0:
        return None
    rms = np.sqrt(np.mean(chunk[:n * win].reshape(n, win) ** 2, axis=1))
    idx = np.where(rms >= threshold)[0]
    if idx.size == 0:
        return None
    return start_s + float(idx[0] * win) / sr


def measure_one(client: httpx.Client, base: str, video_id: str,
                audio_path: Path, loopback: int, output: int,
                timeout_s: float = 12.0, pre_roll_s: float = 0.8,
                record_path: Path | None = None,
                frame_time_ms: int = 0) -> dict:
    import sounddevice as sd
    info = sf.info(str(audio_path))
    speech_end_s = float(info.duration)
    in_info = sd.query_devices(loopback, "input")
    sr = int(in_info.get("default_samplerate") or 48000)
    frames = int(sr * (speech_end_s + timeout_s + pre_roll_s + 1.0))
    rec = np.zeros(frames, dtype="float32")
    pos = 0

    def callback(indata, _frames, _time, status):
        nonlocal pos
        n = min(len(indata), frames - pos)
        if n > 0:
            rec[pos:pos + n] = indata[:n, 0]
            pos += n

    with sd.InputStream(device=loopback, channels=1, samplerate=sr,
                        dtype="float32", callback=callback):
        # 先录一段环境底噪，避免把立体声混音的直流/底噪当成首音（0 ms）。
        time.sleep(max(0.2, pre_roll_s))
        query_pos = pos
        with open(audio_path, "rb") as f:
            r = client.post(
                f"{base}/api/videos/{video_id}/interact",
                files={"audio": (audio_path.name, f, "audio/wav")},
                data={"frame_time_ms": str(max(0, int(frame_time_ms))),
                      "session_id": "loopback"})
        if r.status_code != 200:
            return {"ok": False, "http_status": r.status_code,
                    "failure_reason": f"http_{r.status_code}"}
        body = r.json()
        url = body.get("audio_url") or ""
        if not url:
            return {"ok": False, "failure_reason": "no_audio_url",
                    "http_status": 200}
        ar = client.get(base + url)
        if ar.status_code != 200:
            return {"ok": False, "failure_reason": "audio_fetch",
                    "http_status": ar.status_code}
        tmp = Path(ROOT / "data" / "reports" / "_loopback_tts.wav")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(ar.content)
        data, tsr = sf.read(str(tmp), dtype="float32", always_2d=False)
        tmp.unlink(missing_ok=True)
        # WDM-KS 的扬声器通常只接受 48 kHz；TTS 是 22050/24000 Hz，
        # 直接播会报 Invalid device，这里线性重采样到 48 kHz 再播。
        if output is not None and int(tsr) != 48000:
            n = max(1, int(len(data) * 48000 / int(tsr)))
            data = np.interp(np.linspace(0, len(data), n),
                             np.arange(len(data)), data).astype("float32")
            tsr = 48000
        sd.play(data, tsr, device=output, blocking=True)
        time.sleep(0.4)
    # 底噪：跳过录音最开始的 0.1s（设备启动瞬态），用 query 前的样本估计。
    quiet = rec[max(1, int(sr * 0.1)):max(2, query_pos)]
    if quiet.size:
        win = max(1, int(sr * 0.01))
        n = quiet.size // win
        rms = np.sqrt(np.mean(quiet[:n * win].reshape(n, win) ** 2, axis=1)) \
            if n > 0 else np.array([0.0])
        noise_rms = float(np.median(rms))
    else:
        noise_rms = 0.0
    threshold = min(0.05, max(0.01, noise_rms * 4.0))
    first = _first_sound(rec[:max(1, pos)], sr, query_pos / sr, threshold)
    # 录音从“query 结束”时刻开始，因此首音时间就是 query 结束→听到首音；
    # query WAV 本身不在回环里播放，不能再减去 speech_end_s。
    latency = None if first is None else first - query_pos / sr
    if record_path:
        record_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(record_path), rec[:max(1, pos)], sr)
    return {"ok": latency is not None,
            "latency_ms": None if latency is None
            else max(0, int(latency * 1000)),
            "speech_end_s": round(speech_end_s, 3),
            "pre_roll_s": round(pre_roll_s, 2),
            "noise_rms": round(noise_rms, 5),
            "threshold": round(threshold, 5),
            "query": body.get("query", ""),
            "answer": body.get("answer", ""),
            "answer_language": body.get("answer_language", ""),
            "server_timing": body.get("timing", {}),
            "http_status": 200,
            "failure_reason": "" if latency is not None else "no_sound"}


def _click_target(text: str) -> str:
    part = str(text or "").split("|")[0]
    return re.sub(r"^\s*点击\s*", "", part).strip()


def _simulate_click(client: httpx.Client, base: str, video_id: str,
                    index: dict, text: str) -> dict:
    """按官方脚本在问答后点击目标，更新会话记忆（不影响首音计时）。"""
    from backend.agents import video_targets
    target = _click_target(text)
    if not target or not index:
        return {"target": target, "ok": False, "reason": "no_index"}
    ent = video_targets.find_entity(index, target)
    box, time_ms = [], 0
    if ent:
        for v in ent.get("visible") or []:
            if len(v.get("bbox_xywh_norm") or []) >= 4:
                box = v["bbox_xywh_norm"]
                time_ms = int(v.get("start_ms") or 0) + 100
                break
    if not box:
        hit = video_targets.find_text(index, target)
        if hit:
            box = hit.get("bbox_xywh_norm") or []
            time_ms = int(hit.get("start_ms") or 0)
    if len(box) < 4:
        return {"target": target, "ok": False, "reason": "not_found"}
    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
    r = client.post(f"{base}/api/videos/{video_id}/touch",
                    data={"frame_time_ms": str(time_ms), "x": str(x),
                          "y": str(y), "session_id": "loopback",
                          "with_audio": "false"})
    body = r.json() if r.status_code == 200 else {}
    return {"target": target, "ok": bool(body.get("matched")),
            "name": body.get("name") or "", "time_ms": time_ms,
            "reason": ""}


def _selected_rows(suite: Path, book: str, limit: int) -> list[dict]:
    data = json.loads(suite.read_text(encoding="utf-8"))
    rows = [r for r in data.get("rows") or [] if not book
            or r.get("book") == book]
    rows.sort(key=lambda r: int(r.get("script_order") or 0))
    return rows[:limit] if limit else rows


def run(suite: Path, *, book: str, base: str, video_id: str,
        record: str, loopback: int, output: int, limit: int,
        out: Path, pre_roll: float = 0.8, record_dir: str = "") -> dict:
    rows = _selected_rows(suite, book, limit)
    results = []
    index = {}
    current_ms = 0
    if record:
        try:
            rec_data = json.loads(Path(record).read_text(encoding="utf-8"))
            index = json.loads(Path(rec_data["index_path"]).read_text(
                encoding="utf-8"))
        except Exception as exc:                     # noqa: BLE001
            print(f"[FirstAudio] 索引加载失败，点击跳过：{exc}")
    with httpx.Client(timeout=120.0) as client:
        try:
            client.post(f"{base}/api/warmup", timeout=90.0)
        except Exception as exc:                     # noqa: BLE001
            print(f"[FirstAudio] warmup 跳过：{exc}")
        for row in rows:
            audio = Path(str(row.get("audio_path") or ""))
            if not audio.is_file():
                results.append({"query_id": row.get("query_id"),
                                "ok": False, "failure_reason": "missing_audio"})
                continue
            rec = measure_one(client, base, video_id, audio, loopback, output,
                              pre_roll_s=pre_roll,
                              record_path=(Path(record_dir) / f"{row.get('query_id')}.wav"
                                           if record_dir else None),
                              frame_time_ms=current_ms)
            rec.update({"query_id": row.get("query_id"),
                        "script_text": row.get("script_text")})
            if row.get("task_type") == "locate" and index:
                from backend.agents import video_targets
                scene = video_targets.find_scene(
                    index, row.get("script_text") or "",
                    row.get("query_language") or "zh")
                if scene:
                    current_ms = int(scene.get("start_ms") or 0) + 100
            if row.get("click_text") and index:
                rec["click"] = _simulate_click(
                    client, base, video_id, index, row["click_text"])
                if rec["click"].get("ok"):
                    current_ms = rec["click"].get("time_ms") or current_ms
            results.append(rec)
    ok = [r for r in results if r.get("ok")]
    lat = sorted(int(r["latency_ms"]) for r in ok
                 if r.get("latency_ms") is not None)
    summary = {
        "book": book, "video_id": video_id, "total": len(results),
        "success": len(ok), "failed": len(results) - len(ok),
        "latency_ms_p50": lat[len(lat) // 2] if lat else None,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))]
        if lat else None,
        "within_2s": sum(1 for x in lat if x <= 2000),
        "audible_first_verified": True,
        "note": "回环录音首非静音样本；含 HTTP 处理与播放启动时间。",
    }
    report = {"suite": str(suite), "record": record,
              "summary": summary, "results": results}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--suite",
                    default=str(ROOT / "data" / "eval" / "official_suite.json"))
    ap.add_argument("--book", default="")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--video-id", required=False, default="")
    ap.add_argument("--record", default="")
    ap.add_argument("--loopback-device", default="")
    ap.add_argument("--output-device", default="")
    ap.add_argument("--dry-run", action="store_true",
                    help="没有回环设备时只生成计划/空报告，绝不伪造延迟")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--pre-roll", type=float, default=0.8,
                    help="query 前录底噪的秒数；用于自适应首音阈值")
    ap.add_argument("--record-dir", default="",
                    help="保存每条回环录音（诊断底噪/误判）")
    ap.add_argument("--out", default=str(ROOT / "data" / "reports"
                                          / "first_audio.json"))
    args = ap.parse_args(argv)
    if args.list_devices:
        return list_devices()
    suite = Path(args.suite)
    if not suite.is_file():
        ap.error(f"找不到评测清单 {suite}，请用 --suite 指定 JSON 文件")
    if args.dry_run:
        rows = _selected_rows(suite, args.book, args.limit)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        options = {
            "--suite": args.suite, "--book": args.book, "--video-id": args.video_id,
            "--record": args.record, "--base-url": args.base_url,
            "--loopback-device": args.loopback_device or "回环输入设备名",
            "--output-device": args.output_device, "--limit": args.limit,
            "--pre-roll": str(args.pre_roll), "--record-dir": args.record_dir,
            "--out": args.out,
        }
        # Use the local shell's quoting rules for paths and device names.
        command = ["python", "-m", "tools.measure_first_audio"]
        for option, value in options.items():
            if value:
                arg = str(value)
                quoted = ("'" + arg.replace("'", "''") + "'"
                          if sys.platform == "win32" else shlex.quote(arg))
                command.extend((option, quoted))
        report = {
            "suite": args.suite, "book": args.book,
            "video_id": args.video_id, "record": args.record,
            "summary": {
                "status": "blocked_no_loopback",
                "audible_first_verified": False,
                "total": len(rows), "success": 0, "failed": 0,
                "latency_ms_p50": None, "latency_ms_p95": None,
                "within_2s": 0,
                "note": ("本次只生成计划，未执行回环录音。"
                         "装好 VB-Cable/立体声混音后去掉 --dry-run 重跑。"),
            },
            "command": " ".join(command),
            "results": [],
        }
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        print(f"空报告：{out}\n准备命令：{report['command']}")
        return 2
    if not args.loopback_device:
        raise SystemExit("必须用 --loopback-device 指定回环输入；先 --list-devices 查看")
    loop = _pick_device(args.loopback_device, "input")
    out = _pick_device(args.output_device, "output")
    run(suite, book=args.book, base=args.base_url,
        video_id=args.video_id, record=args.record, loopback=loop,
        output=out, limit=args.limit, out=Path(args.out),
        pre_roll=args.pre_roll, record_dir=args.record_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
