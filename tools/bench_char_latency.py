"""角色活化链路的延迟基准（离线、不需要相机/投影仪）。

测四段，单位 ms：
  1. 音色模型冷加载（首用一次）
  2. 分角色合成（20 字短句，稳态）
  3. 同句缓存命中（scheduler._speak_answer 的第二轮）
  4. 动画指令生成（char_anim.build_char_commands，每帧成本）

用法：
    python tools/bench_char_latency.py
    python tools/bench_char_latency.py --text "我是小和尚，我在山上挑水。" --reps 5
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import char_anim  # noqa: E402
from backend.agents import tts_cpu  # noqa: E402


def _ms(t0: float) -> float:
    return (time.perf_counter() - t0) * 1000.0


def bench_cold_load() -> dict:
    out = {}
    tts_cpu.unload()
    for vid in tts_cpu.voices():
        t0 = time.perf_counter()
        tts_cpu.load("", vid)
        out[vid] = _ms(t0)
    return out


def bench_synth(text: str, reps: int) -> dict:
    from backend.agents import speech

    out = {}
    tmp = Path(tempfile.gettempdir())
    for vid in tts_cpu.voices():
        # 预热一次（不计入稳态）
        speech.speak_to_file(text, tmp / f"_bench_{vid}_warm.wav", voice=vid)
        samples = []
        for i in range(max(1, reps)):
            t0 = time.perf_counter()
            speech.speak_to_file(text, tmp / f"_bench_{vid}_{i}.wav", voice=vid)
            samples.append(_ms(t0))
        out[vid] = {
            "median": round(statistics.median(samples), 1),
            "min": round(min(samples), 1),
            "max": round(max(samples), 1),
        }
    return out


def bench_cache(text: str) -> dict:
    from backend import scheduler as sched_mod

    sched = sched_mod.Scheduler()
    out = {}

    async def run():
        with tempfile.TemporaryDirectory() as d:
            first, _ = await sched._speak_answer(text, voice="chaowen")
            t0 = time.perf_counter()
            second, _ = await sched._speak_answer(text, voice="chaowen")
            hit_ms = _ms(t0)
            same = bool(first and second and Path(first) == Path(second))
            return hit_ms, same

    hit, same = asyncio.run(run())
    out["cache_hit_ms"] = round(hit, 3)
    out["same_file"] = same
    return out


def bench_anim(reps: int = 2000) -> dict:
    st = char_anim.CharState(name="小鱼", bbox=(0.1, 0.4, 0.2, 0.15),
                             entered_at=0.0, speaking=True)
    t0 = time.perf_counter()
    for i in range(reps):
        char_anim.build_char_commands(st, i * 0.01)
    total = _ms(t0)
    return {"per_call_us": round(total / reps * 1000.0, 2),
            "per_frame_ms": round(total / reps, 4)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="我是小和尚，我在山上挑水呢。")
    ap.add_argument("--reps", type=int, default=5)
    args = ap.parse_args()

    print(f"文本：{args.text}（{len(args.text)} 字）")
    print(f"音色：{tts_cpu.voices()}")
    cold = bench_cold_load()
    print("\n[1] 冷加载 ms：", {k: round(v, 1) for k, v in cold.items()})
    synth = bench_synth(args.text, args.reps)
    print("[2] 稳态合成 ms：")
    for vid, v in synth.items():
        print(f"    {vid}: 中位 {v['median']} / 最快 {v['min']} / 最慢 {v['max']}")
    cache = bench_cache(args.text)
    print("[3] 缓存命中 ms：", cache)
    anim = bench_anim()
    print("[4] 动画指令成本：", anim)
    print("\n结论口径：交互新增成本 ≈ 动画(μs 级) + 合成(仅未命中时)；"
          "冷加载已由启动预热挪出交互路径。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
