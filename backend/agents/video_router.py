"""统一视频路由：本地 ComfyUI → 云端；两路都不可用时不生成视频。

为什么要路由：
  - MiniMax H3 效果好但显存/内存重，机器扛不住时不能把整页流程拖死；
  - Wan2.2 TI2V-5B 较轻，但仍是生成式，ComfyUI 没起时不可用；
  - 两路都不可用时不生成视频，页面仍有 TTS 音频与静态书页。

环境变量：
  VIDEO_ROUTE = auto | local | cloud               （默认 auto）
  VIDEO_LOCAL_MODEL = wan | minimax | auto        （默认 wan）
  COMFYUI_DIR / COMFYUI_URL                       见 video_comfy.py
  VIDEO_CLOUD_*                                   见 video_cloud.py
  显存/内存编排（按需拉起 ComfyUI、出视频前卸载 TTS/ASR）见 backend/resource.py

本模块不 import torch，可在没有 GPU 的机器上 import 做路由单测。
"""

from __future__ import annotations

import os
import subprocess
import time
import uuid
from pathlib import Path

from backend import resource
from backend.config import OUTPUT_DIR, VIDEO_FPS, VIDEO_PLAY_FPS
from backend.agents import video_cloud, video_comfy

DEFAULT_PROMPT = "儿童绘本插画，轻柔的镜头推进，温暖的光，纸张质感，动作连贯流畅"

_status_cache: tuple[float, dict] | None = None


# ---------- 状态 ----------

def local_status(refresh: bool = False) -> dict:
    """本地模型/ComfyUI/云配置一览，供 /api/health 与路由决策用。"""
    global _status_cache
    now = time.time()
    if not refresh and _status_cache and now - _status_cache[0] < 10:
        return _status_cache[1]

    models = {name: video_comfy.model_files_present(name)
              for name in video_comfy.COMFY_MODELS}
    status = {
        "comfy_url": video_comfy.COMFYUI_URL,
        "comfy_running": video_comfy._wait_comfyui(timeout=1.0),
        "comfy_dir": str(video_comfy.COMFYUI_DIR),
        "models": models,
        "local_model": _local_model(),
        "cloud": video_cloud.cloud_status(),
    }
    _status_cache = (now, status)
    return status


def _local_model() -> str:
    want = (os.getenv("VIDEO_LOCAL_MODEL") or "wan").strip().lower()
    present = {name: video_comfy.model_files_present(name)
               for name in video_comfy.COMFY_MODELS}
    if want in ("wan", "minimax"):
        return want
    # auto：优先 Wan（轻），Wan 不全再 MiniMax
    if present.get("wan"):
        return "wan"
    return "minimax" if present.get("minimax") else "wan"


def _route_order(prefer: str | None = None) -> list[str]:
    from backend import max_trial
    if max_trial.is_on():
        # Max 试用：只走云端那一条 5 s 片。本地 14B 出片要十几分钟，
        # 与"本次运行只生成 1 条"的演示约束冲突，也不该再抢显存。
        return ["cloud"]
    route = (prefer or os.getenv("VIDEO_ROUTE") or "auto").strip().lower()
    if route == "kenburns":
        # 旧配置：Ken Burns 已取消，按 auto 处理，避免静默不生成
        print("[video] VIDEO_ROUTE=kenburns 已废弃，按 local → cloud 处理")
        route = "auto"
    if route == "cloud":
        return ["cloud", "local"]
    if route == "local":
        return ["local", "cloud"]
    return ["local", "cloud"]


# ---------- 音频混合 ----------

