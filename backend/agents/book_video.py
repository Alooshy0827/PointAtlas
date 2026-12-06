"""C04：有声整书成片——镜头归一化、旁白混流、自动拼接、时轴与规格检查。

设计约束（任务书 §5.4 / 官方 Q26/Q35/Q39/Q43）：
- 自动拼接允许，人工剪辑禁止；所有片段由代码一次流程生成；
- 成片必须完整有声，失败镜头不能静默丢掉后报“完整”；
- 时轴按最终成片实际时间写，seek/高亮都引用这个时轴；
- 发布前做机器检查：时长、分辨率、帧率、音轨存在、正文页覆盖。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from backend.config import (BOOK_KEN_BURNS, BOOK_VIDEO_FPS, BOOK_VIDEO_H,
                            BOOK_VIDEO_MAX_S, BOOK_VIDEO_MIN_H,
                            BOOK_VIDEO_MIN_S, BOOK_VIDEO_MIN_W, BOOK_VIDEO_W)


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(path: str | Path) -> dict:
    """读容器信息：时长/宽高/fps/是否有音频。失败不抛。"""
    p = Path(path)
    info = {"path": str(p), "duration_s": 0.0, "width": 0, "height": 0,
            "fps": 0.0, "has_audio": False, "ok": False}
    try:
        r = subprocess.run([_ffmpeg(), "-i", str(p)], capture_output=True,
                           text=True, timeout=60)
    except Exception as exc:
        info["error"] = str(exc)
        return info
    err = r.stderr or ""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", err)
    if m:
        h, mi, s = m.groups()
        info["duration_s"] = round(int(h) * 3600 + int(mi) * 60 + float(s), 3)
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"([\d.]+)\s+fps", err)
    if m:
        info["fps"] = float(m.group(1))
    info["has_audio"] = "Audio:" in err
    info["ok"] = bool(info["duration_s"] > 0 and info["width"] > 0
                      and info["height"] > 0)
    return info


def _run(cmd: list[str], timeout: float = 1800) -> None:
    subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)


def _image_size(path: str | Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def content_rect(page_w: int, page_h: int, width: int,
                 height: int) -> list[float]:
    """页图在成片中的实际显示矩形（归一化 x,y,w,h）。

    ffmpeg 用 force_original_aspect_ratio=decrease + pad 黑边；中文书 2:1、
    英文书 2:3，若不把页坐标映射到这个矩形，点击/框选会整体偏移。
    """
    pw, ph = max(1, int(page_w)), max(1, int(page_h))
    scale = min(width / pw, height / ph)
    dw, dh = pw * scale, ph * scale
    return [round((width - dw) / 2 / width, 6),
            round((height - dh) / 2 / height, 6),
            round(dw / width, 6), round(dh / height, 6)]


def make_clip(*, page_image: str | Path, page_video: str | Path | None,
              narration: str | Path | None, dest: str | Path,
              duration_s: float, width: int = BOOK_VIDEO_W,
              height: int = BOOK_VIDEO_H, fps: int = BOOK_VIDEO_FPS,
              ken_burns: bool | None = None) -> Path:
    """把单页画面 + 旁白做成统一规格的镜头；视频不足时末帧推近补足。

    ken_burns=False 是默认：索引里的对象框来自页图归一化坐标，镜头一旦
    推近/平移，同一个框在成片里的位置会随时间漂移，点击和框选都会偏。
    官方交互优先保证“框得准”，所以默认静止；需要电影感时再显式开启。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.mp4")
    dur = max(0.6, float(duration_s))
    ffmpeg = _ffmpeg()
    has_audio = bool(narration and Path(narration).is_file()
                     and Path(narration).stat().st_size > 1024)
    has_video = bool(page_video and Path(page_video).is_file())
    if has_video:
        # 逐格轮播页的视频可能比旁白预算长（4 格约 8.2s），截断会把后半截
        # 的格子动画整个剪掉。镜头时长让位给视频实际长度（留 0.3s 尾巴），
        # 总时长是否超规格交给 validate_artifact 统一裁决。
        vd = probe(page_video).get("duration_s")
        if vd and vd > dur:
            dur = vd + 0.3
    if ken_burns is None:
        ken_burns = BOOK_KEN_BURNS
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
          f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
          f"fps={fps},format=yuv420p")
    if has_video:
        inputs = ["-i", str(page_video)]
    else:
        inputs = ["-loop", "1", "-framerate", str(fps), "-i", str(page_image)]
        if ken_burns:
            # 可选电影感：缓慢推近 8%。开启后索引框只在起始帧准确，
            # 交互演示请保持默认关闭（BOOK_KEN_BURNS=0）。
            vf += (f",zoompan=z='min(1+0.00035*on,1.08)':"
                   f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                   f"d=1:s={width}x{height}:fps={fps}")
    if has_audio:
        inputs += ["-i", str(narration)]
    cmd = [ffmpeg, "-y", *inputs, "-t", f"{dur:.3f}",
           "-vf", vf]
    if has_audio:
        cmd += ["-map", "0:v:0", "-map", "1:a:0",
                "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)]
    try:
        _run(cmd)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


def concat_clips(clips: list[str | Path], dest: str | Path) -> Path:
    """自动拼接（代码流程，非人工剪辑）。所有片段已归一化，可无损 concat。"""
    clips = [Path(c) for c in clips if Path(c).is_file()]
    if not clips:
        raise RuntimeError("没有可拼接的镜头")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.mp4")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8") as f:
        for c in clips:
            f.write(f"file '{c.resolve().as_posix()}'\n")
        list_path = f.name
    try:
        _run([_ffmpeg(), "-y", "-f", "concat", "-safe", "0",
              "-i", list_path, "-c", "copy", "-movflags", "+faststart",
              str(tmp)])
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        Path(list_path).unlink(missing_ok=True)
    return dest


