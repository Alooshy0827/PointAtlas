"""离线短句语音回环，按语速统计 ASR 转写与原句完全相符的比例。

用法：
    python -m tools.voice_roundtrip                 # 全量（约几分钟）
    python -m tools.voice_roundtrip --speeds 1.0    # 只跑一档
    python -m tools.voice_roundtrip --json out.json # 落盘明细
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CORPUS = [
    # --- 翻页/讲述控制 ---
    "下一页",
    "翻到下一页",
    "上一页",
    "翻回上一页",
    "再讲一遍",
    "我没听懂再讲一遍",
    "继续讲",
    "然后呢",
    # --- 确认/拒绝（整句锚定，最易被语速破坏） ---
    "讲吧",
    "好呀",
    "想听",
    "不要",
    "我不想听了",
    # --- 学习/问答 ---
    "教我认字",
    "这个字怎么读",
    "为什么小和尚要挑水",
    "这是什么呀",
    "他在干嘛",
    # --- 社交/陪伴 ---
    "你好",
    "谢谢你",
    "我不开心",
    "你是谁",
    "刚才讲了什么",
    "我眼睛累了",
    # --- 语音调节 ---
    "慢一点",
    "快一点",
    "大声一点",
    "小声一点",
    # --- 探索 ---
    "回到书",
    "往左",
    "往右",
    # --- 儿童口语变体（容错重点） ---
    "那个那个再讲一遍",
    "嗯我想听故事",
    "好好好",
    "下下一页",
    # --- 否定陷阱（不应被误判成指令） ---
    "不要翻页",
    "先别讲",
    # --- 日常环境声（always 模式下不应误触发指令） ---
    "妈妈我饿了",
    "今天天气真好",
    "我需要一支笔",
]

SPEEDS = (0.6, 0.8, 1.0, 1.2, 1.6)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--speeds", nargs="*", type=float, default=list(SPEEDS))
    ap.add_argument("--json", default=None)
    ap.add_argument("--keep", default=None, help="保留合成 wav 的目录")
    args = ap.parse_args()

    from backend.agents import asr_cpu, tts_cpu

    rows = []
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="voice_rt_") as td:
        out_dir = Path(args.keep) if args.keep else Path(td)
        out_dir.mkdir(parents=True, exist_ok=True)
        for text in CORPUS:
            for speed in args.speeds:
                wav = out_dir / f"rt_{abs(hash((text, speed))) % 99999}.wav"
                try:
                    tts_cpu.synthesize_to_file(text, wav, speed=speed)
                except Exception as exc:
                    rows.append({"text": text, "speed": speed,
                                 "error": f"tts: {exc}"})
                    continue
                try:
                    heard = asr_cpu.transcribe_text(wav)
                except Exception as exc:
                    rows.append({"text": text, "speed": speed,
                                 "error": f"asr: {exc}"})
                    continue
                rows.append({"text": text, "speed": speed, "heard": heard,
                             "ok": heard == text})
                if not args.keep:
                    wav.unlink(missing_ok=True)

    # --- 汇总 ---
    def acc(subset):
        return (sum(1 for r in subset if r.get("ok")),
                sum(1 for r in subset if "error" not in r))

    print(f"\n=== 语音链路仿真（{time.time()-t0:.0f}s，"
          f"{len(CORPUS)} 语料 × {len(args.speeds)} 档语速）===")
    print(f"{'语速':>5} {'原句匹配率':>10}")
    for sp in args.speeds:
        sub = [r for r in rows if r["speed"] == sp]
        ok, total = acc(sub)
        print(f"{sp:>5} {ok}/{total} ({ok/max(1,total)*100:.0f}%)")

    fails = [r for r in rows if "error" not in r and not r["ok"]]
    print(f"\n=== 失败明细（{len(fails)} 条）===")
    for r in fails:
        print(f"  [{r['speed']}x] 说「{r['text']}」→ 听成「{r['heard']}」")
    errs = [r for r in rows if "error" in r]
    for r in errs:
        print(f"  [ERR {r['speed']}x] {r['text']}: {r['error']}")

    if args.json:
        Path(args.json).write_text(
            json.dumps({"corpus": len(CORPUS), "speeds": args.speeds,
                        "rows": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"\n明细已落盘：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
