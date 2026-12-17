"""Evaluate annotated clicks through direct recognition, Zhihu search and narration."""
import argparse
import asyncio
import base64
from collections import Counter
from contextlib import contextmanager
from html import escape
from io import BytesIO
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.agents import explanation, object_detail, point_vision, source_match
from backend.agents.zhida_narrator import MODEL, narration_provider, _qwen_followup_endpoint
from backend.explore_routes import prepare_frame
from tools import benchmark_points as benchmark


SPLITS = ("dev", "holdout", "everyday", "owner", "real_blind", "real_dev", "real_holdout")
PHOTO_SUBSETS = {
    "real_dev": ("dev", {"field-notes.png"}),
    "real_holdout": ("holdout", {"city-map.png", "horse.png"}),
}


def select_points(splits, image, limit):
    """Union the requested manifests in order, counting an aliased CSV row once."""
    selected = {}
    sources = {}
    for split in splits:
        base, excluded = PHOTO_SUBSETS.get(split, (split, ()))
        prefix = "" if base in ("dev", "holdout") else base + "_"
        points = benchmark.records(prefix + "points.csv")
        manifest = {s["image"]: s for s in benchmark.records(prefix + "sources.csv")}
        for index, point in enumerate(points):
            name = point["image"]
            if point["split"] != base or name in excluded or (image and image != name):
                continue
            if name not in manifest:
                raise ValueError(f"{prefix}sources.csv has no entry for {name}")
            if name in sources and sources[name]["sha256"] != manifest[name]["sha256"]:
                raise ValueError(f"Conflicting SHA-256 for {name}")
            sources[name] = manifest[name]
            selected.setdefault((prefix, index), {**point, "split": split})
    points = list(selected.values())[:limit]
    if not points:
        raise ValueError("No points selected. Check --image and --split.")
    return points, sources


class SearchMeter:
    """Keep the throttle across points and the diagnostics local to each point."""

    def __init__(self, throttle_s):
        self.throttle_s = throttle_s
        self.last_finished = None

    @contextmanager
    def point(self):
        stats = {"search_queries": [], "search_calls": 0, "raw_hit_count": 0, "raw_hit_titles": []}
        search = explanation.search_posts

        async def measured(query):
            if self.last_finished is not None:
                delay = self.last_finished + self.throttle_s - time.perf_counter()
                if delay > 0:
                    await asyncio.sleep(delay)
            stats["search_queries"].append(query)
            stats["search_calls"] += 1
            try:
                hits = await search(query)
            finally:
                self.last_finished = time.perf_counter()
            stats["raw_hit_count"] += len(hits)
            remaining = 3 - len(stats["raw_hit_titles"])
            stats["raw_hit_titles"].extend(item.get("Title", "") for item in hits[:remaining])
            return hits

        with patch.object(explanation, "search_posts", measured):
            yield stats


def failure_bucket(verdict, detail, answer, searches):
    if verdict == "correct_blank":
        return "correct_blank"
    if verdict == "false_hit":
        return "false_hit_blank"
    if verdict == "miss":
        return "ocr_shortcircuit" if detail.get("method") == "ocr" else "vision_miss"
    if verdict == "wrong":
        return "vision_wrong"
    if answer["status"] == "matched":
        return {"qwen": "success_qwen", "zhida": "success_zhida", "excerpt": "success_excerpt"}[answer["narration"]]
    if answer["status"] == "unavailable":
        return "zhihu_unavailable"
    if searches["search_calls"] and not searches["raw_hit_count"]:
        return "zhihu_zero_hits"
    return "source_match_rejected"


