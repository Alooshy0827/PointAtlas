"""量一条真实故事正文（~97 字）在 CPU piper / GPU CosyVoice2 的合成耗时与音频时长。

content_verify 量的是 20 字短句；故事正文长得多，GPU 的 rtf≈1.1 意味着
合成耗时≈音频时长，必须实测整段，不能拿短句外推。给"故事走 GPU"的决策一个真数字。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from tools._console import harden_stdio


def main() -> int:
    harden_stdio()
    from backend.agents import speech

    story = json.loads(Path("data/diag/content_verify.json").read_text(
        encoding="utf-8"))["content"]["story"]
    print(f"[story-probe] 正文 {len(story)} 字：{story}")
    out = {}
    for engine in ("cpu", "gpu"):
        path = f"data/diag/story_probe_{engine}.wav"
        t = time.perf_counter()
        try:
            p, used = speech.speak_to_file(story, path, engine=engine)
            ms = round((time.perf_counter() - t) * 1000)
            import soundfile as sf
            info = sf.info(p)
            dur = round(info.frames / info.samplerate, 2)
            out[engine] = {"ms": ms, "used": used, "audio_s": dur,
                           "rtf": round(ms / 1000 / dur, 2) if dur else None}
            print(f"  {engine}（{used}）合成 {ms}ms，音频 {dur}s，"
                  f"rtf={out[engine]['rtf']}")
        except Exception as exc:
            out[engine] = {"error": str(exc)[:200]}
            print(f"  {engine} ✗ {exc}")
    Path("data/diag/story_probe.json").write_text(
        json.dumps({"story_chars": len(story), "tts": out},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("[story-probe] 明细 data/diag/story_probe.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())