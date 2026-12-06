"""Turn two completed, paired picture-book grounding runs into one offline HTML report."""

import argparse
import base64
import hashlib
import json
import math
import os
from collections import Counter
from functools import lru_cache
from html import escape
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from PIL import Image


PROJECT = Path(__file__).resolve().parents[1]
CROPS = {"auto": "自动裁图", "manual": "人工框裁图"}


def h(value):
    return escape(str(value), quote=True)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalized(value):
    return type(value) in (float, int) and 0 <= value <= 1


def load_freeze(folder):
    path = folder / "freeze.json"
    freeze = read(path)
    if not isinstance(freeze, dict) or freeze.get("box_format", "normalized_xyxy") != "normalized_xyxy":
        raise ValueError("freeze.json 需要归一化的左、上、右、下框坐标")
    points = freeze.get("points")
    if not isinstance(points, list) or not points:
        raise ValueError("freeze.json 缺少落点")
    ids = set()
    for p in points:
        if not isinstance(p, dict) or not all(isinstance(p.get(k), str) and p[k].strip()
                                              for k in ("id", "book", "image", "target", "scene", "auto", "manual")):
            raise ValueError("冻结落点缺少标识、书名、图名、目标或裁图路径")
        uid = p["id"]
        if uid in ids or not p.get("accept"):
            raise ValueError(f"{uid} 的标识重复或缺少允许答案")
        ids.add(uid)
        box = p.get("box")
        if (not isinstance(box, list) or len(box) != 4 or not all(map(normalized, box))
                or box[0] >= box[2] or box[1] >= box[3] or not all(normalized(p.get(k)) for k in ("x", "y"))):
            raise ValueError(f"{uid} 的落点或人工框坐标无效")
    return freeze, hashlib.sha256(path.read_bytes()).hexdigest()


def load_run(path, expected, digest):
    run = read(path)
    if not isinstance(run, dict) or run.get("complete") is not True:
        raise ValueError(f"{path.name} 尚未完整")
    if "freeze_sha256" in run and run["freeze_sha256"] != digest:
        raise ValueError(f"{path.name} 使用的冻结清单不同")
    if not isinstance(run.get("model"), str) or not run["model"].strip() or not isinstance(run.get("rows"), list):
        raise ValueError(f"{path.name} 缺少模型名称或逐点结果")
    index = {}
    for row in run["rows"]:
        if not isinstance(row, dict):
            raise ValueError(f"{path.name} 含无效记录")
        key = (row.get("id"), row.get("condition"))
        if key not in expected or key in index:
            raise ValueError(f"{path.name} 有未登记或重复的落点与裁图组合 {key}")
        if (row.get("error") or type(row.get("correct")) is not bool or type(row.get("anywhere_correct")) is not bool
                or not all(isinstance(row.get(k), str) for k in ("part", "object", "label"))):
            raise ValueError(f"{path.name} 中 {key} 缺少有效预测或评分")
        seconds = row.get("seconds")
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"{path.name} 中 {key} 的用时无效")
        index[key] = row
    if expected != set(index):
        raise ValueError(f"{path.name} 缺少 {len(expected - set(index))} 个落点与裁图组合")
    return run["model"], index


def load_pair(folder, points, digest):
    expected = {(p["id"], crop) for p in points for crop in CROPS}
    first = load_run(folder / "4b.json", expected, digest)
    failures = []
    for name in ("deepseek.json", "larger.json"):
        path = folder / name
        if not path.exists():
            continue
        try:
            second = load_run(path, expected, digest)
        except ValueError as error:
            failures.append(str(error))
            continue
        if second[0] == first[0]:
            raise ValueError("两份预测的模型名称相同，无法形成模型对照")
        return (first, second), name
    raise ValueError("缺少完整可配对的第二份模型结果。" + "。".join(failures))


