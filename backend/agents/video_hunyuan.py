"""HunyuanVideo 生成式视频路径（已废弃，保留存档）

⚠️ DEPRECATED（2026-11-14 标注）：全项目零调用（grep 全库无引用），
当前视频链路为 Wan2.1-14B（video_comfy.py）→ 云端（video_cloud.py），
本模块不在路由内。保留原因：避免误伤未知的外部脚本引用；若确认无外部
依赖，可在后续清理窗口删除。

原说明：图生视频：基于绘本原图生成短视频片段。
模型较大（~30GB下载），16GB显存需CPU offload，速度较慢。
支持本地路径（models/HunyuanVideo/）或 HuggingFace。
"""
import os
import torch
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from backend.config import DEVICE, OUTPUT_DIR, MODELS_DIR

# 优先本地路径，其次 HF Hub
LOCAL_MODEL = MODELS_DIR / "HunyuanVideo"
HF_MODEL = "hunyuanvideo-community/HunyuanVideo"

def _get_model_id():
    if (LOCAL_MODEL / "model_index.json").exists():
        print(f"[HunyuanVideo] 使用本地模型: {LOCAL_MODEL}")
        return str(LOCAL_MODEL)
    return HF_MODEL

_pipe = None


def _lazy_load():
    global _pipe
    if _pipe is not None:
        return _pipe

    from diffusers import HunyuanVideoImageToVideoPipeline

    model_id = _get_model_id()
    print(f"[HunyuanVideo] 加载模型 {model_id} ...")
    pipe = HunyuanVideoImageToVideoPipeline.from_pretrained(
        model_id,
        torch_dtype=torch.float16,
        local_files_only=(LOCAL_MODEL / "model_index.json").exists(),
    )
    # 16GB显存适配：CPU offload + VAE tiling
    pipe.enable_model_cpu_offload()
    pipe.enable_vae_tiling()
    # 开启注意力切片省显存
    try:
        pipe.transformer.enable_attention_slicing()
    except Exception:
        pass
    _pipe = pipe
    return pipe


def generate_hunyuan_video(image_path: str | Path, prompt: str,
                           output_path: str | Path | None = None,
                           num_frames: int = 49, fps: int = 16) -> str:
    """图生视频生成。

    Args:
        image_path: 输入绘本图片
        prompt: 动作描述提示词
        num_frames: 帧数（49帧@16fps≈3秒）
    Returns:
        输出视频路径
    """
    from PIL import Image

    image_path = Path(image_path)
    if output_path is None:
        output_path = OUTPUT_DIR / f"{image_path.stem}_hunyuan.mp4"
    output_path = Path(output_path)

    pipe = _lazy_load()
    image = Image.open(image_path).convert("RGB")

    print(f"[HunyuanVideo] 生成中... frames={num_frames}, fps={fps}")
    with torch.no_grad():
        result = pipe(
            image=image,
            prompt=prompt,
            num_frames=num_frames,
            fps=fps,
        )

    frames = result.frames[0] if isinstance(result.frames, list) else result.frames
    _frames_to_video(frames, output_path, fps)
    return str(output_path)


def _frames_to_video(frames, output_path: Path, fps: int):
    """将帧列表保存为mp4。"""
    import numpy as np
    import cv2

    if isinstance(frames, list):
        frames_np = [np.array(f) for f in frames]
    else:
        frames_np = list(frames)

    h, w = frames_np[0].shape[:2]
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(output_path), fourcc, fps, (w, h))
    for f in frames_np:
        if f.ndim == 3 and f.shape[2] == 3:
            f = cv2.cvtColor(f, cv2.COLOR_RGB2BGR)
        writer.write(f)
    writer.release()
