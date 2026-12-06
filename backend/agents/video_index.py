"""按需视频的时间轴索引。

Wan/MiniMax 的输出只有 3–5 秒，但“视频里最后谁笑了”这种问题必须落到
具体时间点。做法：均匀抽 4 帧 → VLM 各写一句 caption → 存成
[{"t": 1.2, "caption": "小和尚蹲下扶起乌龟", "frame": "..."}]。

索引失败不影响视频本身；问答没有索引时只按页面内容回答。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import cv2

from backend.agents import vlm_story
from backend.config import OUTPUT_DIR, VIDEO_INDEX_FRAMES


def sample_times(total_frames: int, fps: float, max_frames: int) -> list[float]:
    """均匀取帧，但首尾各留一帧：首帧抓动作起点，末帧回答“最后发生了什么”。"""
    total_frames = max(1, int(total_frames))
    fps = float(fps) if fps and fps > 0 else 16.0
    n = max(1, min(int(max_frames), total_frames))
    if n == 1:
        return [round(total_frames / fps / 2.0, 2)]
    duration = total_frames / fps
    margin = min(0.2, duration * 0.05)
    times = [(i + 0.5) / n * duration for i in range(n)]
    times[0] = margin
    times[-1] = max(margin, duration - margin)
    return [round(t, 2) for t in times]


def _extract_frames(video_path: str | Path, tag: str,
                    max_frames: int) -> list[dict]:
    video_path = Path(video_path)
    for old in OUTPUT_DIR.glob(f"{tag}_vf_*.jpg"):
        old.unlink(missing_ok=True)

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 16.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return []
        times = sample_times(total, fps, max_frames)
        out = []
        for i, t in enumerate(times):
            idx = min(total - 1, max(0, int(round(t * fps))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok:
                continue
            path = OUTPUT_DIR / f"{tag}_vf_{i}.jpg"
            if not cv2.imwrite(str(path), frame):
                continue
            out.append({"t": t, "frame": str(path)})
        return out
    finally:
        cap.release()


async def build(video_path: str | Path, page_id: str,
                max_frames: int = VIDEO_INDEX_FRAMES,
                render_id: str = "") -> list[dict]:
    """抽帧 + caption；任何一帧失败只跳过该帧。

    render_id 让同一故事的不同渲染各自持有帧图与索引，旧任务不会覆盖
    新版本索引（B01）。
    """
    tag = f"{page_id}_{render_id}" if render_id else page_id
    frames = await asyncio.to_thread(
        _extract_frames, video_path, tag, max_frames)
    index: list[dict] = []
    for item in frames:
        try:
            caption = await vlm_story.describe_video_frame(item["frame"])
        except Exception as exc:
            print(f"[VideoIndex] 第 {item['t']}s caption 失败：{exc}")
            continue
        if caption:
            index.append({"t": item["t"], "caption": caption,
                          "frame": item["frame"],
                          "render_id": render_id})
    if index:
        print(f"[VideoIndex] {page_id}：{len(index)} 个时间点")
    return index


def timeline_text(index: list[dict]) -> str:
    lines = []
    for item in index or []:
        caption = str(item.get("caption") or "").strip()
        if not caption:
            continue
        try:
            t = float(item.get("t") or 0.0)
        except (TypeError, ValueError):
            t = 0.0
        lines.append(f"{t:.1f}s：{caption}")
    return "\n".join(lines)
