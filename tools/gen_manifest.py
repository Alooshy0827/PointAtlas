"""演示缓存清单：逐页列出视频/配音/索引帧/工作流，并计算 SHA256。

用法：
  python tools/gen_manifest.py
  python tools/gen_manifest.py --require 0804644a4e43034f,6b734f0f2f0f5b4f

缺页会以退出码 1 结束，适合在拍演示视频前做一次自检。
输出：data/reports/cache_manifest.json
"""
import argparse
import hashlib
import json
# 旧版本 Python 没有 datetime.UTC 时也能跑
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "data" / "output"
DEFAULT_OUT = ROOT / "data" / "reports" / "cache_manifest.json"

_SUFFIXES = (".mp4", ".wav", ".jpg", ".json")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def page_id_of(name: str) -> str:
    """从输出文件名还原 page_id：xxx_video.mp4 / xxx_vf_0.jpg / xxx.wav。"""
    for marker in ("_video", "_vf_", "_comfy_workflow"):
        if marker in name:
            return name.split(marker, 1)[0]
    return Path(name).stem


def kind_of(name: str) -> str:
    if name.endswith("_video.mp4"):
        return "video"
    if name.endswith("_comfy_workflow.json"):
        return "workflow"
    if "_vf_" in name:
        return "frame"
    if name.endswith(".wav"):
        return "audio"
    return "other"


def build_manifest(directory: Path) -> dict:
    pages: dict[str, list[dict]] = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in _SUFFIXES:
            continue
        if path.name.startswith("_"):
            continue
        pid = page_id_of(path.name)
        pages.setdefault(pid, []).append({
            "kind": kind_of(path.name),
            "file": path.name,
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "directory": str(directory),
        "pages": pages,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=str(DEFAULT_DIR))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--require", default="",
                        help="逗号分隔的 page_id，缺视频即失败")
    args = parser.parse_args()

    manifest = build_manifest(Path(args.dir))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    missing = []
    for pid in [p for p in args.require.split(",") if p.strip()]:
        pid = pid.strip()
        kinds = {item["kind"] for item in manifest["pages"].get(pid, [])}
        has_video = "video" in kinds
        has_frames = "frame" in kinds
        print(f"{pid}: video={'✓' if has_video else '✗'} "
              f"frames={'✓' if has_frames else '✗'} "
              f"audio={'✓' if 'audio' in kinds else '✗'}")
        if not has_video:
            missing.append(pid)

    print(f"共 {len(manifest['pages'])} 页，清单写入 {out}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
