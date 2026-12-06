"""Replay frozen DeepSeek point names through the local web pipeline without a cloud credential."""
import argparse
import asyncio
import base64
from collections import Counter
import ipaddress
import os
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

from benchmark_book_grounding import digest, normalize, read
from benchmark_points import save_report
from backend import explore_routes
from backend.agents import object_detail, point_vision
from backend.agents.native_cache import FrameVisionCache


def restrict_network(event, args):
    """Allow the separate local inference server, while disallowing external DNS and connections."""
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event == "socket.connect" and isinstance(args[1], tuple):
        host = args[1][0]
    else:
        return
    if host in (None, "", "localhost", b"localhost"):
        return
    try:
        local = ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise PermissionError("This replay permits loopback connections only")


def frozen_names(run):
    manifest = read(run / "freeze.json")
    source = read(run / "deepseek-one.json")
    frozen_hash = digest((run / "freeze.json").read_bytes())
    if not source["complete"] or source["freeze_sha256"] != frozen_hash:
        raise ValueError("Incomplete or mismatched cloud result")
    protocol = manifest if manifest.get("conditions") == ["auto"] else read(run / "single-protocol.json")
    prompt = point_vision.SINGLE_NAME_PROMPT
    if source["prompt"] != prompt or protocol["prompt"] != prompt:
        raise ValueError("Source and production point-name prompts differ")
    if "prompt_sha256" in protocol and protocol["prompt_sha256"] != digest(prompt.encode()):
        raise ValueError("Frozen prompt hash differs")
    selected = [r for r in source["rows"] if r["condition"] == "auto"]
    responses = {row["id"]: row for row in selected}
    if len(responses) != len(selected) or set(responses) != {p["id"] for p in manifest["points"]}:
        raise ValueError("Need one automatic-crop response per frozen point")
    return manifest, responses, frozen_hash


def verify_pixels(run, point):
    frame = run / point["frame"]
    if digest(frame.read_bytes()) != point["frame_sha256"]:
        raise ValueError(f"Changed source frame at {point['id']}")
    _, msg = point_vision._point_message(frame, point["x"], point["y"], point_vision.SINGLE_NAME_PROMPT)
    for kind, entry in (("scene", msg[1]), ("auto", msg[3])):
        payload = entry["image_url"]["url"].split(",", 1)[1]
        if not (digest(base64.b64decode(payload)) == point["input_sha256"][kind] == digest((run / point[kind]).read_bytes())):
            raise ValueError(f"Changed {kind} image at {point['id']}")
    return frame


async def measure(run, points, responses):
    frames, rows = {}, []
    real_name = point_vision.point_name
    for point in points:
        path = verify_pixels(run, point)
        response = responses[point["id"]]
        raw = response["part"]  # For single-name runs this preserves the provider's original label string.
        if not isinstance(raw, str) or len(raw.strip()) > 24 or normalize(raw) != response["label"]:
            raise ValueError(f"Invalid recorded point name at {point['id']}")
        called = False

        async def replay_name(image, x, y, *, provider="local"):
            nonlocal called
            if provider != "deepseek":
                return await real_name(image, x, y, provider=provider)
            if called or (Path(image), x, y) != (path, point["x"], point["y"]):
                raise ValueError("Unexpected call to the recorded provider")
            called = True
            return raw.strip()

        if path not in frames:
            frames[path] = FrameVisionCache()
        start = time.monotonic()
        with patch.object(point_vision, "point_name", replay_name):
            prediction = await object_detail.inspect_detail(str(path), point["x"], point["y"], direct=True,
                                                            native_cache=frames[path])
        elapsed = round(time.monotonic() - start, 3)
        allowed = {normalize(text) for text in point["accept"]}
        source_correct = normalize(raw) in allowed
        if source_correct != response["correct"]:
            raise ValueError("Recorded score does not match frozen labels")
        correct = prediction["status"] == "recognized" and normalize(prediction["label"]) in allowed
        changes = {(True, True): "retained", (True, False): "lost", (False, True): "gained", (False, False): "both_wrong"}
        rows.append({"id": point["id"], "scope": point.get("scope"), "source_condition": "auto",
                     "source_raw_label": raw, "source_label": response["label"], "source_correct": source_correct,
                     "source_result_model": response["returned_model"], "source_request_seconds": response["seconds"],
                     "point_name_replayed": called, "label": prediction["label"], "object": prediction["object"],
                     "status": prediction["status"], "method": prediction["method"], "correct": correct,
                     "paired_outcome": changes[source_correct, correct], "seconds": elapsed})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Defaults to web-deepseek-replay.json in the run folder")
    args = parser.parse_args()
    run = args.runs.resolve()
    out = args.output or run / "web-deepseek-replay.json"
    if out.exists():
        parser.error(f"Output already exists: {out}")
    sys.addaudithook(restrict_network)
    manifest, responses, frozen_hash = frozen_names(run)
    for name in point_vision._DEEPSEEK_KEYS:
        os.environ.pop(name, None)
    os.environ["POINTATLAS_VISION_PROVIDER"] = "deepseek"
    available = point_vision.point_name_available
    point_vision.ROOT = run / "replay-context-service"
    # A recorded response needs no network credential. Local availability checks and actual predictions run live.
    with patch.object(point_vision, "point_name_available", lambda provider="local": provider == "deepseek" or available(provider)):
        with point_vision.local_model():
            if not point_vision.available() or point_vision.point_name_provider() != "deepseek":
                raise RuntimeError("Local context model or recorded provider unavailable")
            rows = asyncio.run(measure(run, manifest["points"], responses))
    summary = {}
    for scope in ["all", *sorted({r["scope"] for r in rows if r["scope"]})]:
        group = [r for r in rows if scope == "all" or r["scope"] == scope]
        summary[scope] = {"points": len(group), "source_correct": sum(r["source_correct"] for r in group),
                          "web_correct": sum(r["correct"] for r in group),
                          "replayed_calls": sum(r["point_name_replayed"] for r in group),
                          "changes": dict(Counter(r["paired_outcome"] for r in group)),
                          "median_replay_seconds": round(statistics.median(r["seconds"] for r in group), 3)}
    modules = (object_detail, point_vision, explore_routes)
    report = {"model": "真实云结果回放（DeepSeek 自动裁图单名称 + 本机网页识别链）", "mode": "replay_cloud_point_name",
              "remote_requests_this_run": 0, "freeze_sha256": frozen_hash, "source_response_file": "deepseek-one.json",
              "source_response_sha256": digest((run / "deepseek-one.json").read_bytes()),
              "backend_sha256": {Path(m.__file__).name: digest(Path(m.__file__).read_bytes()) for m in modules},
              "replayed": "已保存云端单名称，以及该记录的可用性。逐点核对场景图、自动裁图及提示词。",
              "live": "实际网页点选入口、原生视觉、同图缓存、按需本机推理、显示名称和所属对象处理。",
              "timing": "seconds 只计本机回放路径。source_request_seconds 为原云端实验请求时间。",
              "rows": rows, "summary": summary, "complete": True}
    save_report(out, report)
    print(summary)


if __name__ == "__main__":
    main()
