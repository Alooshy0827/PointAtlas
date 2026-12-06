"""语音链路延迟实测（离线可跑，不需要 ComfyUI）。

用法：
    python tools/bench_latency.py            # 含 GPU 对照（要 4.5 GB 显存，约 1 分钟）
    python tools/bench_latency.py --no-gpu   # 只测 CPU 引擎（几秒）
    python tools/bench_latency.py --runs 5   # 每项多测几次取中位数

测什么：
    1. CPU TTS（piper int8）：加载时间 + 短/中/长句延迟与 RTF
    2. GPU TTS（CosyVoice2）：同上，用来对照「换到 CPU 值不值」
    3. CPU ASR（SenseVoice ONNX）：加载 + 3 s 语音的识别延迟与 RTF
    4. GPU ASR（FunASR）：同上（可 --no-gpu 跳过）
    5. 视频渲染期间（ComfyUI 持有 GPU 租约）：问答还能不能秒回

结果同时写到 data/logs/latency_<时间戳>.json，方便前后对比。
"""

import argparse
import json
import statistics
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import resource                      # noqa: E402
from backend.agents import asr_cpu, speech, tts_cpu  # noqa: E402

TEXTS = {
    "短句(6字)": "这是小兔子。",
    "中句(22字)": "小兔子在草地上蹦蹦跳跳，它想去河边找小鱼玩。",
    "长句(43字)": "太阳暖洋洋地照在草地上，把兔子的耳朵照得红红的，"
                 "我们一起数一数，这里一共有几只小兔子呀？",
}
OUT_DIR = ROOT / "data" / "output"
LOG_DIR = ROOT / "data" / "logs"


def timeit(fn, runs=3):
    """跑 runs 次取中位数，返回 (中位数, 全部样本)。"""
    costs = []
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        costs.append(time.perf_counter() - t0)
    return statistics.median(costs), costs, out


def bench_tts(engine: str, runs: int) -> dict:
    out = OUT_DIR / f"_bench_{engine}.wav"
    t0 = time.perf_counter()
    if engine == "cpu":
        tts_cpu.load()
    else:
        from backend.agents import tts
        tts._lazy_load()
    load = time.perf_counter() - t0

    items = {}
    for label, text in TEXTS.items():
        median, samples, _ = timeit(
            lambda t=text: tts_cpu.synthesize_to_file(t, out) if engine == "cpu"
            else _gpu_tts(t, out), runs)
        import soundfile as sf
        dur = sf.info(str(out)).duration
        items[label] = {
            "chars": len(text),
            "latency_s": round(median, 3),
            "audio_s": round(dur, 2),
            "rtf": round(median / dur, 3) if dur else None,
            "samples": [round(s, 3) for s in samples],
        }
    return {"engine": engine, "load_s": round(load, 2),
            "sample_rate": tts_cpu.info()["sample_rate"] if engine == "cpu" else 24000,
            "items": items}


def _gpu_tts(text: str, out: Path):
    from backend.agents import tts
    with resource.gpu_lease("torch"):
        return tts.synthesize_to_file(text, out)


def bench_asr(engine: str, wav: Path, audio_s: float, runs: int) -> dict:
    t0 = time.perf_counter()
    if engine == "cpu":
        asr_cpu.load()
    else:
        from backend.agents import asr
        asr._lazy_load()
    load = time.perf_counter() - t0

    def run():
        if engine == "cpu":
            return asr_cpu.transcribe_text(wav)
        from backend.agents import asr
        with resource.gpu_lease("torch"):
            return asr.transcribe_text(wav)

    median, samples, text = timeit(run, runs)
    return {"engine": engine, "load_s": round(load, 2),
            "audio_s": round(audio_s, 2),
            "latency_s": round(median, 3),
            "rtf": round(median / audio_s, 3) if audio_s else None,
            "text": text, "samples": [round(s, 3) for s in samples]}


