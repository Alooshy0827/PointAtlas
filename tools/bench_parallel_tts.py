"""验证中文旁白并行 TTS：顺序（单模型+锁） vs 4 个独立 Piper 实例。

用法：
    python -m tools.bench_parallel_tts --book-id 0d57a51e6575 --workers 4

注意：这是离线基准，不改生产链路；每个线程独立 PiperVoice，避免共享
ONNX 会话/解码器状态。输出只比较墙钟、音频时长与文件有效性。
"""
from __future__ import annotations

import argparse
import json
import queue
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _plan_for(book_id: str) -> dict:
    for p in sorted((ROOT / "data" / "official_fullrun" / "jobs").glob("*.plan.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                            # noqa: BLE001
            continue
        if str(d.get("book_id") or "") == book_id and d.get("shots"):
            return d
    raise SystemExit(f"没有 {book_id} 的 plan.json")


def _tts_engine():
    """优先 PiperVoice（有 json 配置）；官方中文包是 sherpa 格式，用它自己的引擎。"""
    from pathlib import Path as _P
    from backend.agents import tts_cpu
    onnx = tts_cpu._find_onnx(tts_cpu.model_dir())
    if onnx is None:
        raise SystemExit("中文 TTS 模型不存在")
    if _P(str(onnx) + ".json").exists():
        from piper import PiperVoice
        return PiperVoice.load(str(onnx))
    return tts_cpu._build(tts_cpu.model_dir())


def _synth(engine, text: str, out: Path):
    import numpy as np
    import soundfile as sf
    from backend.agents import tts_cpu
    if not hasattr(engine, "generate") and hasattr(engine, "synthesize"):
        from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=1.0 / max(0.5, float(tts_cpu.SPEED)))
        chunks = list(engine.synthesize(text, syn_config=cfg))
        samples = np.concatenate(
            [np.asarray(c.audio_float_array, dtype="float32") for c in chunks]
        ) if chunks else np.zeros(0, dtype="float32")
        rate = int(chunks[0].sample_rate) if chunks else 22050
    else:
        audio = engine.generate(text, sid=0, speed=float(tts_cpu.SPEED))
        samples = np.asarray(audio.samples, dtype="float32")
        rate = int(audio.sample_rate)
    sf.write(str(out), samples, rate)
    return {"file": str(out), "bytes": out.stat().st_size,
            "audio_s": round(len(samples) / max(1, rate), 2)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", default="0d57a51e6575")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="data/reports/parallel_tts_bench.json")
    args = ap.parse_args(argv)

    from backend.agents import speech
    plan = _plan_for(args.book_id)
    texts = [(s["shot_id"], str(s.get("narration") or ""))
             for s in plan["shots"] if str(s.get("narration") or "").strip()]
    if not texts:
        print("[tts] 没有旁白")
        return 2

    with tempfile.TemporaryDirectory(prefix="pointatlas_tts_bench_") as td:
        td = Path(td)
        # 顺序：生产链路（单模型 + 锁）
        t0 = time.perf_counter()
        seq = []
        for sid, text in texts:
            out = td / f"seq_{sid}.wav"
            speech.speak_to_file(text, out, language="zh")
            seq.append({"shot_id": sid, "bytes": out.stat().st_size})
        seq_s = time.perf_counter() - t0

        # 并行：4 个独立 voice，线程各取一个
        t0 = time.perf_counter()
        voices = [_tts_engine() for _ in range(max(1, args.workers))]
        load_s = time.perf_counter() - t0
        pool: queue.Queue = queue.Queue()
        for v in voices:
            pool.put(v)

        def work(item):
            sid, text = item
            v = pool.get()
            try:
                return {"shot_id": sid,
                        **_synth(v, text, td / f"par_{sid}.wav")}
            finally:
                pool.put(v)

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            par = list(ex.map(work, texts))
        synth_s = time.perf_counter() - t0
        par_s = load_s + synth_s

    report = {
        "book_id": args.book_id,
        "shots": len(texts),
        "workers": args.workers,
        "sequential_s": round(seq_s, 2),
        "parallel_load_s": round(load_s, 2),
        "parallel_synth_s": round(synth_s, 2),
        "parallel_total_s": round(par_s, 2),
        "speedup_synth_only": round(seq_s / synth_s, 2) if synth_s else None,
        "speedup_with_load": round(seq_s / par_s, 2) if par_s else None,
        "seq_bytes": sum(x["bytes"] for x in seq),
        "par_bytes": sum(x["bytes"] for x in par),
        "par_audio_s_p50": statistics.median(x["audio_s"] for x in par),
        "all_files_nonempty": all(x["bytes"] > 1024 for x in par),
        "per_shot": par,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_shot"},
                     ensure_ascii=False, indent=2))
    print(f"[tts] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
