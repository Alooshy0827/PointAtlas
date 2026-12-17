"""量 fp16 是否能把 GPU CosyVoice2 的整段故事合成拉到可用区间。

env 实测：vllm 未安装、vllm/jit/trt 加速文件都不在，唯一可用的提速开关是
fp16=True（纯 torch autocast）。这里直接以 fp16 加载，跑整段 95 字故事，
和已知 fp32 的 23.5s 对比，给 TTS 路线决策一个真数字。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from tools._console import harden_stdio


def main() -> int:
    harden_stdio()
    from backend.agents import tts
    import numpy as np
    import soundfile as sf
    import torch
    from cosyvoice.cli.cosyvoice import CosyVoice2

    story = json.loads(Path("data/diag/content_verify.json").read_text(
        encoding="utf-8"))["content"]["story"]
    print(f"[fp16-probe] 正文 {len(story)} 字")

    t0 = time.perf_counter()
    model = CosyVoice2(tts.MODEL_DIR, fp16=True)
    load_s = round(time.perf_counter() - t0, 1)
    print(f"[fp16-probe] fp16 加载 {load_s}s")

    prompt_text = tts.prompt_text()
    audio_np, _ = sf.read(tts.REF_WAV, dtype="float32")
    prompt_wav = torch.from_numpy(audio_np).unsqueeze(0)

    t = time.perf_counter()
    chunks = []
    for chunk in model.inference_zero_shot(story, prompt_text, prompt_wav):
        chunks.append(chunk["tts_speech"].cpu().numpy())
    ms = round((time.perf_counter() - t) * 1000)
    audio = np.concatenate(chunks, axis=1).squeeze()
    dur = round(len(audio) / tts.SAMPLE_RATE, 2)
    sf.write("data/diag/story_probe_gpu_fp16.wav", audio, tts.SAMPLE_RATE)
    res = {"engine": "gpu_fp16", "load_s": load_s, "ms": ms,
           "audio_s": dur, "rtf": round(ms / 1000 / dur, 2) if dur else None}
    Path("data/diag/story_probe_fp16.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[fp16-probe] " + json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())