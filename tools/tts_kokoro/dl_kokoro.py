import json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# 用法：python dl_kokoro.py <repo名> <目标目录绝对路径>
# hf-mirror 会限流（HTTP 429）：线程别开太多，遇 429 退避重试 + 断点续传。
REPO = sys.argv[1] if len(sys.argv) > 1 else "csukuangfj/kokoro-int8-multi-lang-v1_1"
DEST = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(
    r"models/tts/kokoro-int8-multi-lang-v1_1")
BASE = "https://hf-mirror.com/" + REPO + "/resolve/main/"
TREE = "https://hf-mirror.com/api/models/" + REPO + "/tree/main?recursive=true"
THREADS = 3

req = urllib.request.Request(TREE, headers={"User-Agent": "dl"})
for attempt in range(8):
    try:
        listing = json.load(urllib.request.urlopen(req, timeout=30))
        break
    except Exception as exc:
        print(f"tree 第{attempt+1}次失败 {exc}，10s 后重试", flush=True)
        time.sleep(10)
else:
    sys.exit("tree 拿不到，退出")

files = [(f["path"], f.get("size", 0) or 0)
         for f in listing if f.get("type") == "file"]
print(f"共 {len(files)} 个文件 / {sum(s for _, s in files)/1024/1024:.0f} MB", flush=True)


def dl(item):
    path, size = item
    dest = DEST / path
    if dest.is_file() and dest.stat().st_size == size > 0:
        return path, "skip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    done = tmp.stat().st_size if tmp.is_file() else 0
    for attempt in range(12):
        try:
            r = urllib.request.Request(
                BASE + path, headers={"User-Agent": "dl",
                                      "Range": f"bytes={done}-"})
            with urllib.request.urlopen(r, timeout=600) as src:
                if src.status not in (200, 206):
                    raise OSError(f"HTTP {src.status}")
                with open(tmp, "ab") as dst:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        dst.write(chunk)
            if dest.is_file() and dest.stat().st_size == size > 0 \
                    and tmp.stat().st_size != size:
                tmp.unlink(missing_ok=True)      # skip 分支误判，重下
                done = 0
                continue
            os.replace(tmp, dest)
            return path, f"{dest.stat().st_size/1024/1024:.1f}MB"
        except Exception as exc:
            msg = str(exc)
            wait = 20 if "429" in msg else 6
            done = tmp.stat().st_size if tmp.is_file() else 0
            print(f"  {path}: {msg[:60]}（已有 {done/1024/1024:.0f}MB，"
                  f"{wait}s 后重试 {attempt+1}/12）", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"{path} 重试耗尽")


ok = fail = 0
errs = []
with ThreadPoolExecutor(THREADS) as ex:
    futs = {ex.submit(dl, it): it for it in files}
    for fu in as_completed(futs):
        try:
            path, msg = fu.result()
        except Exception as exc:
            fail += 1
            errs.append(str(futs[fu][0]) + " " + str(exc)[:80])
            continue
        ok += 1
        print(f"  {path} [{msg}]", flush=True)
for e in errs:
    print("ERR", e)
print(f"完成 {ok} 失败 {fail}")
sys.exit(1 if fail else 0)
