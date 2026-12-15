"""ComfyUI 本地图生视频：Wan2.1-14B（默认）/ Wan2.2 TI2V-5B（旧）/ MiniMax H3。

当前默认路线（2026-11-13 起）：
  ✅ Wan2.1-I2V-14B GGUF Q4_K_M（models/unet/，UnetLoaderGGUF 解析）
  ✅ Lightx2v 步数蒸馏 LoRA：25 步 → 6 步、cfg 1.0、shift 8、sampler lcm
  ✅ 512×640 竖版（WAN14_TARGET_PX=330k 总像素，按页图比例）/ 65 帧 / 16 fps
     —— 16 fps 是 Wan 原生播放帧率（65 帧≈4.06s）。曾按 24 fps 封装，同一段
     动作被压成 2.7s，观感是 1.5 倍速，孩子看着"动得太快"。
     —— 这是 14B **采样中间产物**，不是交付规格；16GB 卡直出 720P 会 OOM。
     交付成片由 BOOK_VIDEO_* 统一到 1280×720 / 24fps / 100–180s（官方 FAQ A26+A39）。
     WAN14_TARGET_PX / WAN14_FRAMES_FAST / WAN14_MAX_SIDE 可用同名环境变量覆盖。
  ✅ 单页约 200 s（16 GB 卡分块交换）；单次成功率约五成，靠换 seed 重试 +
     试镜筛选（scheduler._screen_pick_seed）+ 种子库（seed_bank.py）兜底
  ✅ VIDEO_WAN14=0 回滚到 5B；VIDEO_WAN14_LORA=0 回滚原生 25 步

旧 5B 路线要点（generate_comfy_video / build_workflow，仅回滚时使用）：
  - Wan22ImageToVideoLatent 把起始图编码进 video latent 首帧（noise_mask 保护）
  - cfg=5.0, 20 步 euler simple；帧数 49, 640x368

MiniMax H3 ref2va（generate_minimax_video）：自带音轨但一律丢弃，
成片声音只来自 TTS（统一音色与安全审查）。
"""
import os
import time
import json
import uuid
import shutil
import hashlib
from pathlib import Path

import httpx

from backend.config import OUTPUT_DIR, VIDEO_FRAMES, VIDEO_PLAY_FPS

COMFYUI_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188")
# 便携版目录允许被环境变量覆盖（换机器/换盘符时不用改代码）
COMFYUI_DIR = Path(os.getenv(
    "COMFYUI_DIR", r"D:\ComfyUI\ComfyUI_windows_portable\ComfyUI"))
COMFYUI_INPUT = COMFYUI_DIR / "input"
COMFYUI_OUTPUT = COMFYUI_DIR / "output"

# --- 本地模型注册（文件名必须与 ComfyUI/models 下完全一致） ---

COMFY_UNET = COMFYUI_DIR / "models" / "unet"
COMFY_LORAS = COMFYUI_DIR / "models" / "loras"

# 工作流构建与模型常量已拆到 video_comfy_workflow.py（2026-11-14）；门面再导出，
# scheduler/video_router/tests 对 video_comfy.<名字> 的引用与 patch 路径不变。
from backend.agents.video_comfy_workflow import (  # noqa: E402,F401
    WAN_DIFFUSION, WAN_VAE, WAN_TEXT_ENCODER,
    WAN14_GGUF, WAN14_T2V_GGUF, WAN21_VAE,
    WAN14_FRAMES, WAN14_FRAMES_FAST, WAN14_RES_W, WAN14_RES_H,
    WAN14_TARGET_PX, WAN14_MAX_SIDE, WAN14_STEPS, WAN14_CFG,
    WAN14_LORA, WAN14_LORA_OFFICIAL_BYTES, WAN14_LORA_STEPS,
    WAN14_LORA_CFG, WAN14_LORA_SHIFT,
    MM_UNET, MM_LORA, MM_TEXT_ENCODER, MM_VIDEO_VAE, MM_AUDIO_VAE,
    COMFY_MODELS, _GGUF_EXPECTED_BYTES,
    video_size_for,
    build_workflow, build_workflow_14b, build_workflow_t2v_14b,
    build_minimax_workflow,
)



