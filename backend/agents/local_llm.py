"""本地 Ollama 模型编排：视频生成前让出显存。

16G 显存里「3B VLM 看图 + 7B LLM 写作」常驻；一旦要跑 Wan/MiniMax
视频，两块模型都必须先退出，否则 ComfyUI 直接 OOM。Ollama 的
`keep_alive: 0` 会立即卸载指定模型，下次对话请求时再自动加载。

只做显存让路，不做推理——推理在 vlm_story 里按本地优先、云端兜底。
"""
from __future__ import annotations

import httpx

from backend.config import (
    OLLAMA_BASE_URL, OLLAMA_LLM_MODEL, OLLAMA_VLM_MODEL,
)


def _models(extra: list[str] | None = None) -> list[str]:
    seen: list[str] = []
    for m in [OLLAMA_LLM_MODEL, OLLAMA_VLM_MODEL] + list(extra or []):
        if m and m not in seen:
            seen.append(m)
    return seen


def unload(extra: list[str] | None = None, timeout: float = 3.0) -> dict:
    """立即卸载本地对话模型，返回每个模型的卸载结果（失败不抛）。"""
    result: dict[str, str] = {}
    for model in _models(extra):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(f"{OLLAMA_BASE_URL}/api/generate",
                                   json={"model": model, "keep_alive": 0})
            result[model] = "unloaded" if resp.status_code < 400 else f"http {resp.status_code}"
        except Exception as exc:  # noqa: BLE001 - 卸载失败不该阻塞视频
            result[model] = f"error: {exc}"
    return result


def loaded(timeout: float = 2.0) -> list[dict]:
    """当前常驻模型（Ollama /api/ps），给 /api/resources 展示用。"""
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{OLLAMA_BASE_URL}/api/ps")
            resp.raise_for_status()
            return resp.json().get("models") or []
    except Exception:
        return []
