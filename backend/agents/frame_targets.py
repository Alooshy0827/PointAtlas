"""成片关键帧检测：VLM 框 + IoU 跟踪写回索引。

默认快速成片是静态页，页图 VLM 框经 content_rect 映射已经准确；只有
`BOOK_AI_VIDEO=1` 或显式 `BOOK_FRAME_DETECT=1` 时，才对最终成片抽帧
复检，修正 AI 视频里物体移动/出画导致的框漂移。

不引入新检测器：复用 `vlm_story.vlm_understand_page` 返回的 objects；
跨关键帧用 IoU 关联成轨迹，索引里写回轨迹中位框，点击/描述按当前
时间取最近轨迹点（见 video_targets / interaction 的 bbox 读取）。
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path

from backend.agents import book_video

DETECT_VERSION = "vlm-keyframe-iou-v1"
# 相邻关键帧同一目标的最小 IoU；低于它视为另一物体，另起轨迹。
TRACK_IOU_MIN = float(os.getenv("BOOK_FRAME_IOU", "0.3"))
# 轨迹允许的最大时间间隔（毫秒）；超过则不再续接，避免把两个镜头拼一起。
TRACK_MAX_GAP_MS = int(os.getenv("BOOK_FRAME_TRACK_GAP_MS", "4000"))


def extract_frame(video: str | Path, time_ms: int, dest: str | Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [book_video._ffmpeg(), "-y", "-ss", f"{max(0, time_ms) / 1000:.3f}",
           "-i", str(video), "-frames:v", "1", "-q:v", "3", str(dest)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return dest


async def detect(video: str | Path, timeline: list[dict], *,
                 samples: int = 2, vlm_fn=None) -> list[dict]:
    """每个镜头抽 samples 帧，返回 [{scene_id,time_ms,objects}]。"""
    if vlm_fn is None:
        from backend.agents import vlm_story
        vlm_fn = vlm_story.vlm_understand_page
    hits = []
    with tempfile.TemporaryDirectory() as td:
        for seg in timeline or []:
            start = int(seg.get("start_ms") or 0)
            end = int(seg.get("end_ms") or 0)
            if end <= start:
                continue
            for i in range(max(1, int(samples))):
                t = start + int((end - start) * (i + 1) / (samples + 1))
                frame = Path(td) / f"{seg.get('shot_id')}_{i}.jpg"
                try:
                    await asyncio.to_thread(extract_frame, video, t, frame)
                    data = await vlm_fn(str(frame))
                except Exception as exc:                 # noqa: BLE001
                    print(f"[FrameTargets] {seg.get('shot_id')} {t}ms 跳过：{exc}")
                    continue
                objs = []
                for o in data.get("objects") or []:
                    box = o.get("bbox") or []
                    if len(box) >= 4:
                        objs.append({"name": str(o.get("name") or ""),
                                     "bbox_xywh_norm": [round(float(v), 6)
                                                        for v in box[:4]]})
                hits.append({"scene_id": seg.get("shot_id"), "time_ms": t,
                             "objects": objs})
    return hits


def iou(a: list[float], b: list[float]) -> float:
    """两个 xywh 归一化框的交并比。"""
    ax, ay, aw, ah = (float(v) for v in (list(a) + [0, 0, 0, 0])[:4])
    bx, by, bw, bh = (float(v) for v in (list(b) + [0, 0, 0, 0])[:4])
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _median_box(boxes: list[list[float]]) -> list[float]:
    cols = [[float(b[i]) for b in boxes] for i in range(4)]
    out = []
    for vals in cols:
        vals.sort()
        n = len(vals)
        out.append(vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2)
    return out


def _build_tracks(samples: list[tuple[int, list[float]]]) -> list[list[tuple[int, list[float]]]]:
    """按时间排序的框序列 → IoU 关联轨迹。"""
    tracks: list[list[tuple[int, list[float]]]] = []
    for t, box in sorted(samples, key=lambda x: x[0]):
        best = None
        best_score = 0.0
        for tr in tracks:
            last_t, last_box = tr[-1]
            if t - last_t > TRACK_MAX_GAP_MS:
                continue
            score = iou(last_box, box)
            if score >= TRACK_IOU_MIN and score > best_score:
                best, best_score = tr, score
        if best is None:
            tracks.append([(t, box)])
        else:
            best.append((t, box))
    return tracks


def _name_matches(name: str, names: list[str]) -> bool:
    if not name:
        return False
    return any(name == str(n) or name in str(n) or str(n) in name
               for n in names if n)


def apply(index: dict, hits: list[dict]) -> dict:
    """把关键帧框按 IoU 轨迹写回索引；同名实体取最长轨迹的中位框。

    写回字段：
        bbox_xywh_norm   轨迹中位框（静态点击/描述兜底）
        track            [{time_ms,bbox}]，按时间排序；播放中可按当前时间取框
        detected         DETECT_VERSION
        detected_time_ms 轨迹最后一帧时间
    """
    by_scene: dict[str, list[tuple[int, list[dict]]]] = {}
    for hit in hits or []:
        sid = str(hit.get("scene_id") or "")
        by_scene.setdefault(sid, []).append(
            (int(hit.get("time_ms") or 0), list(hit.get("objects") or [])))
    for scene_hits in by_scene.values():
        scene_hits.sort(key=lambda x: x[0])

    for ent in index.get("entities") or []:
        names = [ent.get("name", "")] + list(ent.get("aliases") or [])
        for vis in ent.get("visible") or []:
            samples = []
            for t, objs in by_scene.get(str(vis.get("shot_id") or ""), []):
                for obj in objs:
                    box = obj.get("bbox_xywh_norm") or []
                    if len(box) >= 4 and _name_matches(str(obj.get("name") or ""), names):
                        samples.append((t, [float(v) for v in box[:4]]))
            if not samples:
                continue
            track = max(_build_tracks(samples), key=len)
            vis["track"] = [{"time_ms": t, "bbox": box} for t, box in track]
            vis["bbox_xywh_norm"] = _median_box([box for _, box in track])
            vis["detected"] = DETECT_VERSION
            vis["detected_time_ms"] = track[-1][0]
    index["frame_detect_version"] = DETECT_VERSION
    return index


def box_at(visible: dict, time_ms: int) -> list[float] | None:
    """按播放时间取轨迹里最近的框；无轨迹时退回静态框。"""
    track = visible.get("track") or []
    if track:
        best = min(track, key=lambda p: abs(int(p.get("time_ms") or 0) - int(time_ms)))
        box = best.get("bbox") or []
        if len(box) >= 4:
            return [float(v) for v in box[:4]]
    box = visible.get("bbox_xywh_norm") or []
    return [float(v) for v in box[:4]] if len(box) >= 4 else None
