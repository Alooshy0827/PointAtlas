"""Build the offline, paired report for the independent automatic-crop single-name evaluation."""

import argparse
import hashlib
import math
import os
import unicodedata
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from report_book_grounding import PROJECT, SCRIPT, STYLE, credits, h, load_freeze, load_run, preview, read, table


DEFAULT_RUN = PROJECT / "data/reports/book-grounding-v2-2026-11-22"
PROMPT_SHA256 = "bcc20822cc5bfdfab229fe424af430b0f195f12bc942064c0370b6a01c6668ab"
MODELS = ("4b-one", "deepseek-one")
SCOPE = {"whole": "整个物体", "part": "部位或配件"}
REPLAY = "网页 · 云结果回放"


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).strip("。.,，:：;；“”\"")


def load_models(folder, points, digest, prompt):
    expected = {(p["id"], "auto") for p in points}
    sources = {p["id"]: {normalize(label) for label in p["accept"]} for p in points}
    models = []
    for engine in MODELS:
        path = folder / (engine + ".json")
        run = read(path)
        if run.get("freeze_sha256") != digest or run.get("prompt") != prompt:
            raise ValueError(f"{path.name} 没有使用同一份冻结清单和提问")
        name, indexed = load_run(path, expected, digest)
        records = {}
        for (uid, _), row in indexed.items():
            if (normalize(row["label"]) in sources[uid]) != row["correct"]:
                raise ValueError(f"{path.name} 在 {uid} 的严格评分与冻结答案不同")
            records[uid] = row
        models.append((name, records))
    if models[0][0] == models[1][0]:
        raise ValueError("两份模型结果的名称相同")
    return models


def totals(records, ids):
    rows = [records[uid] for uid in ids]
    hits = sum(row["correct"] for row in rows)
    times = sorted(row["seconds"] for row in rows)
    return [f"{hits} / {len(ids)}", f"{hits / len(ids):.1%}", f"{median(times):.2f}",
            f"{times[math.ceil(.95 * len(times)) - 1]:.2f}"]


def paired(first, second, ids):
    return Counter((first[uid]["correct"], second[uid]["correct"]) for uid in ids)


def paired_table(before, after, ids, title):
    flips = paired(before, after, ids)
    gain, loss = flips[False, True], flips[True, False]
    return table(("比较方向", "错 → 对", "对 → 错", "都对", "都错", "净增命中（点）"),
                 [[h(title), gain, loss, flips[True, True], flips[False, False], f"{gain - loss:+d}"]])


def grouped_scores(points, models, field, titles):
    groups = {}
    for p in points:
        groups.setdefault(p.get(field, ""), []).append(p["id"])
    (_, first), (_, second) = models
    rows = []
    for value, ids in groups.items():
        changes = paired(first, second, ids)
        delta = changes[False, True] - changes[True, False]
        rows.append([h(titles.get(value, value)), len(ids), totals(first, ids)[0], totals(second, ids)[0], f"{delta:+d}"])
    return table(("书名" if field == "book" else "落点类型", "落点数", models[0][0], models[1][0], "净增命中（点）"), rows)


def load_web(path, points, digest):
    data = read(path)
    if not isinstance(data, dict) or data.get("complete") is not True or data.get("freeze_sha256") != digest:
        raise ValueError(f"{path.name} 缺少完整结果或与冻结清单不一致")
    ids = {p["id"] for p in points}
    allowed = {p["id"]: {normalize(a) for a in p["accept"]} for p in points}
    index = {}
    for row in data["rows"]:
        uid = row.get("id")
        seconds = row.get("seconds")
        if (uid not in ids or uid in index or type(row.get("correct")) is not bool
                or not isinstance(row.get("label"), str) or type(seconds) not in (float, int)
                or not math.isfinite(seconds) or seconds < 0):
            raise ValueError(f"{path.name} 的落点记录无效")
        expected = row.get("status") == "recognized" and normalize(row["label"]) in allowed[uid]
        if row["correct"] != expected:
            raise ValueError(f"{path.name} 在 {uid} 的得分与网页输出或冻结答案不同")
        index[uid] = row
    if ids != set(index):
        raise ValueError(f"{path.name} 缺少部分落点")
    return index


