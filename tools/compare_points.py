"""Validate complete point-recognition benchmark pairs and build an offline HTML comparison."""
import argparse
import csv
import hashlib
import json
import math
import os
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

from benchmark_points import DATA, grade, owner_grade, summarize


SPLITS = {"dev": "开发集", "holdout": "主盲测", "everyday": "日常照片盲测", "picturebook": "绘本盲测",
          "owner": "所属对象盲测", "owner_known": "已用图片的所属对象复测",
          "illustration_extra": "陌生绘本平涂与小物盲测"}
KINDS = {"part": "局部", "object": "物体", "nature": "自然物", "texture": "纹理", "text": "文字", "blank": "空白",
         "animal-part": "动物部位", "near-animal": "动物附近", "pet-accessory": "宠物用品", "pet-control": "宠物对照",
         "paint": "物体着色区", "small": "画面小物"}
LABELS = {"correct": "命中", "wrong": "错认", "miss": "未认出", "correct_blank": "正确留空", "false_hit": "空白误报"}
OWNER_LABELS = {"correct": "命中", "wrong": "错认", "unknown": "未判明"}
PASS = {"correct", "correct_blank"}


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def validate(report, annotations, digest, split, file):
    def reject(reason):
        raise ValueError(f"{file.name} 无法比较，{reason}")

    if report.get("complete") is not True or report.get("split") != split:
        reject("报告未完成或组别不一致")
    if report.get("annotation_sha256") != digest:
        reject("标注 SHA-256 与本地冻结清单不一致")
    rows = report.get("rows")
    if not isinstance(rows, list) or len(rows) != len(annotations) or not rows:
        reject("逐点记录数与完整清单不一致")
    for i, (row, expected) in enumerate(zip(rows, annotations), 1):
        if not isinstance(row, dict) or any(row.get(k) != v for k, v in expected.items()):
            reject(f"第 {i} 个落点的顺序、坐标、目标或允许名称与清单不一致")
        if (row.get("status") not in {"recognized", "unclear", "needs_confirmation"}
                or not all(isinstance(row.get(k), str) for k in ("label", "owner", "method"))
                or (row["status"] == "recognized" and not row["label"])):
            reject(f"第 {i} 个落点缺少有效的识别状态或名称")
        if grade(expected, row) != row.get("verdict"):
            reject(f"第 {i} 个落点的评分与冻结规则不一致")
        if expected.get("owner_accept"):
            owner_result = owner_grade(expected, {**row, "object": row["owner"]})
            if row.get("owner_verdict") != owner_result:
                reject(f"第 {i} 个落点的所属对象评分与冻结规则不一致")
        elif "owner_verdict" in row:
            reject(f"第 {i} 个落点的所属对象缺少参考标注")
        for key in ("seconds", "vision_seconds", "vision_calls"):
            value = row.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                reject(f"第 {i} 个落点的耗时或调用数无效")
        if type(row["vision_calls"]) is not int:
            reject(f"第 {i} 个落点的调用数不是整数")
    expected_summary = summarize(rows)
    if report.get("summary") != expected_summary:
        reject("汇总数值与逐点记录不一致")


def get_pair(old_path, new_path):
    old, new = (json.loads(path.read_text(encoding="utf-8")) for path in (old_path, new_path))
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise ValueError("基准 JSON 须为完整报告对象")
    split = old.get("split")
    if split not in SPLITS:
        raise ValueError(f"{old_path.name} 组别无效")
    prefix = "" if split in {"dev", "holdout"} else split + "_"
    point_file = DATA / (prefix + "points.csv")
    points = [row for row in read_csv(point_file) if row["split"] == split]
    # The runner visits each image once and visits its points in annotation order.
    ordered = [row for image in dict.fromkeys(row["image"] for row in points)
               for row in points if row["image"] == image]
    if len({(p["image"], p["x"], p["y"]) for p in ordered}) != len(ordered):
        raise ValueError(f"{split} 标注中有重复落点")
    digest = hashlib.sha256(point_file.read_bytes()).hexdigest()
    for report, path in ((old, old_path), (new, new_path)):
        validate(report, ordered, digest, split, path)
    source_file = "everyday_sources.csv" if split == "owner_known" else prefix + "sources.csv"
    sources = {row["image"]: row["url"] for row in read_csv(DATA / source_file)}
    if any(p["image"] not in sources for p in points):
        raise ValueError(f"{split} 的来源清单不完整")
    old["_file"], new["_file"] = old_path.name, new_path.name
    return split, old, new, sources


def h(value):
    return escape(str(value), quote=True)