def _probe_duration(path: str | Path, ffmpeg: str) -> float:
    """用 ffmpeg -i 的输出解析时长（项目里没有 ffprobe 可依赖）。"""
    import re
    try:
        r = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True,
                           text=True, timeout=30)
        m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _ffmpeg_exe() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _strip_audio(video: str | Path, dest: str | Path | None = None) -> str:
    """移除所有音轨，只保留视频流（R14）。

    没有 TTS 时输出必须是无声的：模型自带的环境声/人声不可控，不能随片
    发布。用 `-map 0:v:0 -an -c:v copy` 显式只取视频流，避免默认映射把
    输入 0 的音轨带出来。
    """
    video = Path(video)
    dest = Path(dest) if dest else video
    try:
        ffmpeg = _ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("缺少 ffmpeg，无法移除模型原音轨") from exc
    tmp = dest.with_name(f".{dest.stem}.{uuid.uuid4().hex[:6]}.noaudio.mp4")
    cmd = [
        ffmpeg, "-y", "-i", str(video),
        "-map", "0:v:0", "-an", "-c:v", "copy",
        "-movflags", "+faststart", str(tmp),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        if not tmp.is_file() or tmp.stat().st_size < 1024:
            raise RuntimeError("移除模型原音轨后的视频为空")
        os.replace(tmp, dest)
        return str(dest)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _mux_audio(video: str | Path, audio: str | Path,
               dest: str | Path | None = None) -> str:
    """把 TTS 音轨合进视频；无有效 TTS 时强制移除模型原音轨。

    关键点：**不能用 -shortest 了事**。I2V 只出 2.7 s（65 帧），而一句完整的旁白
    要 5~8 s，`-shortest` 会把音频直接截到 2.7 s —— 孩子听到的是半句话。
    改成把视频末帧定格（tpad=clone）拉到语音长度，让旁白讲完，画面停在动作终点。

    任何失败都不能把带模型原声的原片当降级结果返回：要么交付混好 TTS 的
    成品，要么交付确认无声的版本，要么抛错让上层降级为无视频。
    """
    video = Path(video)
    audio = Path(audio)
    dest = Path(dest) if dest else video
    if not audio.exists() or audio.stat().st_size < 1024:
        print("[video] TTS 无效，移除模型原音轨")
        return _strip_audio(video, dest)
    try:
        ffmpeg = _ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("缺少 ffmpeg，无法混入 TTS 或移除原音轨") from exc

    v_dur = _probe_duration(video, ffmpeg)
    a_dur = _probe_duration(audio, ffmpeg)
    # 需要补的定格时长：语音比画面长多少就补多少，另留 0.6 s 尾巴避免吃字
    pad = max(0.0, a_dur - v_dur + 0.6) if (v_dur and a_dur) else 10.0

    tmp = dest.with_suffix(".mux.mp4")
    if pad > 0.05:
        # 画面比旁白短：末帧定格 + 缓慢推近，把时长铺到语音讲完。
        # 不用 -shortest 截断（那会把整段旁白砍成半句），也不用硬循环
        # （动作反复跳回起点，很机械）。推近是电影里常用的处理，既能延展时长
        # 又不显得死板——实测 16.6 s 旁白配 2.7 s 画面，推近 10% 观感自然。
        try:
            import cv2
            cap = cv2.VideoCapture(str(video))
            vw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            vh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            cap.release()
        except Exception:
            vw, vh = 0, 0
        if not vw or not vh:
            vw, vh = 512, 640
        # 每秒放大 0.7%，上限 1.10 倍；分母跟播放帧率走，否则 16 fps 的
        # 模型输出会被这个 fps=24 重新提速 1.5 倍。
        rate = 0.007 / float(VIDEO_PLAY_FPS)
        fc = (
            f"[0:v:0]tpad=stop_mode=clone:stop_duration={pad:.2f},"
            f"scale={vw*2}:{vh*2},"
            f"zoompan=z='min(1+{rate:.6f}*on,1.10)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d=1:s={vw}x{vh}:fps={VIDEO_PLAY_FPS},format=yuv420p[v]"
        )
        cmd = [
            ffmpeg, "-y", "-i", str(video), "-i", str(audio),
            "-filter_complex", fc,
            "-map", "[v]", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
            "-shortest", str(tmp),
        ]
    else:
        # 画面比旁白长（逐格轮播可到 8 秒+）：给音频补静音跟到画面结尾。
        # 裸 -shortest 会把视频砍成旁白长度，轮播后半截直接没掉。
        cmd = [
            ffmpeg, "-y", "-i", str(video), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0", "-af", "apad",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-shortest", str(tmp),
        ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        if not tmp.is_file() or tmp.stat().st_size < 1024:
            raise RuntimeError("混音产物为空")
        os.replace(tmp, dest)
        print(f"[video] 混音完成：画面 {v_dur:.2f}s + 旁白 {a_dur:.2f}s"
              f"（末帧推近 {pad:.2f}s）")
        return str(dest)
    except Exception as exc:
        print(f"[video] 混音失败，改写为无声版本：{exc}")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    # 不能回落到带模型原声的原片：清掉音轨再交付（失败则抛错让上层降级）。
    return _strip_audio(video, dest)


# ---------- 对外入口 ----------

def generate_page_video(image_path: str | Path, prompt: str | None = None,
                        audio_path: str | Path | None = None,
                        output_path: str | Path | None = None,
                        prefer: str | None = None,
                        seed: int | None = None,
                        frames: int | None = None,
                        mux: bool = True) -> str:
    """为书页生成视频，返回实际可用的文件路径。

    seed：显式指定随机种子。质量门禁判不合格后，调用方换一个 seed 重试——
    扩散生成对种子敏感，同一张图同一组参数可能一次合格一次崩，重试比放弃划算。

    frames：仅 wan14 本地路线生效的帧数覆盖（试镜筛选用短样，如 17 帧）；
    其余路线忽略。mux=False 时跳过 TTS 混音（试镜短样不配旁白）。

    任何一路失败都会打印原因并继续下一路；两路都不可用时抛错，
    调用方只保留 TTS 音频，投影端显示静态书页。
    """
    image_path = Path(image_path)
    prompt = (prompt or DEFAULT_PROMPT).strip()
    # 画风圣经：所有路线统一附加画风约束（幂等，带版本标记）
    from backend.agents import style_bible
    prompt = style_bible.apply(prompt)
    dest = Path(output_path) if output_path else (
        OUTPUT_DIR / f"{image_path.stem}_video.mp4")
    dest.parent.mkdir(parents=True, exist_ok=True)

    # 现场快速失败：云视频没配、ComfyUI 又没起且不允许自拉时，
    # 不要先卸 Ollama / 查显存 / 等 GPU 租约（实测会白等约 10 s），
    # 直接回降级，让前端立刻播 TTS 并提示"动画暂时做不了"。
    try:
        cloud_ready = bool(video_cloud.cloud_status().get("configured"))
        local_ready = (resource.COMFY.running()
                       or resource.autostart_enabled())
    except Exception:
        cloud_ready, local_ready = False, False  # 诊断失败不阻断正常路线
    if not cloud_ready and not local_ready:
        raise RuntimeError(
            "视频路线均不可用：云视频未配置，本机 ComfyUI 未运行且未开启自动拉起；"
            "按设计只保留 TTS 音频与静态书页")

    errors: list[str] = []
    for route in _route_order(prefer):
        try:
            if route == "local":
                want = _local_model()
                # Wan2.1-14B I2V（GGUF）可用时优先用它；效果仍须按清晰书页素材验收
                model = "wan14" if (want == "wan"
                                    and video_comfy.wan14_available()) else want
                if not video_comfy.model_files_present(model):
                    raise RuntimeError(f"{model} 权重不全")
                print(f"[video] 本地路线：{model}")
                # 视频要整卡：先让 Ollama 把 VLM/LLM 退出去，否则 ComfyUI 会 OOM。
                # 下一次翻页/问答请求时 Ollama 会自动把模型加载回来。
                from backend.agents import local_llm
                # Ollama 没起时两个模型各等 3 s 会白等 6 s；1 s 足够卸载
                freed = local_llm.unload(timeout=1.0)
                print(f"[video] 让出显存：{freed}")
                # 租约会先卸掉 TTS/ASR 再按需拉起 ComfyUI；预算不足抛
                # ResourceBusy，外层 catch 后自动降级到云端。
                with resource.gpu_lease("comfy", timeout=resource.VIDEO_WAIT_S):
                    resource.ensure_comfy(model)
                    # 生成可能超过 10 分钟；整个采样/下载阶段都必须保持 busy，
                    # 否则 ComfyUI 空转看门狗会在长任务中途把进程关掉。
                    with resource.comfy_job():
                        if model == "minimax":
                            # MiniMax ref2va 虽然自带音轨，但**不用它**：
                            # 声音一律来自 TTS（同一套音色、同一套安全审查、
                            # 同一套断句），模型自己配的音不可控且音色会跳。
                            # 走完统一混流，原音轨会被 -map 丢掉。
                            out = video_comfy.generate_minimax_video(
                                image_path, prompt, output_path=dest)
                        elif model == "wan14":
                            out = video_comfy.generate_comfy_video_14b(
                                image_path, prompt, output_path=dest,
                                seed=seed, length=frames)
                        else:
                            out = video_comfy.generate_comfy_video(
                                image_path, prompt, output_path=dest)
                    if audio_path and mux:
                        out = _mux_audio(out, audio_path, dest)
                    else:
                        # mux=False / 无 TTS：连试镜样片也不能保留模型原音轨。
                        out = _strip_audio(out, dest)
                    return out

            if route == "cloud":
                st = video_cloud.cloud_status()
                if not st["configured"]:
                    raise video_cloud.CloudNotConfigured(
                        f"cloud provider={st['provider']} 未配好")
                # 用户要求：视频走云端必须先确认（会产生按条计费）。
                from backend import cloud_guard
                _vm = video_cloud._env("VIDEO_CLOUD_MODEL", "i2v")
                if not cloud_guard.confirm_cloud(
                        "video", detail=f"（{st['provider']} / {_vm}）"):
                    raise cloud_guard.CloudDenied(
                        "云端视频未获授权，保留 TTS + 静态页")
                print("[video] ⚠ 本地路线不可用，切云端路线（注意计费）")
                # 本地负向词（anti-hand/画风排除项）随 prompt 一起到云端，
                # 三道防幻觉闸在云路不缺道。
                out = video_cloud.generate_cloud_video(
                    image_path, prompt, output_path=dest,
                    negative=video_comfy._negative_text())
                if audio_path and mux:
                    out = _mux_audio(out, audio_path, dest)
                else:
                    # 云端分支同样遵守 mux 参数：不带 TTS 就必须无声。
                    out = _strip_audio(out, dest)
                return out
        except Exception as exc:
            errors.append(f"{route}: {exc}")
            print(f"[video] {route} 不可用：{exc}")

    raise RuntimeError("所有视频路线都失败（只保留 TTS 音频）：\n  "
                       + "\n  ".join(errors))


def has_audio_track(path: str | Path) -> bool | None:
    """判断视频是否已经有音轨（用于决定要不要补混 TTS）。

    返回 True/False/None：None 表示**无法确认**（FFmpeg 缺失、超时、探测
    异常）。调用方不能把 None 当成“本来无声”——旧片补检曾因此在没有 TTS
    时跳过去音轨，直接把带模型原声的片子发布出去（F13）。
    """
    try:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        r = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True,
                           text=True, timeout=30)
        return "Audio:" in r.stderr
    except Exception as exc:
        print(f"[video] 音轨探测失败（{type(exc).__name__}）：{exc}")
        return None


def mux_audio_into(video: str | Path, audio: str | Path,
                   dest: str | Path | None = None) -> str:
    """对外暴露的混音入口（scheduler 补混 TTS 时用）。"""
    return _mux_audio(video, audio, dest)


def generate_scene_video(image_path: str | Path, prompt: str,
                         output_path: str | Path | None = None) -> str:
    """探索态场景视频：无 TTS，输出必须无声（模型自带环境声也会被移除）。"""
    return generate_page_video(image_path, prompt, audio_path=None,
                               output_path=output_path)


def describe() -> dict:
    """一行诊断信息，方便 README/日志里确认路由。"""
    from backend import max_trial
    st = local_status(refresh=True)
    return {
        "routes": _route_order(),
        "comfy_running": st["comfy_running"],
        "models": st["models"],
        "local_model": st["local_model"],
        "cloud_provider": st["cloud"]["provider"],
        "cloud_configured": st["cloud"]["configured"],
        "fps": VIDEO_FPS,
        "max_trial": max_trial.status(),
    }
