"""多页连续剧情视频：本地生成 + 拼接 >15s + 云端兜底提示词。

赛题要求交互视频"风格一致 + 页间连贯"。本工具把同一本书的连续 N 页
（默认 4 页，81 帧/页≈5.1s，交叉淡化后≈19s）各生成一段动作视频，
提示词带上一页剧情承接（scheduler.page_video 已注入），再用 ffmpeg
xfade 拼成一条完整故事 reel，并导出每页的云端兜底提示词。

用法（后端需先起）：
  python tools/story_video.py --book sangeshang --pages 4
  python tools/story_video.py --book xiaowangzi --pages 4 --start 4
  python tools/story_video.py --book nihaochi --skip-gen   # 只拼接已有片段

产物：
  data/outputs/story_<book>_<n>p.mp4      拼接成片
  data/outputs/story_<book>_<n>p.json     复现清单（页序/提示词/seed/时长）
  docs/视频云端兜底提示词_<book>.md        本地失败时上传云端用的提示词
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from backend.agents import style_bible, video_comfy  # noqa: E402
from backend.agents.retrieval import ContentCache  # noqa: E402
from backend.config import OUTPUT_DIR  # noqa: E402

METRICS = ROOT / "data" / "diag" / "fullrun" / "metrics.json"
XFADE_S = 0.4
# 拼接帧率必须与单页出片一致。原先固定 16fps，会把 24fps 的页面动画抽掉三分之一
# 的帧——动作看起来一顿一顿，正好踩在"动作要真实流畅"这条评审点上。
OUT_FPS = 24


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def duration_of(path: Path) -> float:
    out = subprocess.run([_ffmpeg(), "-i", str(path)],
                         capture_output=True, text=True, timeout=60)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", out.stderr)
    if not m:
        raise RuntimeError(f"无法读取时长：{path}")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def pick_pages(book: str, start: int, n: int) -> list[dict]:
    data = json.loads(METRICS.read_text(encoding="utf-8"))
    rows = next((b["rows"] for b in data if b["book"] == book), None)
    if rows is None:
        raise SystemExit(f"metrics.json 里没有 {book}，先跑 tools/fullrun_books.py")
    picked, last_id = [], None
    for r in rows[start:]:
        if r["page_id"] == last_id:   # 接触表重复格：同页不重复放
            continue
        picked.append(r)
        last_id = r["page_id"]
        if len(picked) >= n:
            break
    return picked


def gen_clips(base: str, pages: list[dict], skip_gen: bool) -> list[dict]:
    clips = []
    archive = ContentCache()
    for i, r in enumerate(pages, 1):
        pid = r["page_id"]
        cached = archive.get(pid)
        entry = {"page_id": pid, "page": r["page"],
                 "story": (cached.story or "") if cached else "",
                 "prompt": "", "video": None, "error": None}
        if skip_gen:
            v = OUTPUT_DIR / f"{pid}_video.mp4"
            if v.exists():
                entry["video"] = str(v)
                entry["prompt"] = (cached.video_prompt or "") if cached else ""
            else:
                entry["error"] = "skip-gen 但片段不存在"
            clips.append(entry)
            continue
        t0 = time.time()
        try:
            resp = httpx.post(f"{base}/api/page/{pid}/video", timeout=900.0)
            data = resp.json()
            if resp.status_code != 200 or data.get("degraded"):
                entry["error"] = data.get("reason") or f"HTTP {resp.status_code}"
            else:
                entry["video"] = data.get("video_path")
                entry["prompt"] = data.get("prompt") or ""
            print(f"[{i}/{len(pages)}] {pid} "
                  f"{'OK' if entry['video'] else 'FAIL'} "
                  f"{time.time() - t0:.0f}s {entry['error'] or ''}")
        except Exception as exc:
            entry["error"] = str(exc)
            print(f"[{i}/{len(pages)}] {pid} EXC {exc}")
        clips.append(entry)
    return clips


def stitch(clips: list[dict], dest: Path) -> float:
    ok = [c for c in clips if c["video"] and Path(c["video"]).exists()]
    if len(ok) < 2:
        raise RuntimeError("可用片段不足 2 段，无法拼接")
    ffmpeg = _ffmpeg()
    durs = [duration_of(Path(c["video"])) for c in ok]
    inputs = []
    for c in ok:
        inputs += ["-i", str(c["video"])]
    # 统一时基/像素格式，xfade 才不会因参数不齐报错
    filt = ";".join(
        f"[{i}:v]format=yuv420p,fps={OUT_FPS},settb=AVTB[f{i}]"
        for i in range(len(ok)))
    chains, prev = [], "[f0]"
    offset = 0.0
    for i in range(1, len(ok)):
        offset += durs[i - 1] - XFADE_S
        label = f"[v{i}]" if i < len(ok) - 1 else "[vout]"
        chains.append(f"{prev}[f{i}]xfade=transition=fade:"
                      f"duration={XFADE_S}:offset={offset:.3f}{label}")
        prev = label
    cmd = [ffmpeg, "-y", *inputs,
           "-filter_complex", filt + ";" + ";".join(chains),
           "-map", "[vout]", "-c:v", "libx264", "-preset", "medium",
           "-crf", "20", "-pix_fmt", "yuv420p", str(dest)]
    # ffmpeg -y 会先截断目标文件：中途失败就留下半截 mp4，前端可能正好播放它。
    # 先写同目录 .part.mp4（后缀保证 ffmpeg 认格式），成功后再原子替换。
    tmp = dest.with_name(dest.stem + ".part.mp4")
    cmd[-1] = str(tmp)
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return duration_of(dest)


def cloud_doc(book: str, clips: list[dict], pages: list[dict]) -> Path:
    doc = ROOT / "docs" / f"视频云端兜底提示词_{book}.md"
    lines = [
        f"# 云端兜底视频提示词 · {book}",
        "",
        "本地 ComfyUI 失败时用。每页一段，首帧图 + 提示词上传云端图生视频",
        "（DashScope wanx 图生视频 / 通用 i2v API 均可），参数建议：",
        "时长 5s、分辨率 720P、固定 seed 复现。提示词已含画风圣经约束，",
        "页间用\"上一页剧情\"承接，保证连续剧情。全部儿童安全口径。",
        "",
    ]
    for i, (c, r) in enumerate(zip(clips, pages), 1):
        prompt = c["prompt"] or "（本地未生成，用页面档案现写）"
        full = style_bible.apply(prompt)
        seed = video_comfy.stable_seed(
            OUTPUT_DIR / f"{c['page_id']}_corrected.jpg", full)
        img = ROOT / "data" / "diag" / "fullrun" / book / r["page"]
        lines += [
            f"## 第 {i} 页 · {r['page']}（page_id={c['page_id']}）",
            f"- 首帧图：`{img}`",
            f"- seed：`{seed}`",
            f"- 本页故事：{c['story'] or '（档案缺失，用页面画面现写）'}",
            "",
            "```text", full, "```",
            "",
            "通用 API 请求体（generic 路线，见 backend/agents/video_cloud.py）：",
            "```json",
            json.dumps({"model": "wanx2.1-i2v-turbo", "prompt": full,
                        "image_base64": "<首帧图 base64>",
                        "image_mime": "image/jpeg", "duration": 5,
                        "seed": seed}, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    doc.write_text("\n".join(lines), encoding="utf-8")
    return doc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="sangeshang")
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--skip-gen", action="store_true")
    args = ap.parse_args()

    pages = pick_pages(args.book, args.start, args.pages)
    print(f"[plan] {args.book} {len(pages)} 页："
          + ", ".join(r["page"] for r in pages))
    clips = gen_clips(args.base_url, pages, args.skip_gen)
    doc = cloud_doc(args.book, clips, pages)
    print(f"[cloud] 兜底提示词 -> {doc}")

    ok = [c for c in clips if c["video"]]
    manifest = {"book": args.book, "start": args.start,
                "clips": clips, "xfade_s": XFADE_S,
                "reproduce": f"python tools/story_video.py --book {args.book} "
                             f"--pages {args.pages} --start {args.start}"}
    if len(ok) >= 2:
        dest = OUTPUT_DIR / f"story_{args.book}_{len(ok)}p.mp4"
        total = stitch(clips, dest)
        manifest["output"] = str(dest)
        manifest["total_s"] = round(total, 2)
        print(f"[stitch] {dest} 总时长 {total:.2f}s "
              f"{'达标 >15s' if total > 15 else '不足 15s，加 --pages'}")
    else:
        print("[stitch] 可用片段不足，未拼接（云端兜底提示词已导出）")
    mp = OUTPUT_DIR / f"story_{args.book}_{len(ok)}p.json"
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                  encoding="utf-8")
    print(f"[manifest] {mp}")
    return 0 if len(ok) >= 2 else 1


if __name__ == "__main__":
    sys.exit(main())