"""Max 试用模式：云端 dpsk 页理解 + wan2.6 场景动画（本次运行仅 1 条 ≤5 秒）。

为什么单独一个模块：
  - 开关是**后端进程级**的：投影端开机询问后调 POST /api/max/trial 打开，
    之后所有页理解/场景视频立刻按 Max 口径走，不用重启进程；
  - 硬约束集中在这里，不散落到各调用方：视频额度固定 1 条、时长上限 5 秒；
  - 默认关闭：不打开时完全保持原来的本地 Ollama / ComfyUI 路线。

env（.env / .env.example 均登记）：
  MAX_API_KEY          平台 Key（缺省回落 DEEPSEEK_API_KEY）
  MAX_API_BASE         平台根地址（缺省回落 DEEPSEEK_BASE_URL）
  MAX_VLM_MODEL        页理解模型，默认 deepseek-v4.1-flash（支持图像输入）
  MAX_VIDEO_MODEL      图生视频模型，默认 wan2.6-i2v-flash
  MAX_VIDEO_SECONDS    单条视频秒数（上限 5，超过按 5 处理）
  MAX_VIDEO_RESOLUTION 720P / 1080P（wan2.6-i2v-flash 不支持 480P，实测 720P 约 140 s）
  MAX_VIDEO_TIMEOUT_S  出片总超时
"""
from __future__ import annotations

import os
import threading
import time

from backend import cloud_guard
from backend.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL

# 严格约束：本进程单次运行只能生成一个视频。
VIDEO_LIMIT = 1
# 严格约束：单条视频不超过 5 秒（模型本身支持 2–15，这里只允许到 5）。
VIDEO_MAX_SECONDS = 5

_lock = threading.Lock()
_enabled = False
_enabled_at = 0.0
_videos_done = 0
_video_busy = False


class VideoQuotaExhausted(RuntimeError):
    """本次运行的视频额度已用完（或已有一条在生成）；调用方应降级为静态页。"""


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def api_key() -> str:
    return _env("MAX_API_KEY") or (DEEPSEEK_API_KEY or "").strip()


def api_base() -> str:
    base = (_env("MAX_API_BASE") or (DEEPSEEK_BASE_URL or "").strip()
            or "https://maas.qianwenaiapi.com")
    return base.rstrip("/")


def vlm_model() -> str:
    return _env("MAX_VLM_MODEL") or "deepseek-v4.1-flash"


def video_model() -> str:
    return _env("MAX_VIDEO_MODEL") or "wan2.6-i2v-flash"


def video_seconds() -> int:
    raw = _env("MAX_VIDEO_SECONDS")
    try:
        want = int(float(raw)) if raw else VIDEO_MAX_SECONDS
    except (TypeError, ValueError):
        want = VIDEO_MAX_SECONDS
    return max(1, min(VIDEO_MAX_SECONDS, want))


def video_resolution() -> str:
    return (_env("MAX_VIDEO_RESOLUTION") or "720P").upper()


def video_timeout_s() -> float:
    raw = _env("MAX_VIDEO_TIMEOUT_S")
    try:
        return max(60.0, float(raw)) if raw else 600.0
    except (TypeError, ValueError):
        return 600.0


def ready() -> bool:
    """Key 是否就位；没 Key 时开启会失败，但不会拦住正常阅读。"""
    return bool(api_key())


def is_on() -> bool:
    with _lock:
        return _enabled


def video_left() -> int:
    with _lock:
        used = _videos_done + (1 if _video_busy else 0)
        return max(0, VIDEO_LIMIT - used)


def begin_video() -> None:
    """出片前占位：同一时刻只允许一条，整次运行只允许一条。

    提交成功后才由 finish_video(True) 真正扣额度；网络错/400 不扣，
    避免"还没来得及生成就先把唯一额度烧掉"。
    """
    global _video_busy
    with _lock:
        if not _enabled:
            raise VideoQuotaExhausted("Max 试用模式未开启")
        if _video_busy:
            raise VideoQuotaExhausted("已有一条 Max 视频正在生成，稍等一下")
        if _videos_done >= VIDEO_LIMIT:
            raise VideoQuotaExhausted(
                "Max 试用：本次运行只能生成 1 条视频，已经用完了")
        _video_busy = True


def finish_video(ok: bool) -> None:
    """结束占位；ok=True（任务已受理）才计入额度。"""
    global _video_busy, _videos_done
    with _lock:
        if not _video_busy:
            return
        _video_busy = False
        if ok:
            _videos_done += 1
            print(f"[max] 视频额度已用 {_videos_done}/{VIDEO_LIMIT}（本次运行不再出片）")


def set_enabled(flag: bool) -> dict:
    global _enabled, _enabled_at
    if flag and not ready():
        return {"enabled": False,
                "reason": "未配置 MAX_API_KEY（或 DEEPSEEK_API_KEY）"}
    with _lock:
        changed = _enabled != bool(flag)
        _enabled = bool(flag)
        if _enabled and changed:
            _enabled_at = time.time()
    if _enabled and changed:
        # 开机询问已经拿到明确同意：本进程内 vlm/video 两类云端调用不再
        # 逐次弹终端确认（后端日志重定向下 input() 会直接 EOF）。
        cloud_guard.approve_for_session("vlm")
        cloud_guard.approve_for_session("video")
        print(f"[max] 进入 Max 试用模式：dpsk 页理解（{vlm_model()}）"
              f" + {video_model()} 场景视频（{video_seconds()}s，"
              f"本次运行仅 {VIDEO_LIMIT} 条）")
    elif changed:
        print("[max] 已退出 Max 试用模式，回到本地路线")
    return status()


def status() -> dict:
    with _lock:
        enabled = _enabled
        used = _videos_done
        busy = _video_busy
    return {
        "enabled": enabled,
        "ready": ready(),
        "vlm_model": vlm_model(),
        "video_model": video_model(),
        "video_limit": VIDEO_LIMIT,
        "video_used": used,
        "video_busy": busy,
        "video_left": max(0, VIDEO_LIMIT - used - (1 if busy else 0)),
        "video_seconds": video_seconds(),
        "video_resolution": video_resolution(),
        "api_base": api_base(),
        "enabled_at": _enabled_at,
    }