def model_files_present(model: str) -> bool:
    """检查某条本地路线需要的权重是否都在。

    GGUF 权重额外做完整性检查：断点续传中的半截文件 exists() 为真
    但不可用，必须达到官方大小（city96 Q4_K_M）的 99% 才算就绪。
    """
    spec = COMFY_MODELS.get(model)
    if not spec:
        return False
    for folder, names in spec.items():
        for name in names:
            path = COMFYUI_DIR / "models" / folder / name
            if not path.exists():
                return False
            if name.endswith(".gguf"):
                expected = _GGUF_EXPECTED_BYTES.get(name, 0)
                if expected and path.stat().st_size < expected * 0.99:
                    return False
            elif name == WAN14_LORA:
                # 蒸馏 LoRA 同样防半截下载：断点续传中途 exists() 为真但加载必崩
                if path.stat().st_size < WAN14_LORA_OFFICIAL_BYTES * 0.99:
                    return False
    return True




def wan14_available() -> bool:
    """Wan2.1-14B I2V GGUF 路线是否可用（文件齐全且未被 VIDEO_WAN14=0/off 关闭）。"""
    if (os.getenv("VIDEO_WAN14") or "auto").strip().lower() in ("0", "off", "false", "no"):
        return False
    return model_files_present("wan14")


def _prefix() -> str:
    return f"wan_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"


def stable_seed(image_path: str | Path, prompt: str) -> int:
    """同一页图 + 同一提示词 → 同一 seed，方便复现，也满足赛题的结果一致性要求。"""
    h = hashlib.sha256()
    try:
        h.update(Path(image_path).read_bytes())
    except OSError:
        h.update(str(image_path).encode("utf-8"))
    h.update(b"\0")
    from backend.agents.style_bible import seed_text
    h.update(seed_text(prompt or "").encode("utf-8"))
    return int(h.hexdigest()[:8], 16) & 0x7FFFFFFF


def _negative_text() -> str:
    """负向词：基础画质项 + 画风圣经排除项 + 抗恐怖/畸变项（针对 5B 出现的错误帧）。"""
    from backend.agents import style_bible
    anti_horror = ("distorted face, extra limbs, mutated hands, deformed anatomy, "
                   "melting, horror, grotesque, nightmare, mutation, "
                   "multiple heads, asymmetrical face, lowres, watermark, text, "
                   "jpeg artifacts, oversaturated, "
                   # 白底小插画会被当成"正在被画的画"，凭空出现真人手握笔
                   "human hand, artist hand, hand holding pencil, color pencil, "
                   "drawing hand, hand entering frame, realistic photo hand")
    return f"static, blurry, bad quality, ugly, {style_bible.negative()}, {anti_horror}"