def table(headings, rows):
    return ('<div class="scroll"><table><thead><tr>'
            + "".join(f'<th scope="col">{h(c)}</th>' for c in headings)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def summary_table(old_rows, new_rows):
    lines = []
    owner_test = "owner_verdict" in old_rows[0]
    kinds = list(dict.fromkeys(row["kind"] for row in old_rows))
    for kind in ["", *kinds]:
        for version, rows in (("旧版", old_rows), ("新版", new_rows)):
            s = summarize([r for r in rows if not kind or r["kind"] == kind])
            numbers = s["verdicts"]
            accuracy = "—" if s["target_accuracy"] is None else f'{s["target_accuracy"]:.1%}'
            cells = [KINDS.get(kind, kind) if kind else "全部", version, s["points"],
                     *(numbers[k] for k in LABELS), accuracy, f'{s["median_s"]:.2f}',
                     f'{s["p95_s"]:.2f}', f'{s["elapsed_sum_s"]:.1f}', s["vision_calls"]]
            if owner_test:
                cells.extend(s["owner_verdicts"][k] for k in OWNER_LABELS)
                cells.append(s["label_and_owner_correct"])
            lines.append("<tr>" + "".join(f"<td>{h(c)}</td>" for c in cells) + "</tr>")
    headings = ["类型", "版本", "落点", *LABELS.values(), "目标命中率", "中位秒", "P95 秒", "合计秒", "模型调用"]
    if owner_test:
        headings.extend(["所属对象命中", "所属对象错认", "所属未判明", "部位及所属均命中"])
    return table(headings, lines)


def source_link(image, url, output):
    if url:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError(f"{image} 的来源地址无效")
    else:
        local = DATA / image
        if local.parent != DATA or not local.is_file():
            raise ValueError(f"{image} 的本地来源缺失")
        url = quote(os.path.relpath(local, output.parent))
    return f'<a href="{h(url)}" target="_blank" rel="noreferrer noopener">{h(image)}</a>'


def prediction(row):
    label, owner = h(row["label"] or "—"), h(row["owner"] or "—")
    cls = "hit" if row["verdict"] in PASS else "error"
    owner_score = " · " + OWNER_LABELS[row["owner_verdict"]] if "owner_verdict" in row else ""
    return (f'<td><strong class="{cls}">{LABELS[row["verdict"]]}</strong><br>{label}'
            f'<br><small>所属对象 {owner}{owner_score}</small></td>')


def succeeded(row):
    return row["verdict"] in PASS and row.get("owner_verdict", "correct") == "correct"


def point_table(old_rows, new_rows, sources, output):
    lines = []
    for old, new in zip(old_rows, new_rows):
        old_good, new_good = succeeded(old), succeeded(new)
        tags = []
        if not new_good:
            tags.append("remaining")
        if old_good and not new_good:
            tags.append("regressed")
        if not old_good and new_good:
            tags.append("improved")
        image = old["image"]
        first = source_link(image, sources[image], output)
        expected_owner = " · " + h(old["owner_target"]) if old.get("owner_target") else ""
        lines.append(f'<tr data-result="{" ".join(tags)}"><td>{first}<br><small>'
                     f'({h(old["x"])}, {h(old["y"])})</small></td><td>{h(old["target"])}<br>'
                     f'<small>{h(KINDS.get(old["kind"], old["kind"]))}{expected_owner}</small></td>'
                     + prediction(old) + prediction(new)
                     + f'<td>{old["seconds"]:.2f} → {new["seconds"]:.2f}</td>'
                     + f'<td>{old["vision_calls"]} → {new["vision_calls"]}</td></tr>')
    return table(["原图与位置", "点选目标", "旧版识别", "新版识别", "耗时（秒）", "模型调用"], lines)


STYLE = """
:root { font: 16px/1.6 system-ui, sans-serif; color: #203741; background: #f6f8f8; }
body { max-width: 1250px; margin: auto; padding: 2rem clamp(1rem,3vw,3rem); }
h1, h2, h3 { line-height: 1.3; }
h1 { font-size: 2rem; }
h2 { margin-top: 2.5rem; }
h3 { font-size: 1.1rem; margin-top: 1.8rem; }
.scroll { overflow: auto; background: white; border: 1px solid #cbd7d6; border-radius: 8px; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: .55rem .7rem; border-bottom: 1px solid #dae4e2; }
th { white-space: nowrap; background: #e5edec; }
tr[hidden] { display: none; }
small, p { color: #435861; }
small { font-size: .81rem; }
.hit, a { color: #135e59; }
.error { color: #973913; }
select { font: inherit; padding: .25rem .6rem; background: white; }
a { overflow-wrap: anywhere; }
details { margin: 1rem 0; }
code { overflow-wrap: anywhere; }
summary { cursor: pointer; }
"""


def write_html(pairs, output, versions=None):
    versions = versions or {}
    has_owners = any("owner_verdicts" in old["summary"] for _, old, _, _ in pairs)
    parts = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" '
             'content="width=device-width,initial-scale=1"><title>指间万象 · 点选对比</title>'
             f'<style>{STYLE}</style><main><h1>指间万象 · 网页点选识别对比</h1>'
             '<p>目标命中率按所有有目标的落点计算。空白处单列。耗时包含识别，不含启动模型、'
             '检索知乎或生成讲述。每次向本地视觉模型发出请求计作一次调用。</p>']
    overview = []
    for split, old, new, _ in pairs:
        a, b = old["summary"], new["summary"]
        positives = b["points"] - b["verdicts"].get("correct_blank", 0) - b["verdicts"].get("false_hit", 0)
        owner_cell = ""
        if has_owners:
            joint = (f'{a["label_and_owner_correct"]} → {b["label_and_owner_correct"]}'
                     if "owner_verdicts" in a else "—")
            owner_cell = f"<td>{joint}</td>"
        overview.append(f'<tr><td><a href="#{split}">{h(SPLITS[split])}</a></td>'
                        f'<td>{a["verdicts"].get("correct", 0)} / {positives}</td>'
                        f'<td>{b["verdicts"].get("correct", 0)} / {positives}</td>'
                        f'{owner_cell}<td>{a["median_s"]:.2f} → {b["median_s"]:.2f}</td>'
                        f'<td>{a["vision_calls"]} → {b["vision_calls"]}</td></tr>')
    headings = ["数据组", "旧版命中 / 有目标", "新版命中 / 有目标"]
    if has_owners:
        headings.append("部位及所属均命中（旧 → 新）")
    parts.append(table([*headings, "单点中位秒", "模型总调用"], overview))
    if has_owners:
        parts.append("<p>所属对象专项单列。每个落点要同时认对部位和所属对象才算通过。"
                     "已用图片的复测单列展示，各组独立统计。</p>")
    parts.append('<p><label>逐点记录 <select id="filter"><option value="">全部</option>'
             '<option value="remaining">新版仍未命中</option><option value="regressed">新版退步</option>'
             '<option value="improved">新版修正</option></select></label></p>')
    for split, old, new, sources in pairs:
        summary = new["summary"]
        outcomes = [(succeeded(a), succeeded(b)) for a, b in zip(old["rows"], new["rows"])]
        base_name, candidate_name = versions.get(split, (old["_file"], new["_file"]))
        parts.append(f'<section id="{split}"><h2>{h(SPLITS[split])}</h2><p>{summary["images"]} 张原图，'
                     f'{summary["points"]} 个落点。新版修正 {outcomes.count((False, True))} 个落点，'
                     f'{outcomes.count((True, False))} 个落点退步。</p>'
                     f'<p>旧版为 {h(base_name)}。新版为 {h(candidate_name)}。</p><h3>识别与耗时</h3>')
        parts.append(summary_table(old["rows"], new["rows"]))
        parts.append("<h3>逐点记录</h3>")
        parts.append(point_table(old["rows"], new["rows"], sources, output))
        parts.append(f'<details><summary>标注校验与运行记录</summary><p>标注 SHA-256 '
                     f'<code>{h(new["annotation_sha256"])}</code></p>'
                     f'<p>旧版文件 <code>{h(old["_file"])}</code><br>'
                     f'新版文件 <code>{h(new["_file"])}</code></p></details></section>')
    parts.append("""</main><script>
document.getElementById('filter').addEventListener('change',function(){
  for (const row of document.querySelectorAll('tr[data-result]')) {
    row.hidden = this.value !== '' && !row.dataset.result.split(' ').includes(this.value);
  }
});
</script></html>""")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(parts), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, action="append", required=True,
                        metavar=("BASELINE_JSON", "CANDIDATE_JSON"), type=Path)
    parser.add_argument("--versions", nargs=3, action="append", default=[],
                        metavar=("SPLIT", "BASELINE_NAME", "CANDIDATE_NAME"),
                        help="Display names for this split's two versions; defaults to report filenames.")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        if any(args.output.resolve() == path.resolve() for pair in args.pair for path in pair):
            raise ValueError("HTML 输出不能覆盖输入的 JSON 报告")
        pairs = [get_pair(old, new) for old, new in args.pair]
        splits = {p[0] for p in pairs}
        if len(splits) != len(pairs):
            raise ValueError("同一组别出现了多次")
        versions = {split: (a, b) for split, a, b in args.versions}
        if len(versions) != len(args.versions) or versions.keys() - splits:
            raise ValueError("版本名称应与输入组别逐组对应")
        write_html(pairs, args.output.resolve(), versions)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"未生成对比报告。{exc}\n")


if __name__ == "__main__":
    main()
