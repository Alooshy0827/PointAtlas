"""fp32 权重补齐：前端文件从 int8 目录复制（两仓库完全相同），
只下载 model.onnx（hf-mirror 限流的是 tree API，resolve 直连正常）。"""
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path

INT8 = Path(r"models/tts/kokoro-int8-multi-lang-v1_1")
FP32 = Path(r"models/tts/kokoro-multi-lang-v1_1")
URL = "https://hf-mirror.com/csukuangfj/kokoro-multi-lang-v1_1/resolve/main/model.onnx"
TOTAL = 325_600_000          # ~310.5 MB，拿不准就用 Content-Range 校准

FP32.mkdir(parents=True, exist_ok=True)
# 1) 前端文件复制（模型无关）
copied = 0
for item in INT8.iterdir():
    if item.name == "model.int8.onnx":
        continue
    dst = FP32 / item.name
    if item.is_file():
        if not dst.exists():
            shutil.copyfile(item, dst)
            copied += 1
    elif item.is_dir():
        if dst.exists():
            continue
        shutil.copytree(item, dst)
        copied += 1
print(f"前端文件复制完成（{copied} 项）", flush=True)

# 2) model.onnx 断点续传（单线程，限流友好）
tmp = FP32 / "model.onnx.part"
done = tmp.stat().st_size if tmp.is_file() else 0
print(f"model.onnx 已有 {done/1024/1024:.0f} MB，继续下载", flush=True)
t0 = time.time()
while done < TOTAL:
    try:
        r = urllib.request.Request(
            URL, headers={"User-Agent": "dl", "Range": f"bytes={done}-"})
        with urllib.request.urlopen(r, timeout=600) as src:
            with open(tmp, "ab") as dst:
                while True:
                    chunk = src.read(1 << 22)   # 4 MB
                    if not chunk:
                        break
                    dst.write(chunk)
                    done += len(chunk)
                    spd = done / max(1e-6, time.time() - t0) / 1024
                    if done % (16 << 20) < (1 << 22):
                        print(f"  {done/1024/1024:.0f} MB（{spd:.0f} KB/s）",
                              flush=True)
    except Exception as exc:
        wait = 25 if "429" in str(exc) else 8
        print(f"  {str(exc)[:60]}（已有 {done/1024/1024:.0f}MB，{wait}s 重试）",
              flush=True)
        time.sleep(wait)
os.replace(tmp, FP32 / "model.onnx")
print(f"model.onnx 完成：{(FP32 / 'model.onnx').stat().st_size/1024/1024:.1f} MB")