def summarize(rows):
    positives = [row for row in rows if row["kind"] != "blank"]
    matched = [row for row in positives if (row["explanation"] or {}).get("status") == "matched"]
    strict = [row for row in matched if row["verdict"] == "correct"]
    total = sorted(row["total_s"] for row in rows)

    def rate(count):
        return count / len(positives) if positives else None

    def median(key):
        times = [row[key] for row in rows if row[key] is not None]
        return statistics.median(times) if times else None

    return {
        "points": len(rows), "images": len({row["image"] for row in rows}),
        "positive_points": len(positives),
        "vision_accuracy": rate(sum(row["verdict"] == "correct" for row in positives)),
        "e2e_matched_rate": rate(len(strict)),
        "e2e_qwen_rate": rate(sum(row["explanation"]["narration"] == "qwen" for row in strict)),
        "e2e_zhida_rate": rate(sum(row["explanation"]["narration"] == "zhida" for row in strict)),
        "overall_matched_rate": rate(len(matched)),
        "failure_buckets": dict(Counter(row["failure_bucket"] for row in rows)),
        "vision_median_s": median("vision_s"), "explain_median_s": median("explain_s"),
        "total_median_s": median("total_s"),
        "total_p95_s": total[math.ceil(.95 * len(total)) - 1] if total else None,
        "vision_calls": sum(row["vision_calls"] for row in rows),
        "search_calls": sum(row["search_calls"] for row in rows),
    }


async def evaluate_point(point, path, frame, calls, meter, skip_zhida):
    started = time.perf_counter()
    before = len(calls)
    detail = await object_detail.inspect_detail(str(path), float(point["x"]), float(point["y"]),
                                                direct=True, native_cache=frame.native_cache)
    inspected = time.perf_counter()
    vision_calls = len(calls) - before
    answer = None
    attempted_source = None
    narrate = explanation.narrate

    async def measured_narration(**kwargs):
        nonlocal attempted_source
        attempted_source = kwargs["source"]
        if skip_zhida:
            # Use the production attribution, safety check and excerpt formatter.
            raise explanation.ZhidaUnavailable("skipped_by_evaluator")
        return await narrate(**kwargs)

    with meter.point() as searches, patch.object(explanation, "narrate", measured_narration):
        if detail["status"] == "recognized":
            answer = await explanation.explain_detail(detail)
    finished = time.perf_counter()
    verdict = benchmark.grade(point, detail)
    row = {
        **point, "detail": detail, "verdict": verdict, "explanation": answer, **searches,
        "failure_bucket": failure_bucket(verdict, detail, answer, searches),
        "vision_calls": vision_calls, "vision_s": round(inspected - started, 4),
        "explain_s": round(finished - inspected, 4) if answer is not None else None,
        "total_s": round(finished - started, 4),
    }
    if point.get("owner_accept"):
        row["owner_verdict"] = benchmark.owner_grade(point, detail)
    if attempted_source and answer["status"] != "matched":
        # The narrator can decline evidence which passed match_source.
        row["source_before_narration"] = attempted_source
    return row