@lru_cache(maxsize=128)
def jpeg_data(folder, name, digest):
    path = (folder / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(folder):
        raise ValueError(f"图片路径须在本次运行目录内 {name}")
    with Image.open(path) as im:
        if im.format != "JPEG":
            raise ValueError(f"{name} 与约定的 JPEG 格式不符")
        im.verify()
    data = path.read_bytes()
    if digest and hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{name} 与冻结的输入图像 SHA-256 不一致")
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def table(headers, rows):
    """Every data cell passed in here is already escaped markup."""
    heading = "".join(f'<th scope="col">{h(title)}</th>' for title in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for cells in rows)
    return f'<div class="scroll"><table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table></div>'


def score(records, field="correct"):
    return f"{sum(row[field] for row in records)} / {len(records)}"


def summaries(points, runs, titles):
    ids = [p["id"] for p in points]
    totals = []
    for model, index in runs:
        for condition, title in CROPS.items():
            records = [index[uid, condition] for uid in ids]
            hits = sum(r["correct"] for r in records)
            totals.append((h(model), title, score(records), f"{hits / len(ids):.1%}",
                           score(records, "anywhere_correct"), f'{median(r["seconds"] for r in records):.2f}'))
    overall = table(("模型", "裁图", "首选命中 / 落点", "首选命中率", "任一字段命中 / 落点", "中位用时（秒）"), totals)

    pairs = []
    for model, index in runs:
        pairs.append((model, "自动 → 人工", index, "auto", index, "manual"))
    (base, first), (challenger, second) = runs
    for condition, title in CROPS.items():
        pairs.append((title, f"{base} → {challenger}", first, condition, second, condition))
    differences = []
    for fixed, change, a, cond_a, b, cond_b in pairs:
        counts = Counter((a[uid, cond_a]["correct"], b[uid, cond_b]["correct"]) for uid in ids)
        gained, lost = counts[False, True], counts[True, False]
        differences.append((h(fixed), h(change), gained, lost, counts[True, True],
                            counts[False, False], f"{gained - lost:+d}"))
    contrasts = table(("保持相同", "从左到右", "错 → 对", "对 → 错", "都对", "都错", "净增命中（点）"), differences)

    books = {}
    for p in points:
        books.setdefault(p["book"], []).append(p["id"])
    lines = []
    for name, members in books.items():
        cells = [h(titles.get(name, name)), len(members)]
        for _, index in runs:
            for condition in CROPS:
                cells.append(score([index[uid, condition] for uid in members]))
        lines.append(cells)
    headers = ["书名", "落点数", *(f"{model} · {label}" for model, _ in runs for label in CROPS.values())]
    return overall, contrasts, table(headers, lines)


def shared_manual_misses(points, runs):
    links = []
    for i, point in enumerate(points, 1):
        if all(not index[point["id"], "manual"]["correct"] for _, index in runs):
            links.append(f'<a href="#sample-{i}">{h(point["id"])} · {h(point["target"])}</a>')
    lead = f"人工框条件下，两个模型都未首选命中的落点有 {len(links)} 个。"
    return lead + "、".join(links)


def single_name_runs(folder, points, engines, digest):
    files = [folder / (engine + "-one.json") for engine in engines]
    if not any(path.exists() for path in files):
        return {}
    expected = {(point["id"], condition) for point in points for condition in CROPS}
    return {path.stem: load_run(path, expected, digest) for path in files}


def blind_review(folder, points, engines, by_engine, digest):
    path = folder / "blind_review.json"
    if not path.exists():
        return {}, ""
    data = read(path)
    if (not isinstance(data, dict) or data.get("freeze_sha256") != digest or data.get("reviewers") != 2
            or not isinstance(data.get("rows"), list) or not isinstance(data.get("rule"), str) or not data["rule"]):
        raise ValueError("blind_review.json 的冻结清单、审阅人数或判定规则不完整")
    expected = {(engine, uid, cond): row for engine, (_, index) in by_engine.items()
                for (uid, cond), row in index.items()}
    accepted = {}
    for row in data["rows"]:
        if not isinstance(row, dict):
            raise ValueError("blind_review.json 含无效记录")
        key = (row.get("engine"), row.get("id"), row.get("condition"))
        if (key not in expected or key in accepted or row.get("label") != expected[key]["label"]
                or type(row.get("accepted")) is not bool):
            raise ValueError(f"blind_review.json 的模型、条件、主标签或判定无法配对 {key}")
        accepted[key] = row["accepted"]
    if accepted.keys() != expected.keys():
        raise ValueError("blind_review.json 缺少部分预测的盲审结果")
    rows = []
    for engine in engines:
        name = by_engine[engine][0]
        row = [h(name)]
        for condition in CROPS:
            n = sum(accepted[engine, p["id"], condition] for p in points)
            row.append(f"{n} / {len(points)}")
        rows.append(row)
    disagreed = data.get("initial_disagreements")
    if disagreed is not None and (type(disagreed) is not int or not 0 <= disagreed <= len(expected)):
        raise ValueError("blind_review.json 的初始分歧数无效")
    note = "" if disagreed is None else f"两位审阅者初次判定有 {disagreed} 条分歧。"
    return accepted, ('<section><h2>首选标签的语义盲审</h2>'
            f'<p>两位审阅者按单独的语义口径评判首选标签。{h(data["rule"])} {note}</p>'
            + table(("模型", "自动裁图通过 / 落点", "人工框裁图通过 / 落点"), rows) + "</section>")


def single_name_summary(points, engines, by_engine, accepted):
    rows = []
    for engine in engines:
        name, baseline = by_engine[engine]
        single_engine = engine + "-one"
        single_name, single = by_engine[single_engine]
        if single_name != name:
            raise ValueError(f"{single_engine}.json 所用模型与对应首轮模型不同")
        for condition, title in CROPS.items():
            keys = [(p["id"], condition) for p in points]
            single_hits = sum(single[key]["correct"] for key in keys)
            base_hits = sum(baseline[key]["correct"] for key in keys)
            semantic, semantic_delta = "待盲审", "—"
            if accepted:
                single_pass = sum(accepted[(single_engine, *key)] for key in keys)
                base_pass = sum(accepted[(engine, *key)] for key in keys)
                semantic = f"{single_pass} / {len(points)}"
                semantic_delta = f"{single_pass - base_pass:+d}"
            rows.append([h(name), title, f"{single_hits} / {len(points)}", f"{single_hits - base_hits:+d}",
                         semantic, semantic_delta])
    return ('<section><h2>追加实验 · 直接给孩子一个名称</h2>'
            '<p>第一轮要求模型分别说出部位和所属物体。看过第一轮的字段差异后，追加实验改问孩子指到的东西叫什么，'
            '只取一个名称。表中差值按同一模型和同一裁图，计算追加实验相对第一轮首选标签净增的命中点数。</p>'
            + table(("模型", "裁图", "严格命中 / 落点", "严格净增（点）", "盲审通过 / 落点", "盲审净增（点）"), rows)
            + '<p>追加实验复用了同一批图片、落点和人工框。独立验证仍需换一批从未参与设计的插图。</p></section>')


def web_score(folder, points, digest):
    path = folder / "web4b.json"
    if not path.exists():
        return ""
    data = read(path)
    if not isinstance(data, dict) or not data.get("complete"):
        return ""
    if data.get("freeze_sha256") != digest or not isinstance(data.get("rows"), list):
        raise ValueError("web4b.json 的冻结清单或逐点记录无效")
    rows = data["rows"]
    if (len(rows) != len(points) or any(not isinstance(r, dict) or type(r.get("correct")) is not bool for r in rows)
            or {r.get("id") for r in rows} != {p["id"] for p in points}):
        raise ValueError("web4b.json 缺少对应落点的有效评分")
    return f'<p>实际网页使用的 4B 识别流程在同一组原图和点击位置上首选命中 {score(rows)} 个落点。</p>'


def preview(folder, point, condition):
    caption = {"scene": "整图与参考标注", **CROPS}[condition]
    overlay = ""
    if condition == "scene":
        left, top, right, bottom = point["box"]
        overlay = (f'<i class="box" style="left:{left:.5%};top:{top:.5%};'
                   f'width:{right-left:.5%};height:{bottom-top:.5%}"></i>'
                   f'<i class="pin" style="left:{point["x"]:.5%};top:{point["y"]:.5%}"></i>')
    desc = f'{point["book"]} · {point["target"]} · {caption}'
    return (f'<figure><button class="view" type="button" aria-label="放大{h(desc)}">'
            f'<span class="frame"><img loading="lazy" src="{jpeg_data(folder, point[condition], point.get("input_sha256", {}).get(condition))}" alt="{h(desc)}">'
            f'{overlay}</span></button><figcaption>{caption}</figcaption></figure>')


def result_cell(row):
    state, cls = ("命中", "hit") if row["correct"] else ("未命中", "miss")
    extra = " · 任一字段命中" if row["anywhere_correct"] and not row["correct"] else ""
    return (f'<span class="{cls}">{state}{extra}</span> <strong>{h(row["label"] or "未给出标签")}</strong>'
            f'<small>部位 {h(row["part"] or "—")}　物体 {h(row["object"] or "—")}</small>')


def point_card(folder, p, engines, by_engine, titles, number, accepted):
    matrix = []
    single_matrix = []
    for engine in engines:
        model, index = by_engine[engine]
        matrix.append([h(model), *(result_cell(index[p["id"], condition]) for condition in CROPS)])
        single_engine = engine + "-one"
        if single_engine in by_engine:
            cells = [h(model)]
            for condition in CROPS:
                row = by_engine[single_engine][1][p["id"], condition]
                strict = "严格命中" if row["correct"] else "严格未命中"
                judgements = [strict]
                if accepted:
                    passed = accepted[single_engine, p["id"], condition]
                    judgements.append("盲审通过" if passed else "盲审未通过")
                cells.append(f'<strong>{h(row["label"] or "未给出名称")}</strong><small>{" · ".join(judgements)}</small>')
            single_matrix.append(cells)
    accept = p["accept"]
    allowed = "、".join(map(str, accept)) if isinstance(accept, list) else str(accept)
    pictures = "".join(preview(folder, p, c) for c in ("scene", "auto", "manual"))
    return (f'<article id="sample-{number}"><h3>{h(p["target"])}</h3><p>{h(titles.get(p["book"], p["book"]))} · {h(p["image"])} · {h(p["id"])}</p>'
            f'<p class="meta">允许答案　{h(allowed)}</p><div class="pictures">{pictures}</div>'
            + table(("第一轮模型", "自动裁图", "人工框裁图"), matrix)
            + (table(("单名称复测", "自动裁图", "人工框裁图"), single_matrix) if single_matrix else "") + "</article>")


def credits(books):
    items = []
    for book in books:
        url = book.get("source", "")
        parsed = urlsplit(url)
        linked = bool(parsed.scheme in {"https", "http"} and parsed.netloc and not parsed.username and not parsed.password)
        source = f' <a href="{h(url)}" rel="noreferrer">原书</a>' if linked else ""
        info = " · ".join(str(book[k]) for k in ("author", "illustrator", "year", "rights") if book.get(k))
        items.append(f'<li>{h(book.get("title", book["id"]))} · {h(info)}{source}</li>')
    return "<h2>图像来源</h2><ul>" + "".join(items) + "</ul>" if items else ""


def findings(folder, digest):
    path = folder / "findings.json"
    if not path.exists():
        return ""
    data = read(path)
    if not isinstance(data, dict) or data.get("freeze_sha256") != digest:
        raise ValueError("findings.json 使用的冻结清单不同")
    paragraphs = data.get("paragraphs")
    if not isinstance(paragraphs, list) or not paragraphs or not all(isinstance(s, str) and s.strip() for s in paragraphs):
        raise ValueError("findings.json 缺少摘要段落")
    return '<aside class="findings"><h2>这批绘本给出的判断</h2>' + "".join(f"<p>{h(s)}</p>" for s in paragraphs) + "</aside>"


STYLE = """
:root {color-scheme:light; font-family:Inter,-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
color:#172c34;background:#f8f7f2;font-size:16px;line-height:1.6}
* {box-sizing:border-box} body {margin:0} main {width:100%;max-width:1240px;margin:auto;padding:3rem clamp(1rem,4vw,3rem) 5rem}
h1,h2,h3 {line-height:1.23;margin:0} h1 {font-size:clamp(2rem,5vw,3.7rem);letter-spacing:-.035em}
h2 {font-size:1.55rem;margin-top:2.8rem} h3 {font-size:1.25rem} p {margin:.55rem 0 1rem}
.findings {border-left:.25rem solid #276052;background:#eaf1ea;padding:1rem 1.2rem;margin:1.4rem 0}
.findings h2 {margin:0}.findings p:last-child {margin-bottom:0}
.scroll {max-width:100%;overflow-x:auto} table {width:100%;border-collapse:collapse;background:white;font-variant-numeric:tabular-nums}
td,th {border-bottom:1px solid #d8dfdb;text-align:left;padding:.6rem .8rem;vertical-align:top}
th {background:#e3ede6;font-size:.88rem;white-space:nowrap} td:first-child {font-weight:600}
article {margin:1.25rem 0;padding:clamp(.85rem,2vw,1.6rem);background:#fffefa;border:1px solid #d8dfdb;border-radius:12px}
article p {margin:.3rem 0;color:#425a60}.meta,small,figcaption {font-size:.86rem;color:#40545b} small {display:block}
.pictures {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.65rem;margin:.9rem 0}
figure {margin:0;text-align:center;display:grid;grid-template-rows:1fr auto}figcaption {padding:.25rem}
.view {border:1px solid #d4dfd8;border-radius:5px;background:#f2f3ed;display:flex;justify-content:center;align-items:center;
width:100%;min-width:0;padding:.25rem;cursor:zoom-in}.frame {display:inline-block;position:relative;line-height:0;max-width:100%}
img {display:block;height:auto;max-width:100%;max-height:19rem}
.box,.pin {position:absolute;pointer-events:none}.box {border:2px dashed #005875;box-shadow:0 0 0 1px #fff9}
.pin {transform:translate(-50%,-50%);width:10px;height:10px;border-radius:50%;background:#d53e1a;border:2px solid white;box-shadow:0 0 0 1px #572b20}
.hit {color:#155e43}.miss {color:#8c341c} pre,code {overflow-wrap:anywhere;white-space:normal}
dialog {max-width:95vw;max-height:95vh;padding:1rem;border:0;border-radius:.65rem}dialog::backdrop {background:#0e1c23bf}
dialog img {max-height:78vh;max-width:86vw}dialog button {float:right;margin-bottom:.5rem;padding:.45rem .8rem}
#zoom-frame {clear:both;text-align:center}.zoomed {position:relative;display:inline-block;line-height:0}
:focus-visible {outline:3px solid #1766a4;outline-offset:2px}
@media(max-width:620px){.pictures {grid-template-columns:repeat(2,minmax(0,1fr))}.pictures figure:first-child{grid-column:1/-1}
main {padding-top:2rem}td,th{padding:.4rem}.view img{max-height:14rem}}
@media print {body,main,article,table{background:white}main{padding:0}article{break-inside:avoid}.view{border:0}}
"""

SCRIPT = """
const dialog = document.querySelector('dialog');
const zoomFrame = document.querySelector('#zoom-frame');
document.addEventListener('click', event => {
  const button = event.target.closest('button.view');
  if (!button) return;
  const frame = button.querySelector('.frame').cloneNode(true);
  frame.className = 'zoomed';
  zoomFrame.replaceChildren(frame);
  dialog.showModal();
});
document.querySelector('#close').addEventListener('click', () => dialog.close());
dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
"""


def generate(folder):
    folder = folder.resolve()
    manifest, digest = load_freeze(folder)
    points = manifest["points"]
    titles = {book["id"]: book.get("title", book["id"]) for book in manifest.get("books", [])}
    runs, second_file = load_pair(folder, points, digest)
    engines = ("4b", Path(second_file).stem)
    singles = single_name_runs(folder, points, engines, digest)
    by_engine = {**dict(zip(engines, runs)), **singles}
    accepted, semantics = blind_review(folder, points, engines, by_engine, digest)
    extra = single_name_summary(points, engines, by_engine, accepted) if singles else ""
    totals, paired, books = summaries(points, runs, titles)
    cards = "".join(point_card(folder, p, engines, by_engine, titles, i, accepted) for i, p in enumerate(points, 1))
    files = "、".join(["freeze.json", *(name + ".json" for name in by_engine),
                      *(name for name in ("blind_review.json", "web4b.json", "findings.json") if (folder / name).exists())])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>绘本圈选对照 · 指间万象</title><style>{STYLE}</style></head>
<body><main><header><h1>绘本圈选对照</h1><p>在 {len(set(p['book'] for p in points))} 本绘本、{len(set(p['image'] for p in points))} 幅插图的 {len(points)} 个固定落点上，比较两种裁图和两种模型。
每个组合都使用同一份冻结标注。</p></header>
{findings(folder, digest)}
<section><h2>四组识别结果</h2><p>首选命中按输出标签与冻结允许答案严格计分。另列部位、物体任一字段的命中数，可查看正确名称是否出现在其他字段。</p>
{totals}{web_score(folder, points, digest)}</section>
{semantics}
<section><h2>同一点发生了哪些变化</h2><p>前两行固定模型，更换裁图。后两行固定裁图，更换模型。净增命中等于纠错点数减去退步点数。两边都错也可能给出了不同答案。</p>
{paired}<p>{shared_manual_misses(points, runs)}</p>
<p>人工框含有人预先给出的目标范围。自动裁图是否能学到相同范围仍需单独验证。同一页或同一本书中的落点可能相关。并列得分可能掩盖逐点变化，观察到的差值也不足以判定失误原因或推断其他绘本上的表现。</p></section>
<section><h2>逐书得分</h2><p>每格给出该书的首选命中数和落点总数。</p>{books}</section>
{extra}
<section><h2>逐点核对</h2><p>点击图片可放大。整图上的红点和虚线框由报告叠加，模型收到的整图没有这些标记。两张裁图保留了模型实际看到的绿色准星。</p>{cards}</section>
<footer>{credits(manifest.get("books", []))}<p>数据文件　{h(files)}<br>冻结清单 SHA-256　<code>{digest}</code></p></footer></main>
<dialog aria-label="放大图片"><button id="close" type="button">关闭</button><div id="zoom-frame"></div></dialog>
<script>{SCRIPT}</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description="由两份完整结果生成可离线查看的绘本点选对照报告")
    parser.add_argument("--runs", type=Path, default=PROJECT / "data/reports/book-grounding-2026-11-22")
    parser.add_argument("--output", type=Path, default=PROJECT / "docs/competition/绘本圈选对照.html")
    args = parser.parse_args()
    try:
        html = generate(args.runs.resolve())
    except (OSError, ValueError) as error:
        parser.exit(1, f"无法生成报告。{error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        stream.write(html)
    os.replace(stream.name, args.output)
    print(args.output)


if __name__ == "__main__":
    main()
