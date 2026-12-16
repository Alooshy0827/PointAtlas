"""知乎开放平台 HTTP API 直连。

``zhihu-cli`` 不可用或凭证失效时，搜索、热榜与直答都退到这里。
返回结构与 CLI 对齐（``Data.Items`` / OpenAI 风格的 ``choices``），调用方不需要区分来源。

凭证由 :mod:`backend.agents.zhihu_credentials` 管理：
当前凭证失效时自动轮换到下一个候选并重试一次；额度耗尽不轮换（同账号共享额度池）。

同时提供 CLI 熔断：CLI 认证失败后短时间内不再尝试，直接走 HTTP，
避免每次调用都白付一次子进程开销。
"""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx

from .zhihu_credentials import current, note_invalid, note_quota_exhausted, note_valid

BASE = "https://developer.zhihu.com"
_SEARCH_URL = f"{BASE}/api/v1/content/zhihu_search"
_HOT_URL = f"{BASE}/api/v1/content/hot_list"
_CHAT_URL = f"{BASE}/v1/chat/completions"

# CLI 熔断：认证失败冷却久一些，普通故障短一些
_CLI_AUTH_TTL = 600.0
_CLI_ERROR_TTL = 60.0
_cli_down_until = 0.0


class ApiUnavailable(Exception):
    """HTTP 直连失败。auth=True 表示凭证问题，调用方据此决定是否熔断。"""

    def __init__(self, reason: str = "api_unavailable", *, auth: bool = False):
        super().__init__(reason)
        self.auth = auth


def cli_available() -> bool:
    return (not api_available()) or time.monotonic() >= _cli_down_until


def mark_cli_down(*, auth: bool = False) -> None:
    global _cli_down_until
    if not api_available():
        return
    _cli_down_until = time.monotonic() + (_CLI_AUTH_TTL if auth else _CLI_ERROR_TTL)


def reset_cli_state() -> None:
    global _cli_down_until
    _cli_down_until = 0.0


def api_available() -> bool:
    return bool(current())


def _headers(secret: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + secret,
        "X-Request-Timestamp": str(int(time.time())),
        "Content-Type": "application/json",
    }


def _usable(secret: str) -> bool:
    return bool(secret) and secret.isascii() and not any(c.isspace() for c in secret)


async def _get_once(url: str, params: dict, timeout: float, secret: str) -> dict:
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=3), trust_env=False, follow_redirects=False
        ) as client:
            response = await client.get(url, params=params, headers=_headers(secret))
            if response.status_code in (401, 403):
                raise ApiUnavailable("api_unauthorized", auth=True)
            response.raise_for_status()
            payload = response.json()
    except ApiUnavailable:
        raise
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        raise ApiUnavailable("api_unavailable") from exc
    if not isinstance(payload, dict):
        raise ApiUnavailable("invalid_response")
    code = payload.get("Code")
    if code == 20001:
        raise ApiUnavailable("api_unauthorized", auth=True)
    if code == 30002:
        note_quota_exhausted()
        raise ApiUnavailable("api_quota_exhausted")
    if code != 0:
        raise ApiUnavailable("api_error")
    return payload


async def _get(url: str, params: dict, timeout: float) -> dict:
    """Read-only requests share a single time and attempt budget, including credential rotation."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last: ApiUnavailable | None = None
    for attempt in range(2):
        secret = current()
        if not _usable(secret):
            raise ApiUnavailable("api_unconfigured", auth=True)
        try:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise last or ApiUnavailable("api_unavailable")
            payload = await _get_once(url, params, remaining if attempt else remaining * .75, secret)
        except ApiUnavailable as exc:
            last = exc
            if attempt:
                raise
            if exc.auth:
                note_invalid(secret)
                continue
            cause = exc.__cause__
            transient = isinstance(cause, (httpx.TimeoutException, httpx.ConnectError, TimeoutError))
            if isinstance(cause, httpx.HTTPStatusError):
                transient = 500 <= cause.response.status_code < 600
            if not transient or deadline - loop.time() <= .25:
                raise
            await asyncio.sleep(.2)
            continue
        note_valid(secret)
        return payload
    raise last or ApiUnavailable("api_unavailable")


def _items(payload: dict) -> list[dict]:
    data = payload.get("Data")
    if isinstance(data, dict):
        for key in ("Items", "items", "List", "list"):
            value = data.get(key)
            if isinstance(value, list):
                return [i for i in value if isinstance(i, dict)]
    if isinstance(data, list):
        return [i for i in data if isinstance(i, dict)]
    return []


async def search(query: str, count: int = 8, timeout: float = 10.0) -> list[dict]:
    """知乎搜索。返回的条目带 Title / ContentText / AuthorName / Url。"""
    payload = await _get(_SEARCH_URL, {"Query": query, "Count": max(1, min(10, count))}, timeout)
    return _items(payload)[:count]


async def hot(limit: int = 20, timeout: float = 8.0) -> list[dict]:
    """知乎热榜。返回的条目带 Title / Url / ThumbnailUrl / Summary。"""
    payload = await _get(_HOT_URL, {"Limit": max(1, min(30, limit))}, timeout)
    return _items(payload)[:limit]


async def _answer_once(prompt: str, model: str, timeout: float, secret: str) -> dict:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=3), trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(_CHAT_URL, json=body, headers=_headers(secret))
            if response.status_code in (401, 403):
                raise ApiUnavailable("api_unauthorized", auth=True)
            response.raise_for_status()
            payload = response.json()
        choice = payload["choices"][0]
        if not isinstance(choice, dict) or choice.get("finish_reason", "stop") != "stop":
            raise ValueError("incomplete response")
        raw = choice["message"]["content"]
        if not isinstance(raw, str):
            raise ValueError("expected text")
        raw = raw.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.S | re.I)
        result = json.loads(fenced.group(1) if fenced else raw)
        if not isinstance(result, dict):
            raise ValueError("expected object")
        return result
    except ApiUnavailable:
        raise
    except (httpx.HTTPError, TimeoutError, ValueError, IndexError, KeyError, TypeError) as exc:
        raise ApiUnavailable("api_unavailable") from exc


async def answer(prompt: str, model: str = "zhida-fast-1p5", timeout: float = 25.0) -> dict:
    """知乎直答。返回解析后的 JSON 对象（与 CLI 的 answer 一致）。"""
    last: ApiUnavailable | None = None
    for attempt in range(2):
        secret = current()
        if not _usable(secret):
            raise ApiUnavailable("api_unconfigured", auth=True)
        try:
            result = await _answer_once(prompt, model, timeout, secret)
        except ApiUnavailable as exc:
            last = exc
            if not exc.auth or attempt == 1:
                raise
            note_invalid(secret)
            continue
        note_valid(secret)
        return result
    raise last or ApiUnavailable("api_unavailable")
