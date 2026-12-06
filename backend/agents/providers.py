"""模型 provider 抽象（本地模型与 Ark 适配入口）。

现在只落地“本地 / Ark 兼容 chat”与预算/并发护栏；豆包文生图、Seedance
文生视频的 endpoint/字段待配置。当前默认
`LLM_PROVIDER=local`，完全走现有 Ollama/本地模型，不产生云费用。

env:
    LLM_PROVIDER=local|ark|auto
    ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
    ARK_API_KEY=...
    ARK_CHAT_MODEL=deepseek-v4.1-flash
    ARK_IMAGE_MODEL=...
    ARK_VIDEO_MODEL=...
"""
from __future__ import annotations

import os

import httpx

from backend import api_budget

ARK_BASE_URL = os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
ARK_API_KEY = os.getenv("ARK_API_KEY", "")
ARK_CHAT_MODEL = os.getenv("ARK_CHAT_MODEL", "")
ARK_IMAGE_MODEL = os.getenv("ARK_IMAGE_MODEL", "")
ARK_VIDEO_MODEL = os.getenv("ARK_VIDEO_MODEL", "")


class ProviderError(RuntimeError):
    pass


class ProviderNotConfigured(ProviderError):
    pass


class LocalChatProvider:
    name = "local"

    async def chat(self, question: str, context: str, *,
                   language: str = "zh") -> str:
        from backend.agents import vlm_story
        return await vlm_story.answer_question(
            question, context, language=language)


class ArkChatProvider:
    """OpenAI-compatible /chat/completions；DeepSeek Flash 也走这条。"""

    name = "ark"

    def __init__(self, base_url: str = "", api_key: str = "",
                 model: str = ""):
        self.base_url = (base_url or ARK_BASE_URL).rstrip("/")
        self.api_key = api_key or ARK_API_KEY
        self.model = model or ARK_CHAT_MODEL

    async def chat(self, question: str, context: str, *,
                   language: str = "zh") -> str:
        if not self.api_key or not self.model:
            raise ProviderNotConfigured("ARK_API_KEY / ARK_CHAT_MODEL 未配置")
        cost = api_budget.estimate("chat")
        rid = api_budget.LEDGER.reserve(cost, "ark_chat")
        try:
            async with api_budget.LIMITER.async_slot():
                async with httpx.AsyncClient(timeout=60) as client:
                    r = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {self.api_key}",
                                 "Content-Type": "application/json"},
                        json={
                            "model": self.model,
                            "messages": [
                                {"role": "system",
                                 "content": ("Answer in English, 1-2 sentences."
                                             if language == "en"
                                             else "用简体中文回答，1-2 句。")},
                                {"role": "user",
                                 "content": f"{context}\n\n{question}"},
                            ],
                            "temperature": 0.2,
                            "max_tokens": 220,
                        })
            if r.status_code != 200:
                raise ProviderError(f"Ark chat HTTP {r.status_code}: "
                                    f"{r.text[:200]}")
            data = r.json()
            api_budget.LEDGER.commit(rid, cost)
            return str(data["choices"][0]["message"]["content"]).strip()
        except Exception:
            api_budget.LEDGER.release(rid)
            raise


class ArkImageProvider:
    name = "ark-image"

    async def generate(self, prompt: str, *, size: str = "1024x1024") -> dict:
        if not (ARK_API_KEY and ARK_IMAGE_MODEL):
            raise ProviderNotConfigured("ARK_IMAGE_MODEL / ARK_API_KEY 未配置")
        # 文生图接口字段确认后在这里补 HTTP；先只做预算预扣和
        # 并发护栏，避免未确认字段的“假实现”被现场误用。
        cost = api_budget.estimate("image")
        rid = api_budget.LEDGER.reserve(cost, "ark_image")
        try:
            raise ProviderNotConfigured(
                "豆包文生图 endpoint 尚未配置；预算已预扣后释放")
        finally:
            api_budget.LEDGER.release(rid)


class ArkVideoProvider:
    name = "ark-video"

    async def generate(self, prompt: str, image_url: str = "",
                       *, duration_s: float = 5.0) -> dict:
        if not (ARK_API_KEY and ARK_VIDEO_MODEL):
            raise ProviderNotConfigured("ARK_VIDEO_MODEL / ARK_API_KEY 未配置")
        cost = api_budget.estimate("video_5s", max(1, int(duration_s / 5 + 0.99)))
        rid = api_budget.LEDGER.reserve(cost, "ark_video")
        try:
            raise ProviderNotConfigured(
                "Seedance endpoint 尚未配置；预算已预扣后释放")
        finally:
            api_budget.LEDGER.release(rid)


def chat_provider():
    want = os.getenv("LLM_PROVIDER", "local").strip().lower()
    if want == "local":
        return LocalChatProvider()
    if want == "ark":
        return ArkChatProvider()
    # auto：有 key 且有模型才走云，避免现场断网/未发 key 时把问答打挂。
    return (ArkChatProvider() if ARK_API_KEY and ARK_CHAT_MODEL
            else LocalChatProvider())


def status() -> dict:
    return {
        "llm_provider": chat_provider().name,
        "ark_key": bool(ARK_API_KEY),
        "chat_model": ARK_CHAT_MODEL,
        "image_model": ARK_IMAGE_MODEL or None,
        "video_model": ARK_VIDEO_MODEL or None,
        "budget": api_budget.LEDGER.snapshot(),
        "concurrency": api_budget.LIMITER.limit,
        "cost_table": api_budget.COST_TABLE,
    }
