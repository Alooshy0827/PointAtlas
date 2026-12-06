"""量 CosyVoice2 放到 GPU 上要吃多少显存（默认走 CPU，所以这是可选开销）。"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def smi():
    out = subprocess.check_output([
        "nvidia-smi", "--query-gpu=memory.used,memory.free",
        "--format=csv,noheader,nounits"]).decode().strip()
    return [int(x) for x in out.split(",")]


before = smi()
print(f"加载前：显存已用 {before[0]} MB / 空闲 {before[1]} MB")

import torch
from backend.agents import tts

t0 = time.perf_counter()
model = tts._lazy_load()
print(f"模型加载 {time.perf_counter()-t0:.1f}s")

alloc = torch.cuda.memory_allocated() / 1048576 if torch.cuda.is_available() else 0
res = torch.cuda.memory_reserved() / 1048576 if torch.cuda.is_available() else 0
after = smi()
print(f"torch 已分配 {alloc:.0f} MB / 已预留 {res:.0f} MB")
print(f"加载后：显存已用 {after[0]} MB（净增 {after[0]-before[0]} MB）/ 空闲 {after[1]} MB")

# 合成一句，看推理峰值
t0 = time.perf_counter()
audio, sr = tts.synthesize("小兔子在草地上跑来跑去")
wall = time.perf_counter() - t0
dur = len(audio) / sr
peak = torch.cuda.max_memory_allocated() / 1048576 if torch.cuda.is_available() else 0
print(f"合成 {len(audio)/sr:.1f}s 音频，耗时 {wall:.2f}s  RTF {wall/dur:.2f}")
print(f"推理峰值显存 {peak:.0f} MB")
