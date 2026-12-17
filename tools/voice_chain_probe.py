"""本地语音服务自检，合成短句并通过 ASR 还原文本。

用法：
  python -m tools.voice_chain_probe [--backend http://127.0.0.1:8000]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

from tools._console import harden_stdio

PHRASES = ["你好", "慢一点", "大声一点", "下一页", "教我认字", "为什么小猪在哭"]


def main(argv=None) -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="data/diag/voice_chain.json")
    args = ap.parse_args(argv)
    base = args.backend.rstrip("/")

    rows = []
    for text in PHRASES:
        row = {"said": text}
        t0 = time.perf_counter()
        try:
            r = requests.post(f"{base}/api/tts", data={"text": text}, timeout=60)
            r.raise_for_status()
            wav = r.json().get("audio_path")
            row["tts_ms"] = round((time.perf_counter() - t0) * 1000)
            row["wav"] = wav
        except Exception as exc:
            row["tts_error"] = str(exc)
            rows.append(row)
            print(f"[tts] ✗ {text!r}: {exc}")
            continue

        t1 = time.perf_counter()
        try:
            with open(wav, "rb") as fh:
                r2 = requests.post(f"{base}/api/asr",
                                   files={"audio": (Path(wav).name, fh, "audio/wav")},
                                   timeout=60)
            r2.raise_for_status()
            asr = r2.json()
            heard = asr.get("text") or asr.get("transcript") or ""
            row["asr_ms"] = round((time.perf_counter() - t1) * 1000)
            row["heard"] = heard
        except Exception as exc:
            row["asr_error"] = str(exc)
            rows.append(row)
            print(f"[asr] ✗ {text!r}: {exc}")
            continue

        rows.append(row)
        print(f"[chain] {text!r} → 听到 {heard!r} "
              f"(tts {row.get('tts_ms')}ms / asr {row.get('asr_ms')}ms)")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in rows if r.get("heard"))
    print(f"\n[voice-chain] {ok}/{len(rows)} 条完成 TTS→ASR 回环；明细 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())