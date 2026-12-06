"""打包可审查源码：排除模型权重、运行数据与虚拟环境。

用法：
  python tools/package_source.py
产物：
  dist/PointAtlas_src_<日期>.zip
  dist/SHA256SUMS.txt
"""
import hashlib
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"

INCLUDE = [
    "app", "backend", "tools", "tests", "docs", "frontend", "assets",
    "README.md", "README_REVIEW.md", "FIX_REPORT.md",
    "SECOND_FIX_REPORT.md",
    "HANDOVER.md", "AGENTS.md",
    "requirements.txt", ".env.example", ".gitignore", "calib.json",
    "run_web.py", "run_camera.py", "run_pattern.py", "run_pinyin.py",
]
EXCLUDE_DIRS = {"__pycache__", ".venv", "data", "models", "dist", ".git"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log", ".mp4", ".wav", ".jpg", ".png"}


def iter_files(root: Path):
    for item in INCLUDE:
        path = root / item
        if not path.exists():
            continue
        if path.is_file():
            yield path
            continue
        for child in path.rglob("*"):
            if not child.is_file():
                continue
            if any(part in EXCLUDE_DIRS for part in child.parts):
                continue
            # frontend/assets 是界面素材（几百 KB），assets/voice 是固定话术
            # 语音包（构建期生成、必须随源码分发），都不是 data/output 的生成图。
            rel = child.relative_to(root)
            in_front_assets = rel.parts[:2] == ("frontend", "assets")
            in_voice_assets = rel.parts[:2] == ("assets", "voice")
            if (child.suffix.lower() in EXCLUDE_SUFFIXES
                    and not in_front_assets and not in_voice_assets):
                continue
            yield child


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DIST.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    out = DIST / f"PointAtlas_src_{stamp}.zip"
    files = sorted(iter_files(ROOT))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, path.relative_to(ROOT).as_posix())

    lines = [f"{sha256_file(p)}  {p.relative_to(ROOT).as_posix()}"
             for p in files]
    sums = DIST / "SHA256SUMS.txt"
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"源码包：{out}（{len(files)} 个文件，{size_mb:.1f} MB）")
    print(f"校验单：{sums}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
