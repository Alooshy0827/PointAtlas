"""为固定演示书《三个和尚》预生成页面动作视频与视频索引。

现场演示不允许等待 70+ 秒出片，所以提前把缓存烧好：
  - 已有视频：只补缺失的视频索引（不重复烧卡）
  - 没有视频：生成视频 + 抽帧 caption

用法：
  python tools/pregen_demo.py                 # 默认两页
  python tools/pregen_demo.py <page_id> ...   # 指定页面
"""
import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.scheduler import Scheduler  # noqa: E402

scheduler = Scheduler()
DEMO_PAGES = ["0804644a4e43034f", "6b734f0f2f0f5b4f"]


async def main(pages: list[str]) -> int:
    failed = 0
    for page_id in pages:
        t0 = time.time()
        try:
            res = await scheduler.page_video(page_id)
        except Exception as exc:  # 单页失败不影响其他页
            print(f"[FAIL] {page_id}: {exc}")
            failed += 1
            continue
        timing = res.get("timing") or {}
        print(f"[OK] {page_id} cached={res.get('cached')} "
              f"video={float(timing.get('video') or 0):.1f}s "
              f"index={float(timing.get('index') or 0):.1f}s "
              f"frames={len(res.get('video_index') or [])} "
              f"total={time.time() - t0:.1f}s")
        print(f"     {res.get('url')}")
        print(f"     prompt: {res.get('prompt')}")
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pages", nargs="*", help="页面 page_id，缺省为演示书两页")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.pages or DEMO_PAGES)))
