"""下载 Qwen3-VL-4B-Instruct 到 models/（走 ModelScope，国内直连）。

用法：
    python tools/fetch_vlm.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MODEL_ID = "Qwen/Qwen3-VL-4B-Instruct"
TARGET = ROOT / "models" / "Qwen3-VL-4B-Instruct"


def main() -> int:
    from modelscope import snapshot_download

    TARGET.mkdir(parents=True, exist_ok=True)
    print(f"下载 {MODEL_ID} → {TARGET}")
    t0 = time.perf_counter()
    path = snapshot_download(MODEL_ID, local_dir=str(TARGET))
    dt = time.perf_counter() - t0

    total = sum(f.stat().st_size for f in TARGET.rglob("*") if f.is_file())
    print(f"完成 {dt/60:.1f} min，{total/2**30:.2f} GB → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
