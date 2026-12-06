"""出片后的调色对齐：把生成视频的色板往绘本原画拉回一截。

Wan2.2 的色偏在 4 帧索引里不明显，但与书页并排投影时很扎眼。这里做的是
Reinhard 色彩迁移的简化版（LAB 均值/方差对齐），再用 alpha 与原片混合，
避免过校正把肤色和白色纸面拉脏。

alpha 为什么是 1.0 而不是更保守的 0.6
------------------------------------
I2V 的首帧是按原图精确重建的，后续帧由模型采样生成，LAB 明度整体下坠约 38
（232 → 193，实测 14B/81 帧）。0.6 的混合只能挽回六成，视频里会留下
"第 1 帧亮、第 2 帧起整体发暗"的跳变——首尾帧灰度差（drift）高达 41.9。

实测同一段视频在三种 alpha 下的首尾 drift：
    0.60 → 19.2    0.85 → 9.8    1.00 → 5.4
1.0 时纸纹、红色袈裟与文字均无失真（已逐帧目视验收），因此作为默认值。
要更保守可用 STYLE_ALIGN_ALPHA=0.85 覆盖。

只处理无音轨的 Wan 出片；MiniMax/云端自带音轨的路线会跳过，避免丢声。
依赖 cv2 + numpy，缺失时静默跳过（不影响主链路）。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ALPHA = float(os.getenv("STYLE_ALIGN_ALPHA", "1.0"))


def enabled() -> bool:
    return os.getenv("STYLE_ALIGN", "1").strip().lower() not in ("0", "false", "off", "no")


def _transfer_frame(bgr, ref_mean, ref_std, alpha: float):
    """单帧 LAB 均值/方差对齐，返回 BGR。"""
    import cv2
    import numpy as np

    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    mean = lab.reshape(-1, 3).mean(axis=0)
    std = lab.reshape(-1, 3).std(axis=0) + 1e-6
    target = (lab - mean) / std * ref_std + ref_mean
    target = np.clip(target, 0, 255).astype(np.uint8)
    out = cv2.cvtColor(target, cv2.COLOR_LAB2BGR)
    if alpha >= 0.999:
        return out
    return cv2.addWeighted(bgr, 1.0 - alpha, out, alpha, 0)


def _to_h264(src: Path) -> bool:
    """cv2 写出的是 mp4v，Chrome/Firefox 不播；转成 H.264 再交付。"""
    try:
        import subprocess

        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        print(f"[style] 无 ffmpeg，保留 mp4v（浏览器可能不播）：{exc}")
        return False
    dst = src.with_name(f"{src.stem}.h264{src.suffix}")
    cmd = [ff, "-y", "-i", str(src), "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", "20", "-preset", "veryfast", "-an", str(dst)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        dst.replace(src)
        return True
    except Exception as exc:
        dst.unlink(missing_ok=True)
        print(f"[style] H.264 转码失败，保留 mp4v：{exc}")
        return False


def align_video(video_path: str | Path, reference_path: str | Path,
                out_path: str | Path | None = None,
                alpha: float | None = None) -> str:
    """把视频调色对齐到参考图。失败时返回原视频路径。"""
    src = Path(video_path)
    ref = Path(reference_path)
    if not enabled() or not src.exists() or not ref.exists():
        return str(src)

    try:
        import cv2
        import numpy as np
    except Exception as exc:
        print(f"[style] 跳过调色对齐（缺 cv2/numpy：{exc}）")
        return str(src)

    a = ALPHA if alpha is None else alpha
    ref_img = cv2.imread(str(ref))
    if ref_img is None:
        return str(src)
    ref_lab = cv2.cvtColor(ref_img, cv2.COLOR_BGR2LAB).astype(np.float32)
    ref_px = ref_lab.reshape(-1, 3)
    ref_mean, ref_std = ref_px.mean(axis=0), ref_px.std(axis=0) + 1e-6

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return str(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 16
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    w, h = w - w % 2, h - h % 2   # mp4v 要求偶数尺寸

    dest = Path(out_path) if out_path else src.with_name(f"{src.stem}_styled{src.suffix}")
    tmp = dest.with_name(f"{dest.stem}.tmp{dest.suffix}")
    writer = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    if not writer.isOpened():
        cap.release()
        return str(src)

    n = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame.shape[1] != w or frame.shape[0] != h:
                frame = frame[:h, :w]
            writer.write(_transfer_frame(frame, ref_mean, ref_std, a))
            n += 1
    finally:
        cap.release()
        writer.release()

    if n == 0:
        tmp.unlink(missing_ok=True)
        return str(src)
    _to_h264(tmp)
    if dest == src:
        # os.replace 在同文件系统上是原子替换：中途崩溃也只会留下完整旧文件，
        # 不会留下半截 mp4；shutil.move 在跨 FS 时会先 copy 再删，反而更不安全。
        os.replace(str(tmp), str(src))
    else:
        tmp.replace(dest)
    print(f"[style] 调色对齐 {n} 帧 -> {dest.name}（alpha={a:.2f}）")
    return str(dest)
