"""按保留期清理会话媒体，默认只预览不删除。

儿童录音、页图、回答音频都属于敏感数据，演示/调试结束后应批量清理。

用法：
  python tools/cleanup_media.py                 # 预览 7 天前的文件
  python tools/cleanup_media.py --days 3 --apply
"""
import argparse
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 会话媒体实际落在 data/output/sessions（backend.config.OUTPUT_DIR/sessions）；
# 旧版路径 data/sessions 一并保留，避免历史目录里的录音被漏清。
SESSION_DIRS = (ROOT / "data" / "output" / "sessions", ROOT / "data" / "sessions")
_SUFFIXES = {".wav", ".mp3", ".m4a", ".jpg", ".jpeg", ".png", ".mp4"}


def collect(sessions: Path, days: int) -> list[Path]:
    if not sessions.exists():
        return []
    cutoff = time.time() - days * 86400
    found = []
    for path in sessions.rglob("*"):
        if path.is_file() and path.suffix.lower() in _SUFFIXES:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue  # 扫描期间被别的进程删掉/占用，跳过即可
            if mtime < cutoff:
                found.append(path)
    return sorted(found)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    files = []
    for d in SESSION_DIRS:
        files.extend(collect(d, args.days))
    files = sorted(set(files))
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    cutoff = datetime.now() - timedelta(days=args.days)
    print(f"保留期 {args.days} 天（早于 {cutoff:%Y-%m-%d %H:%M}）："
          f"{len(files)} 个文件，{total / 1024 / 1024:.1f} MB")
    for path in files[:20]:
        print(f"  {path.relative_to(ROOT)}")
    if len(files) > 20:
        print(f"  … 其余 {len(files) - 20} 个")
    if not args.apply:
        print("预览模式，未删除；确认后加 --apply")
        return 0
    deleted = 0
    for path in files:
        try:
            path.unlink(missing_ok=True)
            deleted += 1
        except OSError as exc:
            print(f"  跳过 {path.name}：{exc}")
    print(f"已删除 {deleted} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
