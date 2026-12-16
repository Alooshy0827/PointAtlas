"""Install the optional browser segmentation assets, or verify an offline copy."""
import argparse
from hashlib import file_digest, sha256
from pathlib import Path

import httpx


ASSETS = Path(__file__).resolve().parents[1] / "frontend" / "assets"
ORT = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0-dev.20250409-89f8206ba4/dist/"
MODEL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"
# Keep these paths aligned with frontend/assets/marquee-worker.js.
FILES = {
    "models/u2netp/u2netp.onnx": (
        MODEL, 4574861, "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"),
    "vendor/marquee/ort.bundle.min.mjs": (
        ORT + "ort.bundle.min.mjs", 398170, "96e80b413dda387fbcefbd2bb0015f6708323767cc0dd5383260106582e77781"),
    "vendor/marquee/ort/ort-wasm-simd-threaded.jsep.mjs": (
        ORT + "ort-wasm-simd-threaded.jsep.mjs", 44484, "08fb86ec433c78bfb032c5d84a68b8e8e5a8d81268fa39e24314179a5767a5b9"),
    "vendor/marquee/ort/ort-wasm-simd-threaded.jsep.wasm": (
        ORT + "ort-wasm-simd-threaded.jsep.wasm", 21596019, "c46655e8a94afc45338d4cb2b840475f88e5012d524509916e505079c00bfa39"),
}


def verified(path, size, digest):
    try:
        if path.is_file() and path.stat().st_size == size:
            with path.open("rb") as stream:
                return file_digest(stream, "sha256").hexdigest() == digest
    except OSError:
        pass
    return False


def missing_assets(root):
    return [name for name, (_, size, digest) in FILES.items() if not verified(root / name, size, digest)]


def install(root, name):
    url, size, digest = FILES[name]
    target = root / name
    if not target.resolve().is_relative_to(root.resolve()) or target.exists():
        raise ValueError("目标路径异常或文件与固定版本不符，请先核对并备份已有文件")
    data = bytearray()
    with httpx.stream("GET", url, timeout=60, follow_redirects=True) as response:
        response.raise_for_status()
        for block in response.iter_bytes(64 * 1024):
            if len(data) + len(block) > size:
                raise ValueError("下载大小与清单不符")
            data.extend(block)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError("文件校验失败")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as output:
        output.write(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description="安装并核对可选的浏览器抠图模型与运行库")
    parser.add_argument("--check", action="store_true", help="仅离线核对文件及 SHA-256")
    args = parser.parse_args(argv)
    missing = missing_assets(ASSETS)
    if args.check and missing:
        print("缺失或校验失败，抠图将降级为区域聚焦：" + "、".join(missing))
        return 1
    for name in missing:
        try:
            install(ASSETS, name)
        except (httpx.HTTPError, ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            print(f"无法安装 {name}（{message}）")
            return 1
    print("抠图模型与运行库 SHA-256 校验通过。安装后请启动或重启探索服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
