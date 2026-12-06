"""ComfyUI 工作流构建与模型常量（2026-11-14 自 video_comfy.py 拆出）。

纯工作流 dict 构建：不碰 HTTP、不碰进程，输出给 ComfyUI /prompt 的图。
模型文件名/帧数/分辨率等常量集中在这里；video_comfy.py 保留可用性检查、
HTTP 收发与 generate_* 入口，并门面再导出本模块全部名字。
⚠️ `_base`（video_comfy）放在文件底部导入：两模块互相引用，靠调用时
查找属性避免循环 import 死锁（与 scheduler/scheduler_video 同一约定）。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from backend.config import VIDEO_FRAMES


WAN_DIFFUSION = "wan2.2_ti2v_5B_fp16.safetensors"
WAN_VAE = "wan2.2_vae.safetensors"
WAN_TEXT_ENCODER = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"

# 规格分层（勿混为一谈）：
#  1) 这里的 WAN14_* 是 **14B 采样中间产物** 档位，受 16GB 显存硬约束；
#  2) 对外交付成片由 backend/config.py 的 BOOK_VIDEO_* 统一到 1280×720 / 24fps /
#     100–180s（官方 FAQ A26 + A39），book_video.make_clip 会等比缩放补边；
#  3) 因此不能用「≥720P」去抬 14B 采样尺寸：640×768(491k) 实测可用显存为 0。
# 需要现场调档时用同名环境变量覆盖，并同步记录样片对比结果（.env.example 已登记）。
WAN14_GGUF = "wan2.1-i2v-14b-480p-Q4_K_M.gguf"
WAN14_T2V_GGUF = "wan2.1-t2v-14b-Q4_K_M.gguf"
WAN21_VAE = "wan_2.1_vae.safetensors"
WAN14_FRAMES = 33          # 4k+1 约束 → length=33（≈1.4s/段；分块交换下控采样时长）
# 加速档帧数：65（2.7 s@24fps）。用户对比三档样片后选定——比 81 帧省 75 s，
# 动作反而更清楚（81 帧在第 2 帧起容易把角色放大铺满画面）。
# 单次成功率约五成，靠 `_VIDEO_MAX_ATTEMPTS=3` 换 seed 重试兜住。
WAN14_FRAMES_FAST = int(os.getenv("WAN14_FRAMES_FAST", "65"))
# 输出尺寸不再写死横版：绘本页多为竖版（实测页图比例 0.78~0.83），若按 768×432
# 生成，投影到书页上会被压扁。改为按页图比例算，并用总像素控制采样时长。
WAN14_RES_W, WAN14_RES_H = 768, 432          # 仅作无页图时的兜底
# 目标总像素：330k（竖版 512×640）。这是**用户看过三档样片后选定的档位**——
# 速度优先，接受偶发失败靠换 seed 重试兜住。
# 16 GB 卡跑 14B（GGUF Q4 + --reserve-vram 8）时可用显存对 latent 尺寸极敏感
# 且非线性，81 帧实测：768×432(331k) 得 1919 MB 可用/31.9 s/it；
# 592×736(435k) 只剩 347 MB、模型全量换出、初始化卡 20 分钟；640×768(491k) 为 0 MB。
# 所以不要随意上调，435k 是危险区。
WAN14_TARGET_PX = int(os.getenv("WAN14_TARGET_PX", "330000"))
WAN14_MAX_SIDE = int(os.getenv("WAN14_MAX_SIDE", "768"))
WAN14_STEPS = 25
WAN14_CFG = 6.0

# Lightx2v 步数蒸馏 LoRA（Wan2.1 I2V 14B 480P 专用）：25 步 → 4~6 步，cfg 压到 1.0
# 16GB 显存下 14B 走分块交换，原生 25 步约 39s/步；不加速则 81 帧要 40 分钟以上，产品不可用。
# 官方推荐：cfg=1.0、shift=8、LCM/Euler + simple，4~8 步。
WAN14_LORA = "Wan21_I2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors"
WAN14_LORA_OFFICIAL_BYTES = 739_472_104
WAN14_LORA_STEPS = 6
WAN14_LORA_CFG = 1.0
WAN14_LORA_SHIFT = 8.0

# MiniMax H3 ref2va：图 + 文本 → 视频 + 音频（D:\ComfyUI 里的 5 个权重）
MM_UNET = "minimax_h3_ref2va_pruned_w6a8.safetensors"
MM_LORA = "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors"
MM_TEXT_ENCODER = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
MM_VIDEO_VAE = "minimax_h3_video_vae_fp16.safetensors"
MM_AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"

COMFY_MODELS = {
    "wan": {
        "diffusion_models": [WAN_DIFFUSION],
        "vae": [WAN_VAE],
        "text_encoders": [WAN_TEXT_ENCODER],
    },
    "minimax": {
        "diffusion_models": [MM_UNET],
        "loras": [MM_LORA],
        "text_encoders": [MM_TEXT_ENCODER],
        "vae": [MM_VIDEO_VAE, MM_AUDIO_VAE],
    },
    # Wan2.1 14B I2V（GGUF）：unet 目录下放 GGUF，vae 用 Wan2.1 VAE，文本编码器复用 umt5 fp8
    "wan14": {
        "unet": [WAN14_GGUF],
        "vae": [WAN21_VAE],
        "text_encoders": [WAN_TEXT_ENCODER],
    },
    # 加速版：同上 + Lightx2v 蒸馏 LoRA（可选，缺失时自动回落到 wan14 原生 25 步）
    "wan14_fast": {
        "unet": [WAN14_GGUF],
        "vae": [WAN21_VAE],
        "text_encoders": [WAN_TEXT_ENCODER],
        "loras": [WAN14_LORA],
    },
}

# city96 GGUF 官方大小（bytes）：断点续传的半截文件不算就绪
_GGUF_EXPECTED_BYTES = {
    "wan2.1-i2v-14b-480p-Q4_K_M.gguf": 10_554_438_080,   # 9.84 GiB 实测
    "wan2.1-t2v-14b-Q4_K_M.gguf": 10_124_581_504,        # 9.43 GiB 官方
}

def build_workflow(image_filename: str, prompt: str, width: int = 640,
                    height: int = 368, steps: int = 20,
                    seed: int = 0, video_prefix: str = "wan",
                    fps: int = 16) -> dict:
    """Wan2.2 I2V workflow — 用 Wan22ImageToVideoLatent 把图编码进 latent。"""
    if seed == 0:
        seed = int(time.time() * 1000) % 2**32

    w = max(16, (width // 16) * 16)
    h = max(16, (height // 16) * 16)
    ln = max(5, ((VIDEO_FRAMES - 1) // 4) * 4 + 1)  # 4k+1 约束

    return {
        # 1. LoadImage
        "1": {"class_type": "LoadImage",
              "inputs": {"image": image_filename}},
        # 2. CLIPLoader
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": WAN_TEXT_ENCODER,
                         "type": "wan", "device": "default"}},
        # 3. VAELoader
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": WAN_VAE}},
        # 4. UNETLoader
        "4": {"class_type": "UNETLoader",
              "inputs": {"unet_name": WAN_DIFFUSION, "weight_dtype": "default"}},
        # 5. Positive
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": prompt}},
        # 6. Negative
        "6": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0],
                         "text": _base._negative_text()}},
        # 7. Wan22ImageToVideoLatent — 把起始图编码进 latent，首帧 mask=0 保留
        #    输出 LATENT（含 noise_mask），供 WAN22.process_timestep 使用
        "7": {"class_type": "Wan22ImageToVideoLatent",
              "inputs": {"vae": ["3", 0],
                         "width": w, "height": h, "length": ln,
                         "batch_size": 1,
                         "start_image": ["1", 0]}},
        # 8. KSampler — positive/negative 直接用 CLIPTextEncode
        #    latent 来自 Wan22ImageToVideoLatent（含首帧编码 + noise_mask）
        #    cfg=5.0：noise_mask 保护首帧，cfg 可提高以获得更好的运动引导
        #    denoise=1.0：noise_mask 决定哪些帧保留/生成
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["4", 0],
                         "positive": ["5", 0], "negative": ["6", 0],
                         "latent_image": ["7", 0],
                         "seed": seed, "steps": steps, "cfg": 5.0,
                         "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        # 9. VAEDecode
        "9": {"class_type": "VAEDecode",
              "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        # 10. CreateVideo
        "10": {"class_type": "CreateVideo",
               "inputs": {"images": ["9", 0], "fps": fps}},
        # 11. SaveVideo (format="auto" codec="auto" 已验证 ✅)
        "11": {"class_type": "SaveVideo",
               "inputs": {"video": ["10", 0],
                          "filename_prefix": video_prefix,
                          "format": "auto",
                          "codec": "auto"}},
    }


def video_size_for(image_path: str | Path,
                   target_px: int = WAN14_TARGET_PX,
                   max_side: int = WAN14_MAX_SIDE) -> tuple[int, int]:
    """按页图宽高比算 I2V 输出尺寸（16 的倍数），用总像素控采样时长。

    采样耗时近似与 latent token 数成正比，也就是与总像素成正比；帧数同理。
    所以"控总像素"比"控单边"更能稳定预估耗时。竖版绘本页（比例 0.78~0.83）
    在默认 33 万像素（target_px=330000）下约 512×640；43 万像素约 600×760
    已进入 16GB 显存危险区（实测 435k 只剩 347 MB），不要照旧注释上调。
    本函数只决定**采样中间产物**尺寸；交付规格见 backend/config.py::BOOK_VIDEO_*。
    """
    import cv2

    img = cv2.imread(str(image_path))
    if img is None:
        return WAN14_RES_W, WAN14_RES_H
    h0, w0 = img.shape[:2]
    if not w0 or not h0:
        return WAN14_RES_W, WAN14_RES_H
    ratio = w0 / h0
    h = (target_px / ratio) ** 0.5
    w = h * ratio
    if max(w, h) > max_side:
        k = max_side / max(w, h)
        w, h = w * k, h * k
    w = max(256, int(round(w / 16)) * 16)
    h = max(256, int(round(h / 16)) * 16)
    return w, h

def build_workflow_14b(image_filename: str, prompt: str, width: int = WAN14_RES_W,
                       height: int = WAN14_RES_H, steps: int = WAN14_STEPS,
                       seed: int = 0, video_prefix: str = "wan14",
                       fps: int = 24, cfg: float = WAN14_CFG,
                       length: int = WAN14_FRAMES,
                       lora_name: str | None = None,
                       lora_strength: float = 1.0,
                       shift: float | None = None,
                       sampler_name: str = "euler") -> dict:
    """Wan2.1 14B I2V（GGUF Q4）图生视频工作流。

    与 5B 路线的关键区别：
      ✅ UnetLoaderGGUF 加载 14B GGUF（比 5B 更大的底座；角色动作、稳定性
         是否改善必须通过清晰单角色素材的抽帧验收，不能预设结论）
      ✅ 通用 WanImageToVideo 节点做 I2V：把起始图 VAE 编码进 latent 并生成
         concat_mask（首帧=0 保留，其余=1 生成）
      ✅ 480P / 30 步 / cfg=6.0：更高分辨率+步数+引导，动作连贯且干净
      ✅ 文本编码器 CLIPLoader device=cpu，避免与 14B unet 抢 16GB 显存
      ⚠️ GGUF 必须放在 models/unet/（UnetLoaderGGUF 从该目录解析）

    lora_name 非空时挂 Lightx2v 步数蒸馏 LoRA（4~6 步 + cfg 1.0 + shift 8），
    这是把 14B 从"40 分钟/81 帧"压进"几分钟/81 帧"的唯一现实手段。
    """
    if seed == 0:
        seed = int(time.time() * 1000) % 2**32

    w = max(16, (width // 16) * 16)
    h = max(16, (height // 16) * 16)
    ln = max(5, ((length - 1) // 4) * 4 + 1)  # 4k+1 约束

    wf = {
        # 1. LoadImage（起始书页）
        "1": {"class_type": "LoadImage",
              "inputs": {"image": image_filename}},
        # 2. CLIPLoader（text encoder，放到 CPU 省显存）
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": WAN_TEXT_ENCODER,
                         "type": "wan", "device": "cpu"}},
        # 3. VAELoader（Wan2.1 VAE）
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": WAN21_VAE}},
        # 4. UnetLoaderGGUF（14B GGUF，从 models/unet/ 解析）
        "4": {"class_type": "UnetLoaderGGUF",
              "inputs": {"unet_name": WAN14_GGUF}},
        # 5. Positive
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": prompt}},
        # 6. Negative（含抗恐怖/畸变词）
        "6": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0],
                         "text": _base._negative_text()}},
        # 7. WanImageToVideo —— 把首帧编码进 latent，并把 concat 写回 conditioning
        #    输出三元组 (positive, negative, latent)，KSampler 要从这里取
        "7": {"class_type": "WanImageToVideo",
              "inputs": {"positive": ["5", 0], "negative": ["6", 0],
                         "vae": ["3", 0],
                         "width": w, "height": h, "length": ln,
                         "batch_size": 1,
                         "start_image": ["1", 0]}},
    }

    model_src: list = ["4", 0]
    if lora_name:
        # 4L. LoraLoaderModelOnly —— 只改 unet，不动 clip
        wf["4L"] = {"class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": model_src,
                               "lora_name": lora_name,
                               "strength_model": lora_strength}}
        model_src = ["4L", 0]
    if shift is not None:
        # 4S. ModelSamplingSD3 —— Wan 的流匹配 shift，蒸馏路线官方推荐 8.0
        wf["4S"] = {"class_type": "ModelSamplingSD3",
                    "inputs": {"model": model_src, "shift": shift}}
        model_src = ["4S", 0]

    # 8. KSampler —— positive/negative 取节点7回写的（含首帧 concat），
    #    latent 取节点7 的 latent 输出（索引2）
    wf["8"] = {"class_type": "KSampler",
               "inputs": {"model": model_src,
                          "positive": ["7", 0], "negative": ["7", 1],
                          "latent_image": ["7", 2],
                          "seed": seed, "steps": steps, "cfg": cfg,
                          "sampler_name": sampler_name, "scheduler": "simple",
                          "denoise": 1.0}}
    # 9. VAEDecode
    wf["9"] = {"class_type": "VAEDecode",
               "inputs": {"samples": ["8", 0], "vae": ["3", 0]}}
    # 10. CreateVideo
    wf["10"] = {"class_type": "CreateVideo",
                "inputs": {"images": ["9", 0], "fps": fps}}
    # 11. SaveVideo
    wf["11"] = {"class_type": "SaveVideo",
                "inputs": {"video": ["10", 0],
                           "filename_prefix": video_prefix,
                           "format": "auto",
                           "codec": "auto"}}
    return wf


def build_workflow_t2v_14b(prompt: str,
                            width: int = 832, height: int = 480,
                            length: int = 81, steps: int = 25,
                            seed: int | None = None,
                            video_prefix: str = "wan14_t2v",
                            fps: int = 24) -> dict:
    """Wan2.1 14B T2V（GGUF）纯文本生视频实验工作流。

    与 build_workflow_14b 的差异：没有 LoadImage / start_image，
    WanImageToVideo 的 latent 从全零起步，画面完全由文本驱动——
    这是"角色按提示词做动作"的可行性验证路线（不锁定书页构图）。
    """
    if seed is None or seed == 0:
        seed = int(time.time() * 1000) % 2**32
    w = max(16, (width // 16) * 16)
    h = max(16, (height // 16) * 16)
    ln = max(5, ((length - 1) // 4) * 4 + 1)  # 4k+1 约束

    return {
        # 2. CLIPLoader（umt5 文本编码器，放 CPU 省显存）
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": WAN_TEXT_ENCODER,
                         "type": "wan", "device": "cpu"}},
        # 3. VAELoader
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": WAN21_VAE}},
        # 4. UnetLoaderGGUF（T2V 14B）
        "4": {"class_type": "UnetLoaderGGUF",
              "inputs": {"unet_name": WAN14_T2V_GGUF}},
        # 5/6. 正负提示词
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": _base._negative_text()}},
        # 7. WanImageToVideo（不接 start_image → 纯 T2V）
        "7": {"class_type": "WanImageToVideo",
              "inputs": {"positive": ["5", 0], "negative": ["6", 0],
                         "vae": ["3", 0],
                         "width": w, "height": h, "length": ln,
                         "batch_size": 1}},
        # 8. KSampler
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["4", 0],
                         "positive": ["7", 0], "negative": ["7", 1],
                         "latent_image": ["7", 2],
                         "seed": seed, "steps": steps, "cfg": WAN14_CFG,
                         "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        # 9-11. 解码 / 组帧 / 落盘
        "9": {"class_type": "VAEDecode",
              "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo",
                "inputs": {"images": ["9", 0], "fps": fps}},
        "11": {"class_type": "SaveVideo",
                "inputs": {"video": ["10", 0],
                           "filename_prefix": video_prefix,
                           "format": "auto", "codec": "auto"}},
    }


def build_minimax_workflow(image_filename: str, prompt: str,
                           width: int = 1344, height: int = 768,
                           length: int = 124, seed: int = 0,
                           video_prefix: str = "minimax",
                           fps: int = 24) -> dict:
    """MiniMax H3 ref2va（图 + 文本 → 视频 + 音频）。

    节点图来自 ComfyUI 用户工作流
    `user/default/workflows/Video to Video (MiniMax H3 ref2va).json`，
    把 LoadVideo → GetVideoComponents 换成 LoadImage → ref_images.ref_image_0，
    其余采样链（4 步 turbo LoRA + res_multistep）保持原样。
    """
    if seed == 0:
        seed = int(time.time() * 1000) % 2**32
    # 分辨率必须能被 16 整除；length 必须落在 5 + 17k 网格上（节点内部还会
    # align_frame_count，但 ComfyUI 先按 step=17 校验 INT，传 100 会直接报错）
    w = max(16, (width // 16) * 16)
    h = max(16, (height // 16) * 16)
    ln = 5 + 17 * round((max(5, min(3600, int(length))) - 5) / 17)

    return {
        "1": {"class_type": "LoadImage",
              "inputs": {"image": image_filename}},
        "2": {"class_type": "UNETLoader",
              "inputs": {"unet_name": MM_UNET, "weight_dtype": "default"}},
        "3": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": ["2", 0], "lora_name": MM_LORA,
                         "strength_model": 1.0}},
        "4": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": MM_TEXT_ENCODER, "type": "minimax",
                         "device": "default"}},
        "5": {"class_type": "VAELoader",
              "inputs": {"vae_name": MM_VIDEO_VAE}},
        "6": {"class_type": "VAELoader",
              "inputs": {"vae_name": MM_AUDIO_VAE}},
        "7": {"class_type": "MiniMaxH3ReferenceToVideo",
              "inputs": {"clip": ["4", 0], "vae": ["5", 0],
                         "audio_vae": ["6", 0], "prompt": prompt,
                         "width": w, "height": h, "length": ln,
                         "ref_image_size": "match",
                         # Autogrow 输入在 API 格式里必须写成 "父节点.子名"，
                         # 与 ref_videos.ref_video_0 同理（见 comfy_api/_io.py）
                         "ref_images.ref_image_0": ["1", 0]}},
        "8": {"class_type": "KSamplerSelect",
              "inputs": {"sampler_name": "res_multistep"}},
        "9": {"class_type": "BasicScheduler",
              "inputs": {"model": ["3", 0], "scheduler": "simple",
                         "steps": 4, "denoise": 1.0}},
        "10": {"class_type": "RandomNoise",
               "inputs": {"noise_seed": seed}},
        "11": {"class_type": "BasicGuider",
               "inputs": {"model": ["3", 0], "conditioning": ["7", 0]}},
        "12": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["10", 0], "guider": ["11", 0],
                          "sampler": ["8", 0], "sigmas": ["9", 0],
                          "latent_image": ["7", 1]}},
        "13": {"class_type": "VAEDecode",
               "inputs": {"samples": ["12", 0], "vae": ["5", 0]}},
        "14": {"class_type": "VAEDecodeAudio",
               "inputs": {"samples": ["12", 0], "vae": ["6", 0]}},
        "15": {"class_type": "CreateVideo",
               "inputs": {"images": ["13", 0], "audio": ["14", 0],
                          "fps": fps, "bit_depth": 8, "color_space": "sRGB"}},
        "16": {"class_type": "SaveVideo",
               "inputs": {"video": ["15", 0], "filename_prefix": video_prefix,
                          "format": "auto", "codec": "auto"}},
    }


# -------- HTTP --------


# 底部导入（见模块 docstring 的循环 import 约定）：builders 里用到的
# base 助手（_negative_text 等）全部在调用时经 _base 查找。
from backend.agents import video_comfy as _base  # noqa: E402
