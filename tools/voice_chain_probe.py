"""语音链路真机自检：TTS → ASR → 意图，走的是 app 正在用的同一个后端。

不碰麦克风：先用后端 CPU-TTS 合成一句话存成 wav，再把这段 wav 喂回
后端 CPU-ASR，看识别文本能否还原，最后跑投影端的 intent.decide 看会
触发什么动作。这样能在没有真人说话时，先证明"孩子开口 → 系统回应"
这条链路在当前设备上真的通。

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

from app._console import harden_stdio
from app import intent
from app.state import State

PHRASES = [
    ("你好", State.S0),
    ("慢一点", State.S0),
    ("大声一点", State.S0),
    ("下一页", State.S0),
    ("教我认字", State.S0),
    ("为什么小猪在哭", State.S0),
]


def main(argv=None) -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="data/diag/voice_chain.json")
    args = ap.parse_args(argv)
    base = args.backend.rstrip("/")

    rows = []
    for text, st in PHRASES:
        row = {"said": text, "state": st.value}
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

        dec = intent.decide(heard, st)
        row["intent"] = dec.intent.value
        row["allowed"] = dec.allowed
        row["reply"] = dec.reply
        row["fallback_qa"] = dec.fallback_qa
        rows.append(row)
        print(f"[chain] {text!r} → 听到 {heard!r} → {dec.intent.value} "
              f"allowed={dec.allowed} reply={dec.reply!r} "
              f"(tts {row.get('tts_ms')}ms / asr {row.get('asr_ms')}ms)")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in rows if r.get("heard") and "intent" in r)
    print(f"\n[voice-chain] {ok}/{len(rows)} 条完成 TTS→ASR→意图闭环；明细 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())