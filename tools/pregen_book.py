"""整本预生成：把一本书所有页的动画一次排完，让阅读时全程零等待。

为什么必须这么做
----------------
单页实测 200~270 s（512×640 / 81 帧 / 6 步蒸馏 LoRA），而孩子一页停留 20~60 s。
**在线边读边算永远追不上**——这不是调参能解决的，是 14B 模型在 16 GB 卡上分块交换
（单步 ~32 s）的硬件下限。

唯一现实的做法是"导入时算、阅读时放"：一本书 10 页约 35~45 分钟，放在导入后、
睡前、或任何不占人的时段跑完，孩子翻开时每页都是瞬间命中缓存。

用法
----
    python -m tools.pregen_book --all                # 所有缓存页（按书 + 页序）
    python -m tools.pregen_book --book <book_id>     # 指定一本书
    python -m tools.pregen_book --page <page_id>     # 指定单页
    python -m tools.pregen_book --all --dry-run      # 只列计划，不烧卡
    python -m tools.pregen_book --all --force        # 连已判不合格的页也重试

已就绪的页直接跳过；已判"做不出合格动效"（`_motion_qa.json` ok=false）的页也跳过，
除非 --force——重试一张注定失败的页要白烧 4 分钟显卡。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _all_pages(book: str | None) -> list[dict]:
    from backend.config import CACHE_DIR

    out = []
    for p in Path(CACHE_DIR).glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict):        # 目录里混着非页面档案的 json
            continue
        bid = d.get("book_id") or ""
        # `misc:` 是调试/测试遗留页（正文是 OCR 噪声，如"第10章场景的描述和渲染"），
        # 真实绘本页不会带这个前缀。不过滤的话一本"书"能列出 40 多页，白烧三小时。
        if bid.startswith("misc:"):
            continue
        img = d.get("image_path") or ""
        if not img or not Path(img).exists():
            continue
        pid = d.get("page_id") or p.stem
        if not pid:
            continue
        if book and d.get("book_id") != book:
            continue
        out.append({"page_id": pid, "book_id": d.get("book_id") or "",
                    "page_index": int(d.get("page_index", 0) or 0),
                    "text": (d.get("text") or "")[:24]})
    out.sort(key=lambda r: (r["book_id"], r["page_index"], r["page_id"]))
    return out


def _state(pid: str) -> str:
    from backend.agents import video_prefetch
    return video_prefetch.status(pid)


def _recheck_legacy(pid: str) -> str:
    """给"门禁上线前生成的旧视频"补一次质检。

    `status()` 只判断文件存在且可播，所以判断不了旧产物的画面质量。这四页
    sangeshang 的视频是用 268×331 缩略图放大的，drift 大概率超标。补测一次：
    合格的留用，不合格的挪进 _rejected 并返回 idle，让它进入待生成队列。
    """
    from backend.agents import video_qa
    from backend.config import OUTPUT_DIR

    vid = Path(OUTPUT_DIR) / f"{pid}_video.mp4"
    if not vid.exists() or video_qa.load_verdict(Path(OUTPUT_DIR), pid) is not None:
        return _state(pid)
    qa = video_qa.check(vid)
    video_qa.save_verdict(Path(OUTPUT_DIR), pid, qa, {"legacy": True})
    if qa.get("ok", True):
        print(f"   [qa] {pid} 旧视频复检通过 drift={qa.get('drift')}")
        return "ready"
    rej = Path(OUTPUT_DIR) / "_rejected"
    rej.mkdir(parents=True, exist_ok=True)
    try:
        vid.replace(rej / vid.name)
    except Exception:
        vid.unlink(missing_ok=True)
    print(f"   [qa] {pid} 旧视频不合格 drift={qa.get('drift')}，已移出并排入重生成")
    return "idle"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="")
    ap.add_argument("--page", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="连已判不合格的页也重试")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.page:
        pages = [{"page_id": args.page, "book_id": "", "page_index": 0, "text": ""}]
    else:
        pages = _all_pages(args.book or None)
    if not pages:
        print("[pregen] 没有匹配的页面")
        return 1

    todo, skip = [], []
    for r in pages:
        st = _state(r["page_id"])
        if st == "ready":
            st = _recheck_legacy(r["page_id"])
        if st == "ready":
            skip.append((r, "已就绪"))
        elif st == "unsupported" and not args.force:
            skip.append((r, "已判不适合动效"))
        else:
            todo.append(r)

    print(f"[pregen] 共 {len(pages)} 页：待生成 {len(todo)}，跳过 {len(skip)}")
    for r, why in skip:
        print(f"   skip {r['page_id']} ({why})")
    if not todo:
        return 0
    for r in todo:
        print(f"   todo {r['page_id']}  p{r['page_index']:>2}  "
              f"{r['book_id'] or '-'}  {r['text']}")
    if args.dry_run:
        print(f"[pregen] dry-run：预计 {len(todo)*240/60:.0f} 分钟（按 240 s/页估）")
        return 0

    from backend.scheduler import Scheduler
    sched = Scheduler()

    t_start = time.time()
    ok = fail = 0
    for i, r in enumerate(todo, 1):
        pid = r["page_id"]
        t0 = time.time()
        eta = (len(todo) - i + 1) * 240
        print(f"\n[pregen] ({i}/{len(todo)}) {pid}  预计剩余 {eta/60:.0f} 分钟",
              flush=True)
        try:
            res = await sched.page_video(pid)
            el = time.time() - t0
            if res.get("video_path"):
                ok += 1
                print(f"[pregen] ✓ {pid} {el:.0f}s -> {Path(res['video_path']).name}",
                      flush=True)
            else:
                fail += 1
                print(f"[pregen] ✗ {pid} {el:.0f}s 降级：{res.get('reason')}",
                      flush=True)
        except Exception as exc:                          # noqa: BLE001
            fail += 1
            print(f"[pregen] ✗ {pid} 异常：{exc}", flush=True)

    total = time.time() - t_start
    print(f"\n[pregen] 完成：成功 {ok}，降级/失败 {fail}，"
          f"总耗时 {total/60:.1f} 分钟")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