def assemble(plan: dict, page_images: dict, page_videos: dict,
             narration_paths: dict, dest: str | Path,
             work_dir: str | Path) -> dict:
    """按镜头清单生成片段并拼接；返回 timeline + 每镜状态。"""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    clips, timeline, per_shot = [], [], {}
    cursor = 0.0
    for shot in plan.get("shots", []):
        sid = shot["shot_id"]
        pid = (shot.get("source_page_ids") or [""])[0]
        image = page_images.get(pid)
        if not image or not Path(image).is_file():
            per_shot[sid] = {"status": "missing_image", "page_id": pid}
            raise RuntimeError(f"镜头 {sid} 缺少页图：{pid}")
        clip = work / f"{sid}.mp4"
        try:
            make_clip(
                page_image=image,
                page_video=page_videos.get(pid),
                narration=narration_paths.get(sid),
                dest=clip, duration_s=float(shot["duration_s"]),
                width=BOOK_VIDEO_W, height=BOOK_VIDEO_H,
                fps=BOOK_VIDEO_FPS,
            )
        except Exception as exc:
            per_shot[sid] = {"status": "failed", "page_id": pid,
                             "error": str(exc)[:200]}
            raise
        dur = probe(clip).get("duration_s") or float(shot["duration_s"])
        try:
            pw, ph = _image_size(image)
        except Exception:
            pw, ph = BOOK_VIDEO_W, BOOK_VIDEO_H
        timeline.append({
            "shot_id": sid, "page_id": pid,
            "source_page_ids": list(shot.get("source_page_ids") or []),
            "start_ms": int(round(cursor * 1000)),
            "end_ms": int(round((cursor + dur) * 1000)),
            "narration": shot.get("narration", ""),
            "entities": list(shot.get("entities") or []),
            "texts": list(shot.get("texts") or []),
            "keywords": list(shot.get("keywords") or []),
            "kind": shot.get("kind", "body"),
            "page_width": pw, "page_height": ph,
            "content_rect": content_rect(pw, ph, BOOK_VIDEO_W, BOOK_VIDEO_H),
            "has_audio": bool(narration_paths.get(sid)),
            "render_mode": "page_video" if page_videos.get(pid) else "static",
        })
        cursor += dur
        clips.append(clip)
        per_shot[sid] = {"status": "ok", "page_id": pid, "duration_s": dur}
    final = concat_clips(clips, dest)
    return {"output": str(final), "timeline": timeline,
            "per_shot": per_shot, "duration_s": cursor}


def validate_artifact(info: dict, plan: dict, *, require_audio: bool = True,
                      per_shot: dict | None = None) -> dict:
    """机器检查：规格、音轨、正文页覆盖；不通过就不许报 ready。"""
    problems = []
    dur = float(info.get("duration_s") or 0)
    if dur < BOOK_VIDEO_MIN_S:
        problems.append(f"成片时长 {dur:.1f}s < {BOOK_VIDEO_MIN_S:.0f}s")
    if dur > BOOK_VIDEO_MAX_S:
        problems.append(f"成片时长 {dur:.1f}s > {BOOK_VIDEO_MAX_S:.0f}s")
    if int(info.get("width") or 0) < BOOK_VIDEO_MIN_W or int(
            info.get("height") or 0) < BOOK_VIDEO_MIN_H:
        problems.append(f"分辨率 {info.get('width')}x{info.get('height')} "
                        f"低于 {BOOK_VIDEO_MIN_W}x{BOOK_VIDEO_MIN_H}")
    if float(info.get("fps") or 0) + 0.1 < BOOK_VIDEO_FPS:
        problems.append(f"帧率 {info.get('fps')} < {BOOK_VIDEO_FPS}")
    if require_audio and not info.get("has_audio"):
        problems.append("成片没有音轨")
    missing = list((plan.get("coverage") or {}).get("missing") or [])
    if missing:
        problems.append(f"正文页未覆盖：{','.join(missing[:8])}")
    # 整体有音轨不等于每页都有旁白：TTS 失败的镜头会被静音拼进去，
    # 官方要求“连贯有声”，必须逐镜检查。
    if per_shot:
        bad = [sid for sid, rec in per_shot.items()
               if isinstance(rec, dict)
               and rec.get("status") != "ok"]
        if bad:
            problems.append(f"镜头未完成：{','.join(bad[:8])}")
        silent = [sid for sid, rec in per_shot.items()
                  if isinstance(rec, dict)
                  and rec.get("status") == "ok"
                  and not rec.get("audio")]
        if silent:
            problems.append(f"镜头缺旁白：{','.join(silent[:8])}")
    return {"ok": not problems, "problems": problems}


def write_timeline(path: str | Path, payload: dict) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p
