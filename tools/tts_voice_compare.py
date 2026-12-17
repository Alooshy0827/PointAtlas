"""对比三个本地 CPU 音色在整段故事上的延迟，并各出一条 wav 供试听。

GPU CosyVoice2 即便 fp16 也要 18.6s/段（vllm 不可用），所以表现力只能在
CPU 音色里找。models/tts 下已有 melo-tts-zh_en（通常比 piper 自然）与两个
piper 音色。这里量延迟 + 出样音，给"换哪个 CPU 音色"一个可听可选的依据。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from tools._console import harden_stdio


def main() -> int:
    harden_stdio()
    import numpy as np
    import sherpa_onnx
    import soundfile as sf
    from backend.config import MODELS_DIR

    story = json.loads(Path("data/diag/content_verify.json").read_text(
        encoding="utf-8"))["content"]["story"]
    print(f"[voice-cmp] 正文 {len(story)} 字")
    voices = ["vits-melo-tts-zh_en",
              "vits-piper-zh_CN-chaowen-medium-int8",
              "vits-piper-zh_CN-xiao_ya-medium-int8"]
    out = {}
    for name in voices:
        d = MODELS_DIR / "tts" / name
        onnx = sorted(d.glob("*.onnx"),
                      key=lambda p: ("int8" not in p.name, p.name))[0]
        rules = [str(d / f) for f in ("date.fst", "number.fst", "phone.fst")
                 if (d / f).exists()]
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(onnx), lexicon=str(d / "lexicon.txt"),
                    tokens=str(d / "tokens.txt")),
                num_threads=4, provider="cpu"),
            rule_fsts=",".join(rules), max_num_sentences=1)
        t = time.perf_counter()
        tts = sherpa_onnx.OfflineTts(cfg)
        load_s = round(time.perf_counter() - t, 2)
        t = time.perf_counter()
        audio = tts.generate(story, sid=0, speed=1.0)
        ms = round((time.perf_counter() - t) * 1000)
        samples = np.asarray(audio.samples, dtype="float32")
        dur = round(len(samples) / audio.sample_rate, 2)
        path = f"data/diag/voice_cmp_{name}.wav"
        sf.write(path, samples, audio.sample_rate)
        out[name] = {"load_s": load_s, "ms": ms, "audio_s": dur,
                     "rtf": round(ms / 1000 / dur, 2) if dur else None,
                     "sr": audio.sample_rate, "path": path}
        print(f"  {name}: {json.dumps(out[name], ensure_ascii=False)}")
    Path("data/diag/voice_cmp.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[voice-cmp] 明细 data/diag/voice_cmp.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())