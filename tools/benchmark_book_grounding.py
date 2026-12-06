"""Paired picture-book test of the production point crop and an annotated target box."""
import argparse
import asyncio
import base64
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import unicodedata

import httpx
from PIL import Image, ImageDraw

from benchmark_points import save_report

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.agents import point_vision as vision
from backend.explore_routes import prepare_frame

DATA = ROOT / "tools/benchmark_data/book_grounding"
CACHE = ROOT / "data/cache/book-grounding"
DEFAULT_RUN = ROOT / "data/reports/book-grounding-2026-11-22"
PROMPT = vision.PROMPT + ' 输出 JSON，格式如 {"object":"","part":""}。'
SINGLE_PROMPT = (
    '孩子点了第二张绿色准星正中央，问“我指的这个叫什么？”给他一个简短、常用、能在图中指出的中文名称。'
    '如果点的是一个物品或生物本身，直接说它的名字。如果点的是明显独立、可以单独指出的部位或配件，'
    '就说部位或配件的名字。不要用表面、中心、身体这类笼统的位置词代替具体名字。'
    '确实看不清就填空字符串。只输出 JSON，格式如 {"label":""}。'
)
SINGLE_SCHEMA = {"type":"object", "properties":{"label":{"type":"string"}},
                 "required":["label"], "additionalProperties":False}
SINGLE_PROMPT_SHA256 = "bcc20822cc5bfdfab229fe424af430b0f195f12bc942064c0370b6a01c6668ab"
INDEPENDENT_PROTOCOL = "independent-single-auto-v1"
GENERIC = {"", "中心", "中间", "中部", "中央", "顶部", "底部", "表面", "边缘", "整体", "全部", "局部"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).strip("。.,，:：;；“”\"")


def crop_box(image, point):
    """Fit only the annotated rectangle (plus 5% context per side) without stretching."""
    w, h = image.size
    left, top, right, bottom = point["box"]
    px = (right - left) * .05
    py = (bottom - top) * .05
    rect = (max(0, math.floor((left - px) * w)), max(0, math.floor((top - py) * h)),
            min(w, math.ceil((right + px) * w)), min(h, math.ceil((bottom + py) * h)))
    source = image.crop(rect)
    scale = min(448 / source.width, 448 / source.height)
    width, height = max(1, round(scale * source.width)), max(1, round(scale * source.height))
    source = source.resize((width, height), Image.Resampling.LANCZOS)
    view = Image.new("RGB", (448, 448), (128, 128, 128))
    xoff, yoff = (448 - width) // 2, (448 - height) // 2
    view.paste(source, (xoff, yoff))
    x = xoff + (round(point["x"] * (w - 1)) - rect[0]) * (width - 1) / max(rect[2] - rect[0] - 1, 1)
    y = yoff + (round(point["y"] * (h - 1)) - rect[1]) * (height - 1) / max(rect[3] - rect[1] - 1, 1)
    draw = ImageDraw.Draw(view)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        draw.line((x + 11*dx, y + 11*dy, x + 23*dx, y + 23*dy), fill="#00ff81", width=2)
    return view


def freeze(run, dataset=DATA, cache=CACHE, *, independent=False):
    if (run / "freeze.json").exists():
        raise ValueError("An input freeze already exists in this directory")
    if independent and digest(SINGLE_PROMPT.encode()) != SINGLE_PROMPT_SHA256:
        raise ValueError("The independent prompt differs from the prior frozen single-name protocol")
    (run / "inputs").mkdir(parents=True, exist_ok=True)
    manifest = {"frozen_utc": datetime.now(timezone.utc).isoformat(), "box_format": "normalized_xyxy",
                "prompt": PROMPT, "generic_parts": sorted(GENERIC), "annotation_sha256": {},
                "books": [], "points": []}
    if independent:
        manifest.update(protocol=INDEPENDENT_PROTOCOL, prompt=SINGLE_PROMPT,
                        prompt_sha256=SINGLE_PROMPT_SHA256, conditions=["auto"])
    seen, images = set(), {}
    for group in ("a", "b"):
        source = dataset / (group + ".json")
        manifest["annotation_sha256"][source.name] = digest(source.read_bytes())
        annotations = read(source)
        manifest["books"].extend(annotations["books"])
        for p in annotations["points"]:
            i, name = p["id"], p["image"]
            if i in seen or not i.isalnum() or Path(name).name != name:
                raise ValueError(f"Invalid identifier or filename at {i}")
            seen.add(i)
            l, t, r, b = p["box"]
            if not (0 <= l <= p["x"] <= r <= 1 and 0 <= t <= p["y"] <= b <= 1 and l < r and t < b):
                raise ValueError(f"Click outside box at {i}")
            if not p["accept"] or not all(isinstance(s, str) and s.strip() for s in p["accept"]):
                raise ValueError(f"Empty accepted vocabulary at {i}")
            if name not in images:
                original = (cache / name).read_bytes()
                frame = prepare_frame(original)
                frame_file = run / "inputs" / (i + "-frame.jpg")
                frame_file.write_bytes(frame.data)
                images[name] = (frame_file, digest(original))
            frame_file, original_sha = images[name]
            scene, auto = vision._views(frame_file, p["x"], p["y"])
            with Image.open(frame_file) as im:
                manual = crop_box(im.convert("RGB"), p)
            row = {**p, "accept": list(dict.fromkeys([p["target"], *p["accept"]])),
                   "source_sha256": original_sha, "frame": frame_file.relative_to(run).as_posix(),
                   "frame_sha256": digest(frame_file.read_bytes()), "input_sha256": {}}
            for key, picture in (("scene", scene), ("auto", auto), ("manual", manual)):
                path = run / "inputs" / f"{i}-{key}.jpg"
                picture.save(path, "JPEG", quality=92)
                row[key] = path.relative_to(run).as_posix()
                row["input_sha256"][key] = digest(path.read_bytes())
            manifest["points"].append(row)
    if len(images) < 12 or len(seen) < 24 or len({p["book"] for p in manifest["points"]}) < 4:
        raise ValueError("Expected at least four books, twelve unique images and twenty-four paired clicks")
    save_report(run / "freeze.json", manifest)
    print(f"Frozen {len(seen)} clicks on {len(images)} images; SHA256 {digest((run/'freeze.json').read_bytes())}")


def image_part(run, point, key):
    content = (run / point[key]).read_bytes()
    if digest(content) != point["input_sha256"][key]:
        raise ValueError(f"Changed pixels in {point['id']} {key}")
    url = "data:image/jpeg;base64," + base64.b64encode(content).decode("ascii")
    return {"type": "image_url", "image_url": {"url": url}}


async def measure_web(run, manifest, *, output_name="web4b.json", model="4B 网页识别链"):
    from backend.agents.native_cache import FrameVisionCache
    from backend.agents.object_detail import inspect_detail
    report = {"model":model, "freeze_sha256":digest((run / "freeze.json").read_bytes()),
              "rows":[], "complete":False}
    frames = {}
    for point in manifest["points"]:
        path = run / point["frame"]
        if digest(path.read_bytes()) != point["frame_sha256"]:
            raise ValueError("Normalized frame has changed")
        if path not in frames:
            frames[path] = FrameVisionCache()
        start = time.monotonic()
        pred = await inspect_detail(str(path), point["x"], point["y"], direct=True, native_cache=frames[path])
        names = {normalize(s) for s in point["accept"]}
        report["rows"].append({"id":point["id"], "label":pred["label"], "object":pred["object"],
                               "status":pred["status"], "method":pred["method"],
                               "correct":pred["status"] == "recognized" and normalize(pred["label"]) in names,
                               "seconds":round(time.monotonic() - start, 3)})
        save_report(run / output_name, report)
    report["complete"] = True
    save_report(run / output_name, report)