def bench_during_video(runs: int) -> dict:
    """模拟「ComfyUI 正在出视频」：另一个线程攥着 comfy 租约。"""
    started, release = threading.Event(), threading.Event()

    def hold():
        with resource.gpu_lease("comfy", timeout=10):
            started.set()
            release.wait(60)

    t = threading.Thread(target=hold, daemon=True)
    t.start()
    started.wait(10)
    try:
        out = OUT_DIR / "_bench_busy.wav"
        cpu_tts, _, _ = timeit(
            lambda: tts_cpu.synthesize_to_file(TEXTS["短句(6字)"], out), runs)
        cpu_asr, _, _ = timeit(lambda: asr_cpu.transcribe_text(out), runs)
        # 强制走 GPU：应被租约挡住，等 RESOURCE_INTERACTIVE_WAIT_S 后回退 CPU
        wait_s = resource.INTERACTIVE_WAIT_S
        t0 = time.perf_counter()
        path, used = speech.speak_to_file(TEXTS["短句(6字)"],
                                          OUT_DIR / "_bench_busy2.wav", engine="gpu")
        forced = {"fallback_engine": used,
                  "latency_s": round(time.perf_counter() - t0, 2),
                  "waited_s": wait_s}
    finally:
        release.set()
        t.join(5)
    return {"cpu_tts_s": round(cpu_tts, 3), "cpu_asr_s": round(cpu_asr, 3),
            "forced_gpu": forced}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-gpu", action="store_true", help="跳过 GPU 对照")
    ap.add_argument("--runs", type=int, default=3, help="每项测量次数（取中位数）")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    mem = resource.snapshot()
    report = {"when": datetime.now().isoformat(timespec="seconds"),
              "runs": args.runs,
              "hardware": {"vram": mem.get("vram"), "ram": mem.get("ram"),
                           "cpu_threads": __import__("os").cpu_count()},
              "results": {}}

    if not tts_cpu.available():
        print("CPU TTS 权重缺失，先跑：python tools/fetch_cpu_voices.py")
        return 1

    print(f"== 1. CPU TTS（{tts_cpu.info()['model']}）")
    cpu_tts = bench_tts("cpu", args.runs)
    report["results"]["tts_cpu"] = cpu_tts
    print(f"   加载 {cpu_tts['load_s']} s")
    for label, it in cpu_tts["items"].items():
        print(f"   {label:10s} {it['latency_s']:.2f} s  "
              f"音频 {it['audio_s']:.2f} s  RTF {it['rtf']}")

    have_gpu = not args.no_gpu
    if have_gpu:
        try:
            print("== 2. GPU TTS（CosyVoice2，对照）")
            gpu_tts = bench_tts("gpu", args.runs)
            report["results"]["tts_gpu"] = gpu_tts
            print(f"   加载 {gpu_tts['load_s']} s")
            for label, it in gpu_tts["items"].items():
                print(f"   {label:10s} {it['latency_s']:.2f} s  "
                      f"音频 {it['audio_s']:.2f} s  RTF {it['rtf']}")
        except Exception as exc:
            print(f"   GPU TTS 跳过：{type(exc).__name__} {exc}")

    # 用 CPU TTS 造一段 3 s 左右的语音喂给 ASR（顺带验证两端音质可辨识）
    probe = OUT_DIR / "_bench_probe.wav"
    tts_cpu.synthesize_to_file(TEXTS["中句(22字)"], probe)
    import soundfile as sf
    probe_s = sf.info(str(probe)).duration

    if asr_cpu.available():
        print("== 3. CPU ASR（SenseVoice ONNX）")
        cpu_asr = bench_asr("cpu", probe, probe_s, args.runs)
        report["results"]["asr_cpu"] = cpu_asr
        print(f"   加载 {cpu_asr['load_s']} s  {probe_s:.1f} s 音频 -> "
              f"{cpu_asr['latency_s']:.2f} s  RTF {cpu_asr['rtf']}")
        print(f"   识别：{cpu_asr['text']}")
    else:
        print("== 3. CPU ASR 权重缺失，跳过（python tools/fetch_cpu_voices.py asr）")

    if have_gpu and asr_cpu.available():
        try:
            print("== 4. GPU ASR（FunASR，对照）")
            gpu_asr = bench_asr("gpu", probe, probe_s, max(1, args.runs - 1))
            report["results"]["asr_gpu"] = gpu_asr
            print(f"   加载 {gpu_asr['load_s']} s  {probe_s:.1f} s 音频 -> "
                  f"{gpu_asr['latency_s']:.2f} s  RTF {gpu_asr['rtf']}")
            print(f"   识别：{gpu_asr['text']}")
        except Exception as exc:
            print(f"   GPU ASR 跳过：{type(exc).__name__} {exc}")

    if asr_cpu.available():
        print("== 5. 视频渲染期间（ComfyUI 持有 GPU 租约）问答")
        busy = bench_during_video(args.runs)
        report["results"]["during_video"] = busy
        print(f"   CPU TTS {busy['cpu_tts_s']:.2f} s   "
              f"CPU ASR {busy['cpu_asr_s']:.2f} s")
        fg = busy["forced_gpu"]
        print(f"   强制 GPU TTS -> 实际用 {fg['fallback_engine']}，"
              f"总 {fg['latency_s']:.2f} s（其中排队 {fg['waited_s']} s 后回退）")

    path = LOG_DIR / f"latency_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
