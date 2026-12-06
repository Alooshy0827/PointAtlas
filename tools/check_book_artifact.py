"""验收整书成片：规格、音轨、正文页覆盖、时轴/索引与成片字节绑定。

用法：
  python -m tools.check_book_artifact --book-id <book_id>
  python -m tools.check_book_artifact --video <path> --manifest <manifest.json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agents import book_video, video_targets  # noqa: E402
from backend import book_store  # noqa: E402


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(record: dict, manifest: dict | None = None) -> dict:
    problems = []
    video = Path(record.get("video_path") or "")
    if not video.is_file():
        return {"ok": False, "problems": ["成片文件不存在"]}
    info = book_video.probe(video)
    if not info.get("ok"):
        problems.append("成片无法读取/无视频流")
    if not info.get("has_audio"):
        problems.append("成片没有音轨")
    # 规格口径只认 backend.config 的常量（经 book_video 门面），不再在这里
    # 复制一份数字：历史上这里的 180s 与流水线的 200s 曾给出相反结论。
    min_s = book_video.BOOK_VIDEO_MIN_S
    max_s = book_video.BOOK_VIDEO_MAX_S
    min_w = book_video.BOOK_VIDEO_MIN_W
    min_h = book_video.BOOK_VIDEO_MIN_H
    min_fps = book_video.BOOK_VIDEO_FPS
    dur = info.get("duration_s", 0) or 0
    if dur < min_s:
        problems.append(f"时长 {dur} < {min_s:.0f}s")
    if dur > max_s:
        problems.append(f"时长 {dur} > {max_s:.0f}s")
    if int(info.get("width") or 0) < min_w or int(info.get("height") or 0) < min_h:
        problems.append(f"分辨率低于 {min_w}x{min_h}")
    if float(info.get("fps") or 0) + 0.1 < min_fps:
        problems.append(f"帧率低于 {min_fps}")
    digest = _sha(video)
    if record.get("asset_sha256") and digest != record["asset_sha256"]:
        problems.append("成片字节摘要与发布记录不一致")
    if not record.get("media_ready"):
        problems.append("发布记录 media_ready=false")
    if not record.get("interaction_ready"):
        problems.append("发布记录 interaction_ready=false")
    per_shot = record.get("per_shot") or {}
    silent = [sid for sid, rec in per_shot.items()
              if isinstance(rec, dict) and rec.get("status") == "ok"
              and not rec.get("audio")]
    if silent:
        problems.append(f"镜头缺旁白：{silent[:8]}")
    if per_shot:
        bad = [sid for sid, rec in per_shot.items()
               if isinstance(rec, dict) and rec.get("status") != "ok"]
        if bad:
            problems.append(f"镜头未完成：{bad[:8]}")
    index = video_targets.load(record.get("index_path") or "")
    if index is None:
        problems.append("交互索引缺失/损坏")
    else:
        if index.get("render_id") != record.get("render_id"):
            problems.append("索引 render_id 与成片不一致")
        if index.get("asset_sha256") != record.get("asset_sha256"):
            problems.append("索引 asset_sha256 与成片不一致")
    if manifest:
        body = {p["page_id"] for p in manifest.get("pages", [])
                if p.get("page_kind") == "body"}
        covered = set((record.get("coverage") or {}).get("body_page_ids") or [])
        # 覆盖记录优先；缺失时用索引场景回推
        if not covered and index:
            covered = {pid for s in index.get("scenes", [])
                       for pid in s.get("page_ids", [])}
        missing = sorted(body - covered)
        if missing:
            problems.append(f"正文页未覆盖：{missing[:8]}")
    return {"ok": not problems, "problems": problems, "probe": info}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", default="")
    ap.add_argument("--video", default="")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--record", default="")
    args = ap.parse_args(argv)
    if args.record:
        record = json.loads(Path(args.record).read_text(encoding="utf-8"))
    elif args.book_id:
        record = book_store.load_current(args.book_id)
        if record is None:
            raise SystemExit(f"{args.book_id} 没有已发布成片")
    elif args.video:
        record = {"video_path": args.video}
    else:
        raise SystemExit("需要 --book-id / --video / --record")
    manifest = None
    if args.manifest:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    elif args.book_id:
        manifest = book_store.load_manifest(args.book_id)
    res = check(record, manifest)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
