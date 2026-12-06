"""离线安装器：绕过 pip 的索引访问问题。

用法：
    python tools/fetch_wheel.py pygame-ce
    python tools/fetch_wheel.py pygame-ce onnxruntime

原理：pip 在本机无法访问索引（但 Python 自身的网络是通的），
所以先用 urllib 从清华源下载与当前解释器 ABI 匹配的 wheel，
再用 `pip install --no-index --find-links wheels` 本地安装。
"""

import os
import re
import sys
import subprocess
import urllib.request
from urllib.parse import urljoin

INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHEEL_DIR = os.path.join(ROOT, "wheels")

TAG = f"cp{sys.version_info.major}{sys.version_info.minor}"
PLAT = "win_amd64" if sys.platform == "win32" else "manylinux2014_x86_64"


def candidates(pkg):
    url = INDEX + pkg.replace("_", "-") + "/"
    html = urllib.request.urlopen(url, timeout=30).read().decode("utf-8", "ignore")
    hrefs = re.findall(r'href="([^"]+)"', html)
    out = []
    for h in hrefs:
        name = h.split("#")[0].split("/")[-1]
        if not name.endswith(".whl"):
            continue
        if TAG in name and (PLAT in name or "py3-none-any" in name):
            out.append((name, urljoin(url, h)))
    return out


def version_key(name):
    m = re.search(r"-(\d+\.\d+(?:\.\d+)?)-", name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def fetch(pkg):
    try:
        cands = candidates(pkg)
    except Exception as e:
        print(f"[{pkg}] 索引访问失败: {e}")
        return None
    if not cands:
        print(f"[{pkg}] 没有匹配 {TAG}/{PLAT} 的 wheel")
        return None
    name, url = max(cands, key=lambda kv: version_key(kv[0]))
    os.makedirs(WHEEL_DIR, exist_ok=True)
    dst = os.path.join(WHEEL_DIR, name)
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        print(f"[{pkg}] 已存在 {name}")
        return dst
    print(f"[{pkg}] 下载 {name}")
    urllib.request.urlretrieve(url, dst)
    print(f"[{pkg}] -> {dst} ({os.path.getsize(dst)} bytes)")
    return dst


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    got = []
    for pkg in sys.argv[1:]:
        p = fetch(pkg)
        if p:
            got.append(os.path.basename(p))
    if not got:
        print("没有可安装的 wheel")
        return 1
    cmd = [sys.executable, "-m", "pip", "install", "--no-index",
           "--find-links", WHEEL_DIR] + got
    print("\n>>", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
