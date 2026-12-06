"""测试 A 端到端（仅语音）：常开降噪监听 → 切句 → /api/asr → 打印识别文本。

用法：python -m tools.voice_mic_probe [--secs 12] [--url http://127.0.0.1:8000]
跑的时候请持续说话。不碰投影/手指。确认 说话→ASR→文本 闭环。
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from app import config as C
from app import voice
from app._console import harden_stdio


def main():
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=12.0)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    args = ap.parse_args()
    import requests

    out = Path("data/diag/voice_test")
    lis = voice.AlwaysOnListener(out_dir=out)
    if not lis.available:
        print("[vad] 麦克风不可用")
        return
    print("[cue] 低叮=准备，高叮=开始说话")
    voice.start_cue()
    lis.start()
    print(f"[vad] 监听 {args.secs:.0f}s … 请持续说话")
    wavs = []
    t0 = time.time()
    while time.time() - t0 < args.secs:
        wavs += [c.path for c in lis.drain()]
        time.sleep(0.2)
    wavs += [c.path for c in lis.drain()]
    lis.stop()
    print(f"[vad] 切句 {len(wavs)} 句；送 ASR …")
    ok = 0
    for p in wavs:
        try:
            with open(p, "rb") as f:
                r = requests.post(args.url + "/api/asr",
                                  files={"audio": (p.name, f, "audio/wav")},
                                  timeout=30)
            j = r.json()
            txt = (j.get("text") or "").strip()
            print(f"[asr] {p.name} -> {txt!r}  intent={j.get('intent')}")
            ok += int(bool(txt))
        except Exception as exc:
            print(f"[asr] {p.name} 失败: {exc}")
    print(f"[asr] 识别出文本 {ok}/{len(wavs)} 句（>0 = 语音闭环通）")


if __name__ == "__main__":
    main()