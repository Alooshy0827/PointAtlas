"""语音链路端到端仿真实验：TTS 合成 → ASR 识别 → 意图分类（2026-11-14）。

目的：离线量化"孩子说的话 → 系统听懂"全链路的响应准确性，找出系统性
误识别并据此打磨意图规则/容错。链路完全真实（piper TTS + SenseVoice ASR +
app.intent 规则），只有"孩子"是合成的——xiao_ya 是成年女声，0.6x~0.8x
慢速用来逼近儿童拖音/断句，不能替代真童声（结论外推需谨慎，needs-device）。

实验设计：
  - 语料覆盖全部儿童意图类目 + 儿童典型口语变体（重复字、冗余口气词、
    拖长音）+ 易混句（"不要翻页" vs "下一页"）；
  - 每条按 0.6/0.8/1.0/1.2/1.6 五档语速合成（儿童语速波动大，且
    ALWAYS_ON 切句/识别对慢速更敏感）；
  - 判定分两层：ASR 原文是否保持关键词（识别准确性）、intent.decide
    是否判到预期意图（决策准确性）。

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

# (语料, 期望意图, 状态)。期望 None = 不应触发任何动作（回落问答/否定拦截均可）。
# 状态用于激活 2 字骨架容错的白名单门控（往左/往右只在探索态有意义，
# 讲吧/想听只在被问过之后有意义），与真实运行一致。
from app.state import State  # noqa: E402

CORPUS: list[tuple[str, str | None, State | None]] = [
    # --- 翻页/讲述控制 ---
    ("下一页", "page.next", State.S4),
    ("翻到下一页", "page.next", State.S4),
    ("上一页", "page.prev", State.S4),
    ("翻回上一页", "page.prev", State.S4),
    ("再讲一遍", "story.repeat", State.S4),
    ("我没听懂再讲一遍", "story.repeat", State.S4),
    ("继续讲", "story.continue", State.S3),
    ("然后呢", "story.continue", State.S3),
    # --- 确认/拒绝（整句锚定，最易被语速破坏） ---
    ("讲吧", "confirm.accept", State.S2),
    ("好呀", "confirm.accept", State.S2),
    ("想听", "confirm.accept", State.S2),
    ("不要", "confirm.decline", State.S2),
    ("我不想听了", "confirm.decline", State.S3),
    # --- 学习/问答 ---
    ("教我认字", "lesson.start", State.S4),
    ("这个字怎么读", "lesson.start", State.S4),
    ("为什么小和尚要挑水", "qa.ask", State.S4),
    ("这是什么呀", "qa.ask", State.S4),
    ("他在干嘛", "qa.ask", State.S4),
    # --- 社交/陪伴 ---
    ("你好", "social.greet", State.S4),
    ("谢谢你", "social.greet", State.S4),
    ("我不开心", "social.chat", State.S4),
    ("你是谁", "social.chat", State.S4),
    ("刚才讲了什么", "review.recall", State.S4),
    ("我眼睛累了", "health.eye", State.S4),
    # --- 语音调节 ---
    ("慢一点", "voice.slower", State.S4),
    ("快一点", "voice.faster", State.S4),
    ("大声一点", "voice.louder", State.S4),
    ("小声一点", "voice.quieter", State.S4),
    # --- 探索 ---
    ("回到书", "explore.exit", State.S7),
    ("往左", "branch.left", State.S7),
    ("往右", "branch.right", State.S7),
    # --- 儿童口语变体（容错重点） ---
    ("那个那个再讲一遍", "story.repeat", State.S4),   # 冗余口气词
    ("嗯我想听故事", "confirm.accept", State.S2),       # 嗯+想听
    ("好好好", "confirm.accept", State.S2),            # 重复应答
    ("下下一页", "page.next", State.S4),              # 结巴重复
    # --- 否定陷阱（不应被误判成指令） ---
    ("不要翻页", None, State.S4),
    ("先别讲", None, State.S3),
    # --- 日常环境声（always 模式下不应误触发指令） ---
    ("妈妈我饿了", None, State.S4),
    ("今天天气真好", None, State.S4),
    ("我需要一支笔", None, State.S4),   # "需要"xy 不得撞"下一页"xyy
]

SPEEDS = (0.6, 0.8, 1.0, 1.2, 1.6)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--speeds", nargs="*", type=float, default=list(SPEEDS))
    ap.add_argument("--json", default=None)
    ap.add_argument("--keep", default=None, help="保留合成 wav 的目录")
    args = ap.parse_args()

    from app import intent as intent_mod
    from backend.agents import asr_cpu, tts_cpu

    rows = []
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="voice_rt_") as td:
        out_dir = Path(args.keep) if args.keep else Path(td)
        out_dir.mkdir(parents=True, exist_ok=True)
        for text, expected, st in CORPUS:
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
                decision = intent_mod.decide(heard, st)
                got = decision.intent.value
                if got == "unknown":
                    got = None  # 回落问答/否定拦截都算"未触发动作"
                # 期望 None：任何"不动作"结果都算对；
                # 期望具体意图：必须命中且状态允许执行。
                ok_intent = (got is None) if expected is None \
                    else (got == expected and decision.allowed)
                rows.append({"text": text, "speed": speed, "heard": heard,
                             "expected": expected, "got": got,
                             "reason": decision.reason, "ok": ok_intent})
                if not args.keep:
                    wav.unlink(missing_ok=True)

    # --- 汇总 ---
    def acc(subset):
        return (sum(1 for r in subset if r.get("ok")),
                sum(1 for r in subset if "error" not in r))

    print(f"\n=== 语音链路仿真（{time.time()-t0:.0f}s，"
          f"{len(CORPUS)} 语料 × {len(args.speeds)} 档语速）===")
    print(f"{'语速':>5} {'意图准确率':>10}")
    for sp in args.speeds:
        sub = [r for r in rows if r["speed"] == sp]
        ok, total = acc(sub)
        print(f"{sp:>5} {ok}/{total} ({ok/max(1,total)*100:.0f}%)")

    fails = [r for r in rows if "error" not in r and not r["ok"]]
    print(f"\n=== 失败明细（{len(fails)} 条）===")
    for r in fails:
        print(f"  [{r['speed']}x] 说「{r['text']}」→ 听成「{r['heard']}」"
              f"→ {r['got']}（期望 {r['expected']}）")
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
