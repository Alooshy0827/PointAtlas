"""触控评测：按人工标注点计算 hit@1、误命中率、未命中率。

标注格式 data/eval/touch_labels.json：
  {"items": [
    {"page_id": "0804644a4e43034f", "x": 0.31, "y": 0.42,
     "expected": "小和尚"}
  ]}

x/y 为页面归一化坐标（左上 0,0，右下 1,1）。
用法：
  python tools/eval_touch.py --labels data/eval/touch_labels.json
  python tools/eval_touch.py --labels ... --jitter-mm 5,10,15 --trials 200
输出：data/reports/touch_eval_<时间戳>.json

抖动敏感性（--jitter-mm）：对每个标注点加指定 σ（毫米）的二维高斯噪声，
模拟指尖定位误差，重复 --trials 轮，报告每个 σ 下的 hit@1 均值。
用于离线回答"定位噪声多大时命中开始塌"，指导命中半径与滤波参数。

采用 0.12 页的矩形距离阈值，按 POINTATLAS_TOUCH_LOCAL_VLM 切换单锚点兜底。
"""
import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.touch_pick import DEFAULT_TOUCH_MAX_D, pick_object_near, usable_object_name  # noqa: E402
from backend.agents.retrieval import ContentCache  # noqa: E402

# B1 根治：判定口径写入输出报告，避免与历史 0.08 数字混算。
JUDGE_ALGORITHM = "tools.touch_pick.pick_object_near"
JUDGE_MAX_D = DEFAULT_TOUCH_MAX_D
BOOK_W_MM, BOOK_H_MM = 420.0, 300.0


def judge(page, x: float, y: float) -> str:
    """用矩形距离判定返回对象名；未命中返回空串。"""
    picked, _ = pick_object_near(page.objects, x, y, max_d=JUDGE_MAX_D)
    return usable_object_name(picked) or (picked.get("name", "") if picked else "")


def jitter_items(labels_items, cache, sigma_mm: float, trials: int,
                 seed: int = 7) -> dict:
    """抖动敏感性：σ mm 高斯噪声下的 hit@1 均值。

    毫米 → 归一化：u 轴除书宽 BOOK_W、v 轴除书高 BOOK_H（同一物理噪声
    在两轴的归一化幅度不同）。
    """
    rng = random.Random(seed)
    su = sigma_mm / BOOK_W_MM
    sv = sigma_mm / BOOK_H_MM
    pages = {p["page_id"]: cache.get(p["page_id"]) for p in labels_items}
    hits = 0
    total = 0
    for _ in range(trials):
        for item in labels_items:
            page = pages[item["page_id"]]
            if page is None:
                continue
            x = float(item["x"]) + rng.gauss(0.0, su)
            y = float(item["y"]) + rng.gauss(0.0, sv)
            got = judge(page, x, y)
            hits += 1 if got == item.get("expected", "") else 0
            total += 1
    return {"sigma_mm": sigma_mm, "trials": trials,
            "hit_at_1": round(hits / total, 4) if total else 0.0}


def summarize(items: list[dict]) -> dict:
    hit = wrong = miss = 0
    details = []
    for item in items:
        got = item.get("got", "")
        expected = item.get("expected", "")
        if not got:
            miss += 1
            ok = False
        else:
            ok = got == expected
            if ok:
                hit += 1
            else:
                wrong += 1
        details.append({**item, "ok": ok})
    total = len(items)
    return {
        "total": total,
        "hit": hit,
        "wrong_object": wrong,
        "miss": miss,
        "hit_at_1": round(hit / total, 4) if total else 0.0,
        "false_object_rate": round(wrong / total, 4) if total else 0.0,
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--labels", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--jitter-mm", default="",
                        help="逗号分隔的 σ 列表（毫米），开启抖动敏感性分析")
    parser.add_argument("--trials", type=int, default=100,
                        help="每个 σ 的重复轮数（默认 100）")
    args = parser.parse_args()

    labels = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    cache = ContentCache()

    if args.jitter_mm:
        sigmas = [float(s) for s in args.jitter_mm.split(",") if s.strip()]
        curve = [jitter_items(labels.get("items") or [], cache, s,
                              args.trials) for s in sigmas]
        out = Path(args.out) if args.out else (
            ROOT / "data" / "reports" /
            f"touch_jitter_{datetime.now():%Y%m%d_%H%M%S}.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "judge_algorithm": JUDGE_ALGORITHM,
            "judge_max_d": JUDGE_MAX_D,
            "judge_note": "矩形距离判定；历史 0.08 recognize_touch 数字不可混算",
            "jitter": curve,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        for row in curve:
            print(f"σ={row['sigma_mm']:>5.1f} mm → hit@1="
                  f"{row['hit_at_1'] * 100:.1f}%（{row['trials']} 轮）")
        print(f"已写入 {out}")
        return 0
    items = []
    for point in labels.get("items") or []:
        page = cache.get(point["page_id"])
        if page is None:
            items.append({**point, "got": "", "note": "页面未缓存"})
            continue
        items.append({**point, "got": judge(page, float(point["x"]),
                                            float(point["y"]))})

    summary = {
        "judge_algorithm": JUDGE_ALGORITHM,
        "judge_max_d": JUDGE_MAX_D,
        "judge_note": "矩形距离判定；历史 0.08 recognize_touch 数字不可混算",
        **summarize(items),
    }
    out = Path(args.out) if args.out else (
        ROOT / "data" / "reports" /
        f"touch_eval_{datetime.now():%Y%m%d_%H%M%S}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"标注点 {summary['total']} 个：hit@1="
          f"{summary['hit_at_1'] * 100:.1f}% "
          f"误命中={summary['wrong_object']} 未命中={summary['miss']}")
    print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