def web_section(folder, points, digest):
    ids = [p["id"] for p in points]
    measurements = []
    for file, name in (("web4b-original.json", "原网页流程"),
                       ("web4b.json", "新网页流程 · 本地 4B"),
                       ("web-deepseek.json", "新网页流程 · 实时云端"),
                       ("web-deepseek-replay.json", REPLAY)):
        path = folder / file
        if path.exists():
            measurements.append((name, load_web(path, points, digest)))
    if not measurements:
        return "", measurements
    rows = []
    for name, records in measurements:
        scores = totals(records, ids)
        if name == REPLAY:
            scores[2:] = ["—", "—"]
        rows.append([name, *scores])
    summary = table(("整套识别流程", "严格命中 / 落点", "命中率", "中位用时（秒）", "P95（秒）"), rows)
    for (before, old), (after, new) in zip(measurements, measurements[1:]):
        summary += paired_table(old, new, ids, f"{before} → {after}")
    replay_note = ""
    if any(name == REPLAY for name, _ in measurements):
        replay_note = (f"<p>云结果回放复用本次 {len(ids)} 个落点已取得的官方 DeepSeek 回答，实际运行本机视觉和网页后处理。"
                       "回放没有再次请求云端，实时云端调用用时见上方的单名称模型表。网页回放的延迟栏留空。</p>")
    return ("<section><h2>网页识别流程</h2><p>在同一份原图和点击坐标上调用网页所用的识别入口。"
            "整套流程可以通过文字识别等分支直接回答。下表按最终标签计分。</p>" + replay_note
            + summary + "</section>"), measurements


def legacy_section(folder):
    path = folder / "legacy-release.json"
    if not path.exists():
        return ""
    data = read(path)
    if not isinstance(data, list) or not data:
        raise ValueError("legacy-release.json 没有旧图回归记录")
    rows, seen = [], set()
    for row in data:
        if not isinstance(row, list) or len(row) != 7:
            raise ValueError("旧图回归记录格式不符")
        name, x, y, target, label, owner, correct = row
        if (not all(isinstance(s, str) for s in (name, target, label, owner))
                or any(type(v) not in (float, int) or not 0 <= v <= 1 for v in (x, y))
                or type(correct) is not bool or (name, x, y) in seen):
            raise ValueError("旧图回归记录的目标、坐标或评分无效")
        seen.add((name, x, y))
        rows.append([h(name), f"{x:.3f}, {y:.3f}", h(target), h(label or "未命名"), h(owner or "—"),
                     "命中" if correct else "未命中"])
    result = sum(row[-1] for row in data)
    return (f"<section><h2>旧图回归</h2><p>已知样例通过 {result} / {len(data)} 个落点，独立绘本复验单独计分。</p>"
            + table(("旧图", "坐标 x, y", "预期名称", "标签", "所属对象", "回归"), rows) + "</section>")


def decisions(folder, digest):
    path = folder / "decision.json"
    if not path.exists():
        return ""
    data = read(path)
    summary = data.get("summary")
    if (data.get("freeze_sha256") != digest or not isinstance(summary, list) or not summary
            or not all(isinstance(p, str) and p.strip() for p in summary)):
        raise ValueError("decision.json 缺少与本次冻结输入对应的判断")
    return '<aside class="findings"><h2>这批新图给出的判断</h2>' + "".join(f"<p>{h(p)}</p>" for p in summary) + "</aside>"


def card(folder, point, models, web, titles, number):
    uid = point["id"]
    results = []
    for name, records in [*models, *web]:
        row = records[uid]
        result = "命中" if row["correct"] else "未命中"
        cls = "hit" if row["correct"] else "miss"
        duration = "—（回放）" if name == REPLAY else f'{row["seconds"]:.2f}'
        results.append([h(name), h(row["label"] or "未命名"), f'<strong class="{cls}">{result}</strong>', duration])
    first, second = (records[uid]["correct"] for _, records in models)
    change = {(True, True): "两个模型都对", (False, False): "两个模型都错",
              (False, True): "从错到对", (True, False): "从对到错"}[first, second]
    accepted = "、".join(point["accept"])
    return (f'<article id="point-{number}"><h3>{h(point["target"])}</h3><p>{h(titles.get(point["book"], point["book"]))}'
            f' · {h(point["image"])} · {h(uid)} · {change}</p><p class="meta">允许名称　{h(accepted)}</p>'
            f'<div class="pictures">{preview(folder, point, "scene")}{preview(folder, point, "auto")}</div>'
            + table(("识别来源", "实际标签", "严格评分", "用时（秒）"), results) + "</article>")


