"""Measure recognition at annotated clicks; uses the same upload normalization as the web."""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
import csv
import hashlib
import inspect
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time
from urllib.request import urlopen

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().with_name("benchmark_data")


def records(name):
    with (DATA / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def get_image(source, cache, fetch):
    name = source["image"]
    path = (cache if source["url"] else DATA) / name
    if not path.exists() and fetch and source["url"]:
        cache.mkdir(parents=True, exist_ok=True)
        with urlopen(source["url"], timeout=60) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != source["sha256"]:
            raise ValueError(f"Unexpected downloaded image: {name}")
        path.write_bytes(content)
    if not path.exists():
        raise FileNotFoundError(f"{path} missing. Pass --fetch to download the pinned sample.")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError(f"Image changed: {path}")
    return content


@contextmanager
def count_model_requests():
    """Count actual local vision HTTP round trips, including retries and scene requests."""
    calls = []
    original = httpx.AsyncClient.send

    async def measured(client, request, *args, **kwargs):
        if request.url.path != "/v1/chat/completions":
            return await original(client, request, *args, **kwargs)
        start = time.perf_counter()
        try:
            return await original(client, request, *args, **kwargs)
        finally:
            calls.append(time.perf_counter() - start)

    httpx.AsyncClient.send = measured
    try:
        yield calls
    finally:
        httpx.AsyncClient.send = original


def grade(point, detail):
    recognized = detail["status"] == "recognized"
    if point["kind"] == "blank":
        return "false_hit" if recognized else "correct_blank"
    if not recognized:
        return "miss"
    return "correct" if detail["label"] in point["accept"].split("|") else "wrong"


def owner_grade(point, result):
    # A self-contained label can identify a whole object (e.g. 奶瓶) even with
    # no extra owner. A conflicting explicit owner is always counted as wrong.
    expected = point["owner_accept"].split("|")
    if result["status"] != "recognized":
        return "unknown"
    owner, label = result.get("object", ""), result.get("label", "")
    if owner in expected:
        return "correct"
    if owner not in ("", "物体", "物品", "动物", "哺乳动物", "宠物", "主体"):
        return "wrong"
    return "correct" if any(label.startswith(term) for term in expected) else "unknown"


def summarize(rows):
    counts = Counter(row["verdict"] for row in rows)
    positive = len(rows) - counts["correct_blank"] - counts["false_hit"]
    recognized = counts["correct"] + counts["wrong"] + counts["false_hit"]
    timings = sorted(row["seconds"] for row in rows)
    result = {
        "points": len(rows), "images": len(set(row["image"] for row in rows)), "verdicts": counts,
        "target_accuracy": counts["correct"] / positive if positive else None,
        "recognized_precision": counts["correct"] / recognized if recognized else None,
        "elapsed_sum_s": round(sum(timings), 3), "median_s": statistics.median(timings),
        "p95_s": timings[math.ceil(.95 * len(timings)) - 1], "vision_calls": sum(row["vision_calls"] for row in rows),
    }
    if "owner_verdict" in rows[0]:
        result["owner_verdicts"] = Counter(r["owner_verdict"] for r in rows)
        result["label_and_owner_correct"] = sum(r["verdict"] == r["owner_verdict"] == "correct" for r in rows)
    return result


def save_report(path, report):
    pending = path.with_suffix(path.suffix + ".partial")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)


def run_signature(backend_root, model_dir):
    code = {}
    for name in ("object_detail.py", "point_vision.py", "native_cache.py", "macos_vision.m"):
        path = backend_root / "backend" / "agents" / name
        if path.exists():
            code[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    weights = {}
    for path in sorted(model_dir.glob("*.gguf")):
        stat = path.stat()
        weights[path.name] = {"path": str(path.resolve()), "bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return {"code_sha256": code, "model_dir": str(model_dir.resolve()), "weights": weights}


async def measure(args, points, sources, inspector, prepare, frame_cache, calls, signature):
    rows = []
    report = {"backend_root": str(args.backend_root), "split": args.split,
              "annotation_sha256": hashlib.sha256(args.annotations.read_bytes()).hexdigest(),
              **signature, "rows": rows, "complete": False}
    for image in dict.fromkeys(point["image"] for point in points):
        image_bytes = get_image(sources[image], args.cache, args.fetch)
        frame = prepare(image_bytes)
        options = {"direct": True}
        if frame_cache:
            options["native_cache"] = frame_cache()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frame.jpg"
            path.write_bytes(frame.data)
            for point in (p for p in points if p["image"] == image):
                before = len(calls)
                started = time.perf_counter()
                result = await inspector(str(path), float(point["x"]), float(point["y"]), **options)
                elapsed = time.perf_counter() - started
                row = {**point, "status": result["status"], "label": result.get("label", ""),
                       "owner": result.get("object", ""), "method": result.get("method", ""),
                       "verdict": grade(point, result), "seconds": round(elapsed, 3),
                       "vision_calls": len(calls) - before, "vision_seconds": round(sum(calls[before:]), 3)}
                if point.get("owner_accept"):
                    row["owner_verdict"] = owner_grade(point, result)
                rows.append(row)
                print(f"{image} {point['target']} -> {row['label'] or '∅'} [{row['verdict']}] "
                      f"{elapsed:.2f}s {row['vision_calls']} calls", flush=True)
                save_report(args.output, report)
    report.update(complete=True, summary=summarize(rows))
    save_report(args.output, report)
    print(json.dumps(report["summary"], ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["dev", "holdout", "everyday", "picturebook", "owner", "owner_known",
                                             "illustration_extra"],
                        required=True)
    parser.add_argument("--image", help="Run just one image from the selected split.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=ROOT / "data/cache/benchmark-points")
    parser.add_argument("--backend-root", type=Path, default=ROOT)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned sample images.")
    args = parser.parse_args()
    args.backend_root = args.backend_root.resolve()
    sys.path.insert(0, str(args.backend_root))
    from backend.explore_routes import prepare_frame
    from backend.agents import object_detail, point_vision

    args.output.parent.mkdir(parents=True, exist_ok=True)
    prefix = "" if args.split in {"dev", "holdout"} else args.split + "_"
    args.annotations = DATA / (prefix + "points.csv")
    points = [p for p in records(args.annotations.name) if p["split"] == args.split
              and (not args.image or p["image"] == args.image)]
    if not points:
        parser.error("No points selected.")
    source_list = "everyday_sources.csv" if args.split == "owner_known" else prefix + "sources.csv"
    sources = {r["image"]: r for r in records(source_list)}
    if args.model_dir:
        point_vision.MODEL_DIR = args.model_dir.resolve()
    frame_cache = None
    if "native_cache" in inspect.signature(object_detail.inspect_detail).parameters:
        from backend.agents.native_cache import FrameVisionCache
        frame_cache = FrameVisionCache
    with point_vision.local_model(), count_model_requests() as calls:
        if not point_vision.available():
            raise RuntimeError("The local visual model is unavailable; refusing to compare a degraded run.")
        signature = run_signature(args.backend_root, point_vision.MODEL_DIR)
        asyncio.run(measure(args, points, sources, object_detail.inspect_detail, prepare_frame,
                            frame_cache, calls, signature))


if __name__ == "__main__":
    main()