def prediction(client, url, model, run, point, condition, remote, prompt, single):
    content = [{"type":"text","text":"第一张是场景参考。"}, image_part(run, point, "scene"),
               {"type":"text","text":"第二张是用户所指位置的放大图。"}, image_part(run, point, condition),
               {"type":"text","text":prompt}]
    payload = {"model":model, "messages":[{"role":"user", "content":content}],
               "temperature":0, "max_tokens":128, "response_format":{"type":"json_object"}}
    if remote:
        payload["thinking"] = {"type":"disabled"}
    else:
        schema = SINGLE_SCHEMA if single else vision._SCHEMA
        payload["response_format"] = {"type":"json_schema","json_schema":{"name":"point","schema":schema}}
    for attempt in range(3):
        try:
            response = client.post(url, json=payload)
            if response.status_code >= 400:
                try:
                    error_code = str(response.json().get("error", {}).get("code", ""))[:55]
                except ValueError:
                    error_code = ""
                if response.status_code not in (408,429,500,502,503,504):
                    raise RuntimeError(f"Vision API HTTP {response.status_code} ({error_code})")
                raise httpx.RequestError(f"Transient HTTP {response.status_code}")
            body = response.json()
            choice = body["choices"][0]
            result = json.loads(choice["message"]["content"])
            fields = ("label",) if single else ("part","object")
            if not all(isinstance(result.get(k),str) for k in fields):
                raise ValueError("Invalid structured prediction")
            return result, body.get("model", model), body.get("usage", {}), attempt + 1
        except (ValueError, KeyError, IndexError, httpx.RequestError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def evaluate(run, engine, model_dir):
    freeze_file = run / "freeze.json"
    manifest = read(freeze_file)
    remote = engine.startswith("deepseek")
    single = engine.endswith("-one")
    independent = manifest.get("protocol") == INDEPENDENT_PROTOCOL
    if independent:
        if engine not in ("4b-one", "deepseek-one"):
            raise ValueError("This freeze compares the two single-name providers on automatic crops")
        if (manifest.get("prompt") != SINGLE_PROMPT or manifest.get("prompt_sha256") != SINGLE_PROMPT_SHA256
                or manifest.get("conditions") != ["auto"]):
            raise ValueError("Independent protocol does not match the frozen prompt and conditions")
    elif engine != "4b":
        prior = read(run / "4b.json")
        if not prior["complete"] or not any(not r["correct"] and r["condition"] == "manual" for r in prior["rows"]):
            raise ValueError("Comparison requires completed 4B run with errors on annotated crops")
    model = "deepseek-flash" if remote else ("Qwen3-VL-4B-Instruct-Q4_K_M" if engine.startswith("4b") else model_dir.name)
    out = run / (engine + ".json")
    freeze_hash = digest(freeze_file.read_bytes())
    report = read(out) if out.exists() else {"model":model, "freeze_sha256":freeze_hash, "complete":False, "rows":[]}
    prompt = read(run / "single-protocol.json")["prompt"] if single and not independent else manifest["prompt"]
    if report.get("prompt", prompt) != prompt:
        raise ValueError("Cannot resume with a changed prompt")
    report["prompt"] = prompt
    if report["freeze_sha256"] != freeze_hash or report["model"] != model:
        raise ValueError("Existing output belongs to another freeze/model")
    expected = {(p["id"], condition) for p in manifest["points"]
                for condition in (("auto",) if independent else ("auto", "manual"))}
    done = {(r["id"],r["condition"]) for r in report["rows"]}
    if len(done) != len(report["rows"]) or not done <= expected or (report["complete"] and done != expected):
        raise ValueError("Existing output contains missing, duplicate, or out-of-scope records")
    if report["complete"]:
        return
    if remote:
        token = (os.environ.get("POINTATLAS_DEEPSEEK_API_KEY", "").strip()
                 or os.environ.get("DEEPSEEK_API_KEY", "").strip() or getpass.getpass("DeepSeek API key (hidden): "))
        if not token.strip():
            raise ValueError("No API credential")
        service = nullcontext()
    else:
        vision.ROOT = run / "local-service"
        if model_dir:
            vision.MODEL_DIR = model_dir.resolve()
        if engine.startswith("4b") and vision.MODEL_DIR.name != "qwen3-vl-4b":
            raise ValueError("Production 4B weights required for baseline")
        service = vision.local_model()
    with service:
        if not remote and not vision.available():
            raise RuntimeError("Local visual model unavailable")
        url = "https://api.deepseek.com/chat/completions" if remote else vision._url + "/v1/chat/completions"
        headers = {"Authorization":"Bearer " + token.strip()} if remote else vision._headers()
        with httpx.Client(timeout=80., trust_env=False, headers=headers, follow_redirects=False) as client:
            for index, p in enumerate(manifest["points"]):
                order = ("auto","manual") if index % 2 == 0 else ("manual","auto")
                if independent:
                    order = ("auto",)
                for condition in order:
                    if (p["id"],condition) in done:
                        continue
                    started = time.monotonic()
                    raw, returned, usage, attempts = prediction(client, url, model if remote else "local",
                        run, p, condition, remote, prompt, single)
                    seconds = round(time.monotonic() - started, 3)
                    part = normalize(raw["label"] if single else raw["part"])
                    owner = "" if single else normalize(raw["object"])
                    label = owner if not single and part in manifest["generic_parts"] else part
                    names = {normalize(s) for s in p["accept"]}
                    row = {"id":p["id"], "condition":condition, "part":raw.get("part",raw.get("label")), "object":raw.get("object",""),
                           "label":label, "correct":label in names, "anywhere_correct":part in names or owner in names,
                           "seconds":seconds, "returned_model":returned, "attempts":attempts, "usage":usage}
                    report["rows"].append(row)
                    save_report(out, report)
                    print(f"{engine} {p['id']} {condition}: {label!r} ({seconds}s)", flush=True)
    if {(r["id"],r["condition"]) for r in report["rows"]} != expected or len(report["rows"]) != len(expected):
        raise ValueError("Incomplete or duplicated output")
    report["complete"] = True
    save_report(out, report)
    print(dict(Counter(r["condition"] for r in report["rows"] if r["correct"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze","freeze-single","4b","deepseek","larger","web4b","web-deepseek","single-protocol","4b-one","deepseek-one"))
    parser.add_argument("--runs", type=Path)
    parser.add_argument("--dataset", type=Path, help="Directory containing the two annotation files a.json and b.json")
    parser.add_argument("--cache", type=Path, help="Directory containing original images to freeze")
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    independent = args.action == "freeze-single"
    if args.runs is None:
        args.runs = DEFAULT_RUN.with_name("book-grounding-v2-2026-11-22") if independent else DEFAULT_RUN
    if args.action in ("freeze", "freeze-single"):
        dataset = args.dataset or (DATA.with_name("book_grounding_v2") if independent else DATA)
        cache = args.cache or (CACHE.with_name("book-grounding-v2") if independent else CACHE)
        freeze(args.runs, dataset, cache, independent=independent)
    elif args.action == "single-protocol":
        out = args.runs / "single-protocol.json"
        if out.exists() or any(args.runs.glob("*-one.json")):
            raise ValueError("Supplementary protocol already exists")
        save_report(out, {"time_utc":datetime.now(timezone.utc).isoformat(), "prompt":SINGLE_PROMPT,
                          "freeze_sha256":digest((args.runs/"freeze.json").read_bytes()),
                          "scope":"Exploratory rerun on the same pixels after observing a gap between the primary label and both fields."})
    elif args.action == "web4b":
        vision.ROOT = args.runs / "web-local-service"
        os.environ["POINTATLAS_VISION_PROVIDER"] = "local"
        with vision.local_model():
            if not vision.available() or vision.MODEL_DIR.name != "qwen3-vl-4b":
                raise RuntimeError("Production 4B required")
            asyncio.run(measure_web(args.runs, read(args.runs / "freeze.json")))
    elif args.action == "web-deepseek":
        from unittest.mock import patch
        from backend.agents import object_detail
        counts = Counter()
        point_name = vision.point_name

        async def counted(*args, provider="local"):
            try:
                label = await point_name(*args, provider=provider)
            except vision.PointNameUnavailable:
                counts[provider + "_unavailable"] += 1
                raise
            counts[provider + "_responses"] += 1
            return label

        if not vision.point_name_available("deepseek"):
            os.environ["POINTATLAS_DEEPSEEK_API_KEY"] = getpass.getpass("DeepSeek API key (hidden): ")
        os.environ["POINTATLAS_VISION_PROVIDER"] = "deepseek"
        if vision.point_name_provider() != "deepseek":
            raise ValueError("Missing cloud key")
        vision.ROOT = args.runs / "web-deepseek-engine"
        with vision.local_model(), patch.object(vision, "point_name", counted):
            asyncio.run(measure_web(args.runs, read(args.runs/"freeze.json"),
                                    output_name="web-deepseek.json", model="DeepSeek 网页识别链"))
        path = args.runs / "web-deepseek.json"
        report = read(path)
        report["provider_calls"] = dict(counts)
        report["backend_sha256"] = {Path(m.__file__).name: digest(Path(m.__file__).read_bytes())
                                    for m in (vision, object_detail)}
        save_report(path, report)
        print(sum(row["correct"] for row in report["rows"]), "/", len(report["rows"]), dict(counts))
    elif args.action == "larger" and args.model_dir is None:
        parser.error("--model-dir required for additional local model")
    else:
        evaluate(args.runs, args.action, args.model_dir)


if __name__ == "__main__":
    main()