def _wait_comfyui(timeout: float = 15.0) -> bool:
    try:
        r = httpx.get(f"{COMFYUI_URL}/system_stats", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def _upload_image(image_path: str | Path) -> str:
    src = Path(image_path)
    if not src.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    fname = f"{_prefix()}_{src.name}"
    dest = COMFYUI_INPUT / fname
    dest.parent.mkdir(parents=True, exist_ok=True)

    if "127.0.0.1" in COMFYUI_URL or "localhost" in COMFYUI_URL:
        shutil.copy2(src, dest)
        return fname

    with open(src, "rb") as f:
        resp = httpx.post(
            f"{COMFYUI_URL}/upload/image",
            files={"image": (fname, f, "image/png")}, timeout=30,
        )
    resp.raise_for_status()
    return fname


def _submit_workflow(workflow: dict) -> str:
    resp = httpx.post(
        f"{COMFYUI_URL}/prompt",
        json={"prompt": workflow, "client_id": str(uuid.uuid4())},
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Submit [{resp.status_code}]: {resp.text[:500]}")
    return resp.json()["prompt_id"]


def _poll_result(prompt_id: str, timeout: float = 600.0,
                 poll_interval: float = 5.0) -> list[dict]:
    """轮询：history outputs 优先（ComfyUI 实际产出）。"""
    start = time.time()
    last_print = 0

    while time.time() - start < timeout:
        try:
            hist = httpx.get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=15)
            if hist.status_code == 404:
                time.sleep(poll_interval); continue

            rec = hist.json()
            if prompt_id not in rec:
                time.sleep(poll_interval); continue

            rec = rec[prompt_id]
            s = rec.get("status", {})
            outputs = rec.get("outputs", {})
            now = time.time()

            if now - last_print > 10:
                execs = s.get("executed", [])
                print(f"  [ComfyUI] {len(execs)} nodes, status={s.get('status_str')}",
                      flush=True)
                last_print = now

            # === 核心：outputs 里找视频 ===
            # SaveVideo 节点输出键是 "images" (含 mp4 filename) + "animated" (bool)
            # 不是 "videos"！这是新版 ComfyUI 的输出结构
            videos = []
            for node_out in outputs.values():
                # 优先取 images 里带 mp4 扩展名的
                for item in node_out.get("images", []):
                    if isinstance(item, dict) and item.get("filename", "").endswith(".mp4"):
                        videos.append(item)
                # 兼容 video/gifs 等其他可能键
                videos.extend(node_out.get("videos", []))
                videos.extend(node_out.get("gifs", []))

            if videos:
                print(f"  [ComfyUI] ✅ Video ready! in {now-start:.0f}s", flush=True)
                return videos

            if s.get("status_str") == "error":
                for msg in s.get("messages", []):
                    if len(msg) >= 2 and msg[0] == "execution_error":
                        exc = msg[1].get("exception_message", "")
                        nid = msg[1].get("node_id", "?")
                        ntype = msg[1].get("node_type", "?")
                        raise RuntimeError(
                            f"Node {nid}({ntype}): {exc[:300]}"
                        )
                raise RuntimeError(f"ComfyUI error: {json.dumps(s)[:500]}")

        except httpx.ConnectError as e:
            raise RuntimeError(f"ComfyUI lost: {e}")

        time.sleep(poll_interval)

    raise TimeoutError(f"ComfyUI timed out after {timeout}s")


def _download_video(video_info: dict, dest: Path) -> Path:
    fname = video_info["filename"]
    subfolder = video_info.get("subfolder", "")
    local = COMFYUI_OUTPUT / subfolder / fname
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 半截文件会被 scheduler._find_video 的 exists() 当成可用视频；
    # 先写 .part，确认非空后再原子替换。
    tmp = dest.with_name(dest.name + ".part")
    try:
        if local.exists():
            shutil.copy2(local, tmp)
        else:
            resp = httpx.get(
                f"{COMFYUI_URL}/view",
                params={"filename": fname, "subfolder": subfolder, "type": "output"},
                timeout=30,
            )
            resp.raise_for_status()
            tmp.write_bytes(resp.content)
        if tmp.stat().st_size <= 0:
            raise RuntimeError("ComfyUI 视频文件为空")
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


# ===== 主入口 =====

def generate_comfy_video(image_path: str | Path, prompt: str,
                          output_path: str | Path | None = None,
                          width: int = 640, height: int = 368,
                          steps: int = 20,
                          seed: int | None = None) -> str:
    """Wan2.2 TI2V-5B 图生视频（20 步，首帧保留原图内容）。"""
    print(f"[Wan2.2] {image_path}")
    print(f"  prompt: {prompt[:80]}...")
    t0 = time.time()
    if seed is None:
        seed = stable_seed(image_path, prompt)
    print(f"  seed: {seed}")

    if not _wait_comfyui():
        raise RuntimeError(
            "ComfyUI 未启动！\n"
            "  cd D:\\ComfyUI\\ComfyUI_windows_portable\n"
            "  .\\python_embeded\\python.exe -s ComfyUI\\main.py "
            "--windows-standalone-build --lowvram --force-fp16"
        )

    fname = _upload_image(image_path)
    print(f"  uploaded: {fname}")

    vid_prefix = _prefix()
    wf = build_workflow(
        image_filename=fname, prompt=prompt,
        width=width, height=height, steps=steps, video_prefix=vid_prefix,
        seed=seed,
    )

    # 按页归档工作流，避免多页并排时互相覆盖；保留 last 供快速排查
    debug = OUTPUT_DIR / f"{Path(image_path).stem}_comfy_workflow.json"
    debug.parent.mkdir(parents=True, exist_ok=True)
    debug.write_text(json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUTPUT_DIR / "_last_comfy_workflow.json").write_text(
        json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")

    pid = _submit_workflow(wf)
    print(f"  prompt_id: {pid}")

    videos = _poll_result(pid, timeout=600)

    if output_path is None:
        output_path = OUTPUT_DIR / f"{Path(image_path).stem}_wan.mp4"
    output_path = Path(output_path)
    result = _download_video(videos[0], output_path)

    elapsed = time.time() - t0
    # 画风一致性第 4 步：把生成视频的色板往书页原画拉回一截（原地替换，无音轨）
    try:
        from backend.agents import style_transfer
        result = Path(style_transfer.align_video(result, image_path, result))
    except Exception as exc:
        print(f"[style] 调色对齐跳过：{exc}")
    size_mb = result.stat().st_size / 1024**2
    print(f"  DONE -> {result} ({size_mb:.1f} MB, {elapsed:.1f}s)")
    return str(result)


def wan14_lora_ready() -> bool:
    """Lightx2v 蒸馏 LoRA 是否完整可用（体积达官方 99%）。"""
    if os.getenv("VIDEO_WAN14_LORA", "1").strip().lower() in ("0", "false", "off"):
        return False
    path = COMFY_LORAS / WAN14_LORA
    return path.exists() and path.stat().st_size >= WAN14_LORA_OFFICIAL_BYTES * 0.99


def generate_comfy_video_14b(image_path: str | Path, prompt: str,
                            output_path: str | Path | None = None,
                            width: int | None = None,
                            height: int | None = None,
                            steps: int | None = None,
                            seed: int | None = None,
                            length: int | None = None,
                            lora: str | None = None) -> str:
    """Wan2.1 14B I2V（GGUF）图生视频 —— 更大底座，质量以实际抽帧验收为准。

    用法与原 generate_comfy_video 完全一致，仅底层模型换成 14B；生成后仍统一做
    style_transfer 调色对齐，保持与书页原画风一致。

    lora="auto"（默认）时，若蒸馏 LoRA 就绪则自动切到 6 步 / cfg1.0 / shift8 的
    加速档；"off" 强制原生 25 步；也可传入具体文件名。
    """
    use_lora: str | None = None
    if lora is None or lora == "auto":
        if wan14_lora_ready():
            use_lora = WAN14_LORA
    elif lora != "off":
        use_lora = lora

    if steps is None:
        steps = WAN14_LORA_STEPS if use_lora else WAN14_STEPS
    if length is None:
        # 加速档才敢跑 81 帧（3.4s，够装一个完整动作周期）；原生 25 步跑 81 帧
        # 在分块交换下要 40 分钟以上，只能退回 33 帧。
        length = WAN14_FRAMES_FAST if use_lora else WAN14_FRAMES
    if width is None or height is None:
        # 按页图比例算尺寸：写死 768×432 会把竖版绘本页生成成压扁的横版
        width, height = video_size_for(image_path)
    cfg = WAN14_LORA_CFG if use_lora else WAN14_CFG
    shift = WAN14_LORA_SHIFT if use_lora else None

    print(f"[Wan2.1-14B] {image_path}")
    print(f"  prompt: {prompt[:80]}...")
    if use_lora:
        print(f"  accel: Lightx2v-LoRA {steps} 步 cfg={cfg} shift={shift} | {length} 帧")
    else:
        print(f"  accel: 原生 {steps} 步 cfg={cfg} | {length} 帧")
    t0 = time.time()
    if seed is None:
        seed = stable_seed(image_path, prompt)
    print(f"  seed: {seed}")

    if not wan14_available():
        raise RuntimeError(
            "Wan2.1-14B GGUF 不可用：检查 models/unet 下的 GGUF、"
            "models/vae/wan_2.1_vae.safetensors，或设置 VIDEO_WAN14=0 关闭")
    if not _wait_comfyui():
        raise RuntimeError("ComfyUI 未启动！")

    fname = _upload_image(image_path)
    print(f"  uploaded: {fname}")

    vid_prefix = _prefix()
    wf = build_workflow_14b(
        image_filename=fname, prompt=prompt,
        width=width, height=height, steps=steps, video_prefix=vid_prefix,
        seed=seed, length=length, cfg=cfg,
        lora_name=use_lora, shift=shift,
        sampler_name="lcm" if use_lora else "euler",
        fps=VIDEO_PLAY_FPS,
    )

    debug = OUTPUT_DIR / f"{Path(image_path).stem}_comfy14_workflow.json"
    debug.parent.mkdir(parents=True, exist_ok=True)
    debug.write_text(json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUTPUT_DIR / "_last_comfy14_workflow.json").write_text(
        json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")

    pid = _submit_workflow(wf)
    print(f"  prompt_id: {pid}")

    # 分块交换下 14B 采样慢：480×832/33 帧实测 ~11 分钟，高分辨率更长；
    # 轮询必须留足余量，否则渲染完成前客户端先超时，整轮白跑。
    videos = _poll_result(pid, timeout=2400)

    if output_path is None:
        output_path = OUTPUT_DIR / f"{Path(image_path).stem}_wan14.mp4"
    output_path = Path(output_path)
    result = _download_video(videos[0], output_path)

    elapsed = time.time() - t0
    # 画风一致性：把生成视频的色板往书页原画拉回一截（原地替换，无音轨）
    try:
        from backend.agents import style_transfer
        result = Path(style_transfer.align_video(result, image_path, result))
    except Exception as exc:
        print(f"[style] 调色对齐跳过：{exc}")
    size_mb = result.stat().st_size / 1024**2
    print(f"  DONE -> {result} ({size_mb:.1f} MB, {elapsed:.1f}s)")
    return str(result)


def wan14_t2v_available() -> bool:
    """T2V 14B 权重是否已就绪（GGUF 完整下载且开关开启）。"""
    if os.getenv("VIDEO_WAN14_T2V", "1").strip().lower() in ("0", "false", "off"):
        return False
    gguf = COMFY_UNET / WAN14_T2V_GGUF
    vae = COMFYUI_DIR / "models" / "vae" / WAN21_VAE
    expected = _GGUF_EXPECTED_BYTES.get(WAN14_T2V_GGUF, 0)
    complete = (gguf.exists() and (not expected
                or gguf.stat().st_size >= expected * 0.99))
    return complete and vae.exists()


def generate_comfy_video_t2v_14b(prompt: str,
                                output_path: str | Path,
                                width: int = 832, height: int = 480,
                                length: int = 81, steps: int = 25,
                                seed: int | None = None) -> str:
    """Wan2.1 14B T2V（GGUF）纯文本生视频 —— 实验路线，验证"角色按提示词表演"。

    无首帧约束：画面由文本完全驱动，不锁定书页构图。生成后不走
    style_transfer（没有参照原画）；要贴回书页画风需另接风格链。
    """
    print(f"[Wan2.1-14B-T2V] prompt: {prompt[:80]}...")
    t0 = time.time()
    if not wan14_t2v_available():
        raise RuntimeError(
            f"Wan2.1-14B T2V 不可用：检查 models/unet/{WAN14_T2V_GGUF} "
            "与 models/vae/wan_2.1_vae.safetensors，或设 VIDEO_WAN14_T2V=0")
    if not _wait_comfyui():
        raise RuntimeError("ComfyUI 未启动！")

    vid_prefix = _prefix()
    wf = build_workflow_t2v_14b(prompt=prompt, width=width, height=height,
                                 length=length, steps=steps, seed=seed,
                                 video_prefix=vid_prefix)
    debug = OUTPUT_DIR / "_last_comfy14_t2v_workflow.json"
    debug.parent.mkdir(parents=True, exist_ok=True)
    debug.write_text(json.dumps(wf, indent=2, ensure_ascii=False),
                     encoding="utf-8")

    pid = _submit_workflow(wf)
    print(f"  prompt_id: {pid}")
    # T2V 81 帧 × 832×480 @25 步实测 ~73 s/步 ≈ 30 分钟；轮询给 1 小时
    videos = _poll_result(pid, timeout=3600)
    output_path = Path(output_path)
    result = _download_video(videos[0], output_path)
    elapsed = time.time() - t0
    size_mb = result.stat().st_size / 1024**2
    print(f"  DONE -> {result} ({size_mb:.1f} MB, {elapsed:.1f}s)")
    return str(result)


def generate_minimax_video(image_path: str | Path, prompt: str,
                           output_path: str | Path | None = None,
                           width: int = 1344, height: int = 768,
                           length: int = 124,
                           timeout: float = 600.0) -> str:
    """MiniMax H3 ref2va 图生视频（带音频轨，4 步 turbo）。

    显存占用比 Wan 高得多；OOM 时由 video_router 自动降级。
    """
    print(f"[MiniMax H3] {image_path}")
    print(f"  prompt: {prompt[:80]}...")
    t0 = time.time()

    if not _wait_comfyui():
        raise RuntimeError("ComfyUI 未启动")
    for model in ("minimax",):
        if not model_files_present(model):
            raise RuntimeError("MiniMax 权重不全，检查 COMFYUI_DIR/models")

    fname = _upload_image(image_path)
    vid_prefix = f"minimax_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
    wf = build_minimax_workflow(fname, prompt, width=width, height=height,
                                length=length, video_prefix=vid_prefix)

    debug = OUTPUT_DIR / "_last_minimax_workflow.json"
    debug.parent.mkdir(parents=True, exist_ok=True)
    debug.write_text(json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")

    pid = _submit_workflow(wf)
    print(f"  prompt_id: {pid}")
    videos = _poll_result(pid, timeout=timeout)

    if output_path is None:
        output_path = OUTPUT_DIR / f"{Path(image_path).stem}_minimax.mp4"
    output_path = Path(output_path)
    result = _download_video(videos[0], output_path)
    print(f"  DONE -> {result} ({result.stat().st_size/1024**2:.1f} MB, "
          f"{time.time()-t0:.1f}s)")
    return str(result)