def thumbnail(path, point):
    # Use the model's exact crop and crosshair, including at image boundaries.
    _, region = point_vision._views(path, float(point["x"]), float(point["y"]))
    region.thumbnail((256, 256))
    buffer = BytesIO()
    region.save(buffer, "JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def point_html(row, jpeg):
    detail = row["detail"]
    answer = row["explanation"] or {}
    source = answer.get("source") or row.get("source_before_narration") or {}
    title = escape(source.get("title", ""))
    url = source.get("url", "")
    if source_match._post_url(url):
        title = f'<a href="{escape(url)}">{title}</a>'
    source_label = "讲述采用的出处" if answer.get("source") else "讲述前的候选出处"
    fields = [
        ("标注可接受名称", row["accept"]),
        ("识图", " · ".join(filter(None, (detail.get("label"), detail.get("object"),
                                         detail["status"], detail.get("method"), row["verdict"])))),
        ("检索词", " → ".join(row["search_queries"])),
        ("检索结果", f'{row["search_calls"]} 次检索，返回 {row["raw_hit_count"]} 条'),
        ("前三条标题", " / ".join(str(t) for t in row["raw_hit_titles"])),
        ("解释状态", " · ".join(filter(None, (answer.get("status"), answer.get("narration"))))),
        ("原文证据", source.get("evidence")),
        ("刘看山讲稿" if answer.get("status") == "matched" else "系统反馈",
         answer.get("text") or detail.get("prompt")),
    ]
    if row.get("owner_verdict"):
        fields.insert(2, ("所属物评分", f'{row["owner_verdict"]}（标注：{row["owner_accept"]}）'))
    items = "".join(f"<dt>{label}</dt><dd>{escape(value or '—')}</dd>" for label, value in fields)
    if source:
        items += f'<dt>{source_label}</dt><dd>{escape(source["author"])} · {title}</dd>'
    explain = "跳过" if row["explain_s"] is None else f'{row["explain_s"]:.3f} s'
    return f"""
<article><figure><img loading="lazy" width="256" height="256" alt="标有绿色准星的点选局部"
 src="data:image/jpeg;base64,{jpeg}"><figcaption>{escape(row["image"])}<br>
 ({escape(row["x"])}, {escape(row["y"])})</figcaption></figure>
<div><h3>{escape(row["target"])} <small>{escape(row["split"])}</small></h3>
<p><code>{escape(row["failure_bucket"])}</code></p><dl>{items}
<dt>耗时</dt><dd>识图 {row["vision_s"]:.3f} s · 检索与讲述 {explain} · 全程 {row["total_s"]:.3f} s</dd>
</dl></div></article>"""


def write_html(path, report, articles):
    summary = report["summary"]
    metrics = [
        ("落点", "points"), ("图片", "images"), ("正样本", "positive_points"),
        ("严格识图命中率", "vision_accuracy"), ("严格出处命中率", "e2e_matched_rate"),
        ("严格千问成功率", "e2e_qwen_rate"), ("严格直答成功率", "e2e_zhida_rate"), ("全部正样本出处命中率", "overall_matched_rate"),
        ("识图中位耗时", "vision_median_s"), ("检索与讲述中位耗时", "explain_median_s"),
        ("全程中位耗时", "total_median_s"), ("全程 P95", "total_p95_s"),
        ("视觉模型调用", "vision_calls"), ("知乎检索调用", "search_calls"),
    ]
    cards = []
    for label, key in metrics:
        value = summary[key]
        if value is None:
            value = "—"
        elif key.endswith(("_rate", "_accuracy")):
            value = f"{value:.1%}"
        elif key.endswith("_s"):
            value = f"{value:.3f} s"
        cards.append(f"<div>{label}<strong>{value}</strong></div>")
    buckets = "".join(f'<li><code>{escape(bucket)}</code> '
                      f'<meter min="0" max="{summary["points"]}" value="{count}"></meter> {count}</li>'
                      for bucket, count in sorted(summary["failure_buckets"].items()))
    mode = "仅摘述原文" if report["skip_zhida"] else report["narrator_model"]
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>真实照片全链路评测</title>
<style>
*{{box-sizing:border-box}}body{{font:16px/1.6 system-ui,sans-serif;color:#19322d;background:#f4f7f5;
max-width:1120px;margin:auto;padding:1.5rem}}h1,h2,h3,p,figure,dl{{margin:0 0 .5rem}}h2{{margin-top:2rem}}
.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:.6rem}}
.metrics>div,article{{background:white;padding:1rem;border:1px solid #d8e3de;border-radius:.5rem}}
strong{{display:block;font-size:1.35rem}}ul{{padding:0;list-style:none}}meter{{accent-color:#186f56}}
article{{display:grid;grid-template-columns:minmax(120px,256px) 1fr;gap:1.4rem;margin:1rem 0;overflow-wrap:anywhere}}
img{{max-width:100%;height:auto}}small,figcaption,dt{{color:#48625a}}dl{{display:grid;grid-template-columns:auto 1fr;gap:.25rem 1rem}}
dd{{margin:0;white-space:pre-wrap}}a{{color:#096547}}@media(max-width:650px){{article{{grid-template-columns:1fr}}}}
</style><main><h1>真实照片全链路评测</h1><p>{escape(report["split"])} · {escape(mode)}</p>
<section class="metrics">{''.join(cards)}</section><p>比例以正样本为分母。严格指标要求识图标签命中标注。
检索与讲述耗时仅统计实际执行的点，包含节流等待。全程从点选识图开始计时。</p>
<h2>失败与成功分布</h2><ul>{buckets}</ul><h2>逐点记录</h2>{''.join(articles)}</main></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")


async def measure(args, points, sources, calls):
    rows = []
    articles = []
    provider = narration_provider()
    model = None if args.skip_zhida else (MODEL if provider == "zhida" else _qwen_followup_endpoint()[1])
    report = {"split": args.split, "image": args.image, "limit": args.limit, "skip_zhida": args.skip_zhida,
              "zhida_model": model if provider == "zhida" else None, "throttle_s": args.throttle_s,
              "narrator_model": model, "narration_provider": provider if model else None,
              "model_dir": str(point_vision.MODEL_DIR), "planned_points": len(points), "rows": rows}
    meter = SearchMeter(args.throttle_s)
    by_image = {}
    for point in points:
        by_image.setdefault(point["image"], []).append(point)
    for image, annotations in by_image.items():
        frame = prepare_frame(benchmark.get_image(sources[image], args.cache, args.fetch))
        with tempfile.TemporaryDirectory(prefix="pointatlas-eval-") as directory:
            path = Path(directory) / "frame.jpg"
            path.write_bytes(frame.data)
            for point in annotations:
                row = await evaluate_point(point, path, frame, calls, meter, args.skip_zhida)
                rows.append(row)
                report.update(complete=len(rows) == len(points), summary=summarize(rows))
                benchmark.save_report(args.output, report)
                print(f'{len(rows)}/{len(points)} {image} · {point["target"]} · '
                      f'{row["failure_bucket"]} · {row["total_s"]:.3f} s', flush=True)
                if args.html:
                    articles.append(point_html(row, thumbnail(path, point)))
    if args.html:
        write_html(args.html, report, articles)
    print(json.dumps(report["summary"], ensure_ascii=False), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", required=True, help="Comma-separated selection from " + ", ".join(SPLITS))
    parser.add_argument("--image", help="Only include this image filename.")
    parser.add_argument("--limit", type=int, help="Maximum number of selected points across all splits.")
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned samples.")
    parser.add_argument("--cache", type=Path, default=benchmark.ROOT / "data/cache/benchmark-points")
    parser.add_argument("--skip-zhida", action="store_true", help="Keep real search and source matching; use excerpts.")
    parser.add_argument("--throttle-s", type=float, default=.4, help="Seconds between consecutive Zhihu searches.")
    parser.add_argument("--output", type=Path, required=True, help="JSON checkpoint, updated after each point.")
    parser.add_argument("--html", type=Path, help="Write a standalone HTML report with annotated crops.")
    args = parser.parse_args(argv)
    splits = [s.strip() for s in args.split.split(",")]
    if any(s not in SPLITS for s in splits):
        parser.error("--split must select from " + ", ".join(SPLITS))
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if not math.isfinite(args.throttle_s) or args.throttle_s < 0:
        parser.error("--throttle-s must be finite and nonnegative")
    if args.html and args.html.resolve() in (args.output.resolve(), Path(str(args.output) + ".partial").resolve()):
        parser.error("--html must be distinct from the JSON checkpoint and its .partial file")
    try:
        points, sources = select_points(splits, args.image, args.limit)
    except (FileNotFoundError, ValueError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with patch.dict(os.environ, {"POINTATLAS_VISION_PROVIDER": "local"}), point_vision.local_model():
        if not point_vision.available():
            raise RuntimeError("Local vision model unavailable. Check the installed model and llama-server.")
        with benchmark.count_model_requests() as calls:
            asyncio.run(measure(args, points, sources, calls))


if __name__ == "__main__":
    main()
