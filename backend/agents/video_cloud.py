"""云端图生视频适配器（本地 OOM/未启动时的逃生通道）。

当前没有云 Key，所以这里只做两件事：
  1. 把请求/轮询/下载的骨架写好，配置齐了就能直接跑；
  2. 没配置时抛 CloudNotConfigured，由 video_router 跳过云端、只保留音频与静态页。

环境变量（写进 .env 即可，不要提交 Key）：
  VIDEO_CLOUD_PROVIDER = none | generic | dashscope
  VIDEO_CLOUD_API_KEY  = 你的 Key
  VIDEO_CLOUD_URL      = generic 提交任务的地址
  VIDEO_CLOUD_STATUS_URL = generic 轮询地址模板（含 {task_id} 最好）
  VIDEO_CLOUD_MODEL    = 模型名
  VIDEO_CLOUD_IMAGE_URL = 可公网访问的图片 URL（DashScope 某些账号要求；
                          不填则用 base64 data URI）
  VIDEO_CLOUD_TIMEOUT_S = 总超时，默认 600
  VIDEO_CLOUD_POLL_S    = 轮询间隔，默认 5

generic 接口约定（POST JSON）：
  请求：{"model","prompt","image_base64","image_mime","duration"}
  响应：{"video_url"} 直接给结果，或 {"task_id","status_url"} 异步任务；
        轮询返回 {"status":"succeeded","video_url"}。
本适配器只认这两个字段，接新厂商时改 _poll 的字段映射即可。
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path

import httpx

DASHSCOPE_SUBMIT = ("https://dashscope.aliyuncs.com/api/v1/services/"
                    "aigc/video-generation/video-synthesis")
DASHSCOPE_TASK = "https://dashscope.aliyuncs.com/api/v1/tasks/{task_id}"

TERMINAL_OK = {"succeeded", "success", "SUCCEEDED", "SUCCESS", "completed"}
TERMINAL_FAIL = {"failed", "error", "FAILED", "ERROR", "canceled", "CANCELED"}


class CloudNotConfigured(RuntimeError):
    """没填 provider / key / url 时抛这个，调用方据此降级。"""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def cloud_status() -> dict:
    from backend import max_trial
    if max_trial.is_on():
        # Max 试用：Key/地址都来自 MAX_*（或回落 DEEPSEEK_*），不看 VIDEO_CLOUD_*。
        return {"provider": "max", "key": max_trial.ready(), "url": True,
                "configured": max_trial.ready()}
    provider = _env("VIDEO_CLOUD_PROVIDER", "none").lower()
    key = bool(_env("VIDEO_CLOUD_API_KEY"))
    url = bool(_env("VIDEO_CLOUD_URL"))
    ok = provider in ("generic", "dashscope") and key and (url or provider == "dashscope")
    return {"provider": provider, "key": key, "url": url, "configured": ok}


def _mime(path: Path) -> str:
    return {".png": "image/png", ".webp": "image/webp"}.get(
        path.suffix.lower(), "image/jpeg")


def _image_data_uri(image_path: Path) -> str:
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{_mime(image_path)};base64,{b64}"


def _download(url: str, dest: Path, timeout: float = 120.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 直接写 dest 会在断网/超时时留下半截 mp4，播放端可能正好读到它并报错。
    # 先写 .part，确认非空后再原子替换；失败清掉临时文件。
    tmp = dest.with_name(dest.name + ".part")
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
        if tmp.stat().st_size <= 0:
            raise RuntimeError("云端视频下载为空")
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


def _headers() -> dict:
    key = _env("VIDEO_CLOUD_API_KEY")
    if not key:
        raise CloudNotConfigured(
            "未配置 VIDEO_CLOUD_API_KEY。请复制 .env.example 为 .env 并填入云厂商 Key；"
            "没有 Key 时 video_router 会跳过云端，只保留音频与静态页。")
    return {"Authorization": f"Bearer {key}"}


def _poll(url: str, dest: Path, headers: dict, timeout: float,
          interval: float) -> Path:
    start = time.time()
    while time.time() - start < timeout:
        r = httpx.get(url, headers=headers, timeout=30, follow_redirects=True)
        r.raise_for_status()
        data = r.json()
        # 兼容平铺与 output 嵌套
        body = data.get("output", data) if isinstance(data, dict) else {}
        status = str(body.get("status") or body.get("task_status") or "").lower()
        video_url = body.get("video_url") or body.get("url") or body.get("video")
        if video_url and status in TERMINAL_OK:
            return _download(video_url, dest)
        if status in TERMINAL_FAIL:
            msg = body.get("message") or body.get("error") or data
            raise RuntimeError(f"云端任务失败：{msg}")
        if video_url and not status:
            # 有些 generic 服务直接返回结果，不给 status
            return _download(video_url, dest)
        time.sleep(interval)
    raise TimeoutError(f"云端任务超时（{timeout:.0f}s）")


def _generate_generic(image_path: Path, prompt: str, dest: Path,
                      timeout: float, interval: float,
                      negative: str = "") -> Path:
    url = _env("VIDEO_CLOUD_URL")
    if not url:
        raise CloudNotConfigured(
            "未配置 VIDEO_CLOUD_URL（generic 提交地址）。")
    payload = {
        "model": _env("VIDEO_CLOUD_MODEL", "image-to-video"),
        "prompt": prompt,
        "image_base64": base64.b64encode(image_path.read_bytes()).decode("ascii"),
        "image_mime": _mime(image_path),
        "duration": int(float(_env("VIDEO_CLOUD_DURATION", "5"))),
    }
    if negative:
        payload["negative_prompt"] = negative
    r = httpx.post(url, json=payload, headers=_headers(), timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"云端提交失败 [{r.status_code}]：{r.text[:300]}")
    data = r.json()
    video_url = data.get("video_url") or data.get("url")
    if video_url:
        return _download(video_url, dest)

    task_id = data.get("task_id") or data.get("id")
    if not task_id:
        raise RuntimeError(f"云端响应缺少 task_id/video_url：{data}")
    status_url = (data.get("status_url")
                  or _env("VIDEO_CLOUD_STATUS_URL")
                  or url.rstrip("/") + f"/{task_id}")
    status_url = status_url.replace("{task_id}", str(task_id))
    return _poll(status_url, dest, _headers(), timeout, interval)


def _generate_dashscope(image_path: Path, prompt: str, dest: Path,
                        timeout: float, interval: float,
                        negative: str = "") -> Path:
    """阿里云百炼 DashScope 异步图生视频（Wan 系列）。"""
    model = _env("VIDEO_CLOUD_MODEL", "wanx2.1-i2v-turbo")
    image_url = _env("VIDEO_CLOUD_IMAGE_URL") or _image_data_uri(image_path)
    params = {
        "resolution": _env("VIDEO_CLOUD_RESOLUTION", "720P"),
        "duration": int(float(_env("VIDEO_CLOUD_DURATION", "5"))),
    }
    if negative:
        # wanx 系列原生支持负向词：anti-hand/画风排除词必须跟到云端，
        # 否则本地防幻觉三道闸（构图锁+负向词+VLM规则）在云路缺一道。
        params["negative_prompt"] = negative
    payload = {
        "model": model,
        "input": {"prompt": prompt, "img_url": image_url},
        "parameters": params,
    }
    headers = _headers()
    headers["X-DashScope-Async"] = "enable"
    r = httpx.post(DASHSCOPE_SUBMIT, json=payload, headers=headers, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"DashScope 提交失败 [{r.status_code}]：{r.text[:300]}")
    task_id = (r.json().get("output") or {}).get("task_id")
    if not task_id:
        raise RuntimeError(f"DashScope 响应缺少 task_id：{r.text[:300]}")
    return _poll(DASHSCOPE_TASK.format(task_id=task_id), dest, headers,
                 timeout, interval)


def _max_payload(prompt: str, image_uri: str, negative: str = "") -> dict:
    """Max 试用（wan2.6-i2v-flash）的请求体；时长/分辨率由 max_trial 统一收口。

    prompt_extend 关掉：它会把"只做一个动作"的绘本提示词改写成多镜头长描述，
    角色容易被整只重画；watermark 关闭，画面由投影端直接叠加。
    """
    from backend import max_trial
    params = {
        "resolution": max_trial.video_resolution(),
        "duration": max_trial.video_seconds(),
        "prompt_extend": False,
        "watermark": False,
    }
    if negative:
        params["negative_prompt"] = negative
    return {
        "model": max_trial.video_model(),
        "input": {"prompt": prompt, "img_url": image_uri},
        "parameters": params,
    }


def _generate_max(image_path: Path, prompt: str, dest: Path,
                  timeout: float, interval: float,
                  negative: str = "") -> Path:
    """Max 试用：千问AI平台 wan2.6-i2v-flash，base64 首帧 + 异步任务轮询。

    严格约束在 max_trial 里：整次运行只允许 1 条视频、时长 ≤5 秒。
    额度和"正在生成"占位在**提交前**检查，提交成功才扣额度——
    4xx/网络错误不消耗唯一的那一次机会。
    """
    from backend import max_trial
    if not max_trial.ready():
        raise CloudNotConfigured("Max 试用缺少 MAX_API_KEY")
    base = max_trial.api_base().rstrip("/")
    submit_url = (f"{base}/api/v1/services/aigc/"
                  "video-generation/video-synthesis")
    task_url = f"{base}/api/v1/tasks/{{task_id}}"
    headers = {"Authorization": f"Bearer {max_trial.api_key()}",
               "X-DashScope-Async": "enable"}
    payload = _max_payload(prompt, _image_data_uri(image_path), negative)
    max_trial.begin_video()
    ok = False
    task_id = ""
    try:
        r = httpx.post(submit_url, json=payload, headers=headers, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"Max 视频提交失败 [{r.status_code}]：{r.text[:300]}")
        task_id = str((r.json().get("output") or {}).get("task_id") or "")
        if not task_id:
            raise RuntimeError(f"Max 视频响应缺少 task_id：{r.text[:300]}")
        ok = True
        print(f"[max] 出片任务 {task_id}：{payload['parameters']['duration']}s "
              f"{payload['parameters']['resolution']}")
    finally:
        max_trial.finish_video(ok)
    return _poll(task_url.format(task_id=task_id), dest, headers,
                 timeout, interval)


def generate_cloud_video(image_path: str | Path, prompt: str,
                         output_path: str | Path | None = None,
                         negative: str = "") -> str:
    """按 VIDEO_CLOUD_PROVIDER 生成视频；未配置时抛 CloudNotConfigured。

    Max 试用模式打开时强制走 wan2.6-i2v-flash（不看 VIDEO_CLOUD_PROVIDER），
    且受"本次运行仅 1 条 ≤5 秒"的额度约束。

    negative：负向词（anti-hand/画风排除项），wanx/generic 均支持；
    为空时从环境变量 VIDEO_CLOUD_NEGATIVE 读，都没有则不传。"""
    from backend import max_trial
    provider = _env("VIDEO_CLOUD_PROVIDER", "none").lower()
    if max_trial.is_on():
        provider = "max"
    if provider in ("", "none", "off"):
        raise CloudNotConfigured(
            "VIDEO_CLOUD_PROVIDER=none。要用云视频请设置 provider、Key 与 URL。")

    image_path = Path(image_path)
    if not image_path.exists():
        raise FileNotFoundError(image_path)
    if output_path is None:
        from backend.config import OUTPUT_DIR
        output_path = Path(OUTPUT_DIR) / f"{image_path.stem}_cloud.mp4"
    dest = Path(output_path)

    if not negative:
        negative = _env("VIDEO_CLOUD_NEGATIVE")
    if provider == "max":
        timeout = max_trial.video_timeout_s()
        interval = float(_env("VIDEO_CLOUD_POLL_S", "5"))
        return str(_generate_max(image_path, prompt, dest, timeout, interval,
                                 negative=negative))

    timeout = float(_env("VIDEO_CLOUD_TIMEOUT_S", "600"))
    interval = float(_env("VIDEO_CLOUD_POLL_S", "5"))

    if provider == "generic":
        return str(_generate_generic(image_path, prompt, dest, timeout, interval,
                                     negative=negative))
    if provider == "dashscope":
        return str(_generate_dashscope(image_path, prompt, dest, timeout, interval,
                                       negative=negative))
    raise CloudNotConfigured(f"未知 VIDEO_CLOUD_PROVIDER：{provider}")