def render(folder):
    folder = folder.resolve()
    manifest, digest = load_freeze(folder)
    prompt = manifest.get("prompt", "")
    if (manifest.get("protocol") != "independent-single-auto-v1" or manifest.get("conditions") != ["auto"]
            or hashlib.sha256(prompt.encode()).hexdigest() != PROMPT_SHA256 or manifest.get("prompt_sha256") != PROMPT_SHA256):
        raise ValueError("冻结输入不属于本次独立单名称协议")
    points = manifest["points"]
    models = load_models(folder, points, digest, prompt)
    ids = [p["id"] for p in points]
    titles = {book["id"]: book.get("title", book["id"]) for book in manifest.get("books", [])}
    model_scores = [[h(name), *totals(records, ids)] for name, records in models]
    scores = table(("单名称模型", "严格命中 / 落点", "命中率", "中位用时（秒）", "P95（秒）"), model_scores)
    compare = paired_table(models[0][1], models[1][1], ids, f"{models[0][0]} → {models[1][0]}")
    web_info, web = web_section(folder, points, digest)
    cases = "".join(card(folder, p, models, web, titles, i) for i, p in enumerate(points, 1))
    scope = grouped_scores(points, models, "scope", SCOPE) if all("scope" in p for p in points) else ""
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>陌生绘本单名称复验 · 指间万象</title><style>{STYLE}
.pictures{{grid-template-columns:repeat(2,minmax(0,1fr))}}.pictures figure:first-child{{grid-column:auto}}</style></head>
<body><main><h1>陌生绘本单名称复验</h1><p>对 {len(set(p['book'] for p in points))} 本绘本、{len(set(p['image'] for p in points))} 幅插画的 {len(points)} 个落点，
让两个模型各给一个名称。每次收到同样的场景图、点击局部图和提问。</p>{decisions(folder, digest)}
<section><h2>自动裁图的严格命中</h2><p>标签须与冻结清单中的一个名称匹配。评分时统一全半角、去除空白，并修剪首尾标点。
每点用时从请求准备开始到返回回答，含重试时间。将 {len(ids)} 个用时从短到长排列，P95 取第 {math.ceil(.95 * len(ids))} 个。</p>{scores}
<h2>同一落点的变化</h2><p>方向从本地 4B 到 DeepSeek。净增命中等于纠错点数减去退步点数。</p>{compare}
<h2>逐书得分</h2><p>分母是各组落点数。同页的多个落点可能相关，得分只描述这批选取的页面。</p>
{grouped_scores(points, models, 'book', titles)}{scope}</section>{web_info}{legacy_section(folder)}
<section><h2>逐点核对</h2><p>点击图片可放大。整图上的红点和虚线框为阅读报告时添加。模型实际收到无标记的整图，以及带绿色准星的自动裁图。</p>{cases}</section>
<footer>{credits(manifest.get('books', []))}<details><summary>本次冻结记录和提问</summary><p>{h(prompt)}</p><p>提问 SHA-256　<code>{PROMPT_SHA256}</code><br>输入清单 SHA-256　<code>{digest}</code></p></details></footer></main>
<dialog aria-label="放大图片"><button id="close" type="button">关闭</button><div id="zoom-frame"></div></dialog><script>{SCRIPT}</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--output", type=Path, default=PROJECT / "docs/competition/陌生绘本单名称复验.html")
    args = parser.parse_args()
    try:
        html = render(args.runs)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f"无法生成独立复验报告。{error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        stream.write(html)
    os.replace(stream.name, args.output)
    print(args.output)


if __name__ == "__main__":
    main()
