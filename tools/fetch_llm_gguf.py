"""从 ModelScope 下载 Qwen2.5-7B-Instruct GGUF（单文件），并导入 Ollama。

Ollama 官方 registry 在本机直连会 EOF；ModelScope 可用，但官方
`Qwen/Qwen2.5-7B-Instruct-GGUF` 是 split GGUF（两个分片），
Ollama 0.40 的 `ollama create` 不认分片，会报
`invalid split GGUF ... has 1 shards, expected 2`。
所以改用 lmstudio-community 的单文件 Q4_K_M（4.68 GB）。

用法：
  python -m tools.fetch_llm_gguf
  python -m tools.fetch_llm_gguf --name qwen25-7b --no-create
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "models" / "llm" / "qwen25-7b"
BASE = ("https://modelscope.cn/models/lmstudio-community/"
        "Qwen2.5-7B-Instruct-GGUF/resolve/master/")
FILE = ("Qwen2.5-7B-Instruct-Q4_K_M.gguf", 4683073952)

MODELFILE = """FROM {path}
TEMPLATE \"\"\"{{{{- if .System }}}}<|im_start|>system
{{{{ .System }}}}<|im_end|>
{{{{ end }}}}<|im_start|>user
{{{{ .Prompt }}}}<|im_end|>
<|im_start|>assistant
\"\"\"
PARAMETER stop "<|im_start|>"
PARAMETER stop "<|im_end|>"
PARAMETER temperature 0.7
"""


def log(msg: str) -> None:
    print(msg, flush=True)


def download(name: str, size: int, retries: int = 5) -> Path:
    dest = DEST / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == size:
        log(f"  已存在：{name}")
        return dest

    for attempt in range(retries):
        have = dest.stat().st_size if dest.exists() else 0
        if have >= size:
            return dest
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with requests.get(BASE + name, headers=headers, stream=True,
                              timeout=60) as r:
                r.raise_for_status()
                mode = "ab" if have else "wb"
                done = have
                last_pct = -1
                t0 = time.time()
                with dest.open(mode) as f:
                    for chunk in r.iter_content(1 << 20):
                        if not chunk:
                            continue
                        f.write(chunk)
                        done += len(chunk)
                        pct = done * 100 // size
                        if pct >= last_pct + 5:
                            last_pct = pct
                            speed = done / max(time.time() - t0, 0.1) / 1e6
                            log(f"  {name} {pct:3d}%  {done / 1e9:.2f}/"
                                f"{size / 1e9:.2f} GB  {speed:.1f} MB/s")
            if dest.stat().st_size == size:
                log(f"  完成：{name}")
                return dest
            log(f"  ! 大小不符（{dest.stat().st_size} != {size}），续传")
        except Exception as exc:  # noqa: BLE001
            log(f"  ! 下载中断（第 {attempt + 1} 次）：{str(exc)[:120]}")
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"下载失败：{name}")


def create_model(name: str, gguf: Path) -> None:
    modelfile = DEST / "Modelfile"
    modelfile.write_text(MODELFILE.format(path=gguf), encoding="utf-8")
    log(f"[ollama] 导入 {name} ...")
    out = subprocess.run(["ollama", "create", name, "-f", str(modelfile)],
                         capture_output=True, text=True)
    if out.returncode != 0:
        log(out.stdout[-500:])
        log(out.stderr[-500:])
        raise RuntimeError("ollama create 失败")
    log(f"[ollama] 已创建 {name}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="下载并导入本地 7B 模型")
    ap.add_argument("--name", default="qwen25-7b", help="Ollama 模型名")
    ap.add_argument("--no-create", action="store_true", help="只下载，不导入")
    args = ap.parse_args(argv)

    log(f"[download] -> {DEST}")
    path = download(*FILE)
    if not args.no_create:
        create_model(args.name, path.resolve())
        log(f"完成。把 OLLAMA_LLM_MODEL={args.name} 写进 .env 即可。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
