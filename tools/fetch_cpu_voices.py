"""下载可以在 CPU 上跑的语音模型（sherpa-onnx 格式，int8 量化）。

用法：
    python tools/fetch_cpu_voices.py            # 下载全部（约 300 MB）
    python tools/fetch_cpu_voices.py tts        # 只下 TTS 声线
    python tools/fetch_cpu_voices.py asr        # 只下 ASR
    python tools/fetch_cpu_voices.py --list     # 看清单

为什么是 CPU：这些模型不占显存，出视频（ComfyUI 占卡）时也能同时配音/听写；
piper int8 的 TTS 在 Ryzen 7950X 上 RTF ≈ 0.15，SenseVoice ONNX 的 ASR 也差不多。

文件名与目录名必须和 backend/agents/tts_cpu.py、asr_cpu.py 里的默认值一致，
改名前先改代码里的 DEFAULT_DIR。
"""

import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TTS_DIR = ROOT / "models" / "tts"
ASR_DIR = ROOT / "models" / "asr"

HF = "https://huggingface.co/{repo}/resolve/main/{file}"

MODELS = {
    "tts-xiao_ya": {
        "kind": "tts",
        "repo": "csukuangfj2/vits-piper-zh_CN-xiao_ya-medium-int8",
        "dest": TTS_DIR / "vits-piper-zh_CN-xiao_ya-medium-int8",
        "files": ["zh_CN-xiao_ya-medium.onnx", "tokens.txt", "lexicon.txt",
                  "date.fst", "number.fst", "phone.fst"],
    },
    "tts-chaowen": {
        "kind": "tts",
        "repo": "csukuangfj2/vits-piper-zh_CN-chaowen-medium-int8",
        "dest": TTS_DIR / "vits-piper-zh_CN-chaowen-medium-int8",
        "files": ["zh_CN-chaowen-medium.onnx", "tokens.txt", "lexicon.txt",
                  "date.fst", "number.fst", "phone.fst"],
    },
    "asr-sensevoice": {
        "kind": "asr",
        "repo": "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
        "dest": ASR_DIR / "sense-voice-onnx",
        "files": ["model.int8.onnx", "tokens.txt"],
    },
}


def fetch_one(name: str, spec: dict) -> int:
    dest = spec["dest"]
    dest.mkdir(parents=True, exist_ok=True)
    got = 0
    for fn in spec["files"]:
        dst = dest / fn
        if dst.exists() and dst.stat().st_size > 0:
            print(f"  [skip] {name}/{fn}")
            got += dst.stat().st_size
            continue
        url = HF.format(repo=spec["repo"], file=fn)
        for attempt in range(3):
            try:
                t0 = time.time()
                with httpx.stream("GET", url, timeout=300, follow_redirects=True) as r:
                    r.raise_for_status()
                    tmp = dst.with_suffix(dst.suffix + ".part")
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                    tmp.replace(dst)
                print(f"  [ok]   {name}/{fn} {dst.stat().st_size/1048576:.1f} MB "
                      f"{time.time()-t0:.1f}s")
                got += dst.stat().st_size
                break
            except Exception as exc:
                print(f"  [retry {attempt+1}] {fn}: {type(exc).__name__} {exc}")
                time.sleep(2)
        else:
            raise SystemExit(f"下载失败：{url}\n（网络不通时先确认代理，或手动放到 {dest}）")
    return got


def main() -> int:
    argv = [a for a in sys.argv[1:] if a]
    if "--list" in argv:
        for name, spec in MODELS.items():
            size = sum(1 for _ in spec["files"])
            print(f"{name:16s} {spec['kind']:3s} {size} 个文件 -> {spec['dest']}")
        return 0
    want = [a for a in argv if not a.startswith("-")] or ["all"]
    total = 0
    for name, spec in MODELS.items():
        if "all" not in want and spec["kind"] not in want and name not in want:
            continue
        print(f"[{name}] {spec['repo']}")
        total += fetch_one(name, spec)
    print(f"共 {total/1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
