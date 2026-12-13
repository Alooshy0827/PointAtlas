"""知乎开放平台凭证管理：多候选、失效轮换、CLI 凭证修复。

解决的问题：Access Secret 会过期、被撤销或被换掉。如果只认一个凭证，
一旦失效，搜索、热榜、直答与星球分类会同时瘫痪，而且没人知道该换哪个。

做法：

- **候选池**：``POINTATLAS_ZHIHU_ACCESS_SECRET``（首选）、
  ``POINTATLAS_ZHIHU_ACCESS_SECRETS``（逗号或空白分隔的备用）、
  ``ZHIHU_ACCESS_SECRET``（兜底）。顺序即优先级。
- **失效判定**：调额度自查接口（``GET /api/v1/quota``，不消耗业务额度），
  返回 20001 或 HTTP 401/403 即视为失效。
- **轮换**：当前凭证失效后切到下一个候选，并记住可用的那个。
- **CLI 修复**：``zhihu-cli`` 的凭证存在系统凭证库里。若它手里是失效凭证，
  用当前可用的凭证重写（经 stdin 传入，不进命令行参数，避免出现在进程列表里）。
- **额度耗尽不轮换**：同一账号下所有 Access Secret 共享同一个额度池，换凭证也没用。

凭证只存在内存与环境变量里，不写任何文件；对外只暴露掩码形式。
"""
from __future__ import annotations

import asyncio
import os
import time

import httpx

_QUOTA_URL = "https://developer.zhihu.com/api/v1/quota"
_PRIMARY = "POINTATLAS_ZHIHU_ACCESS_SECRET"
_POOL = "POINTATLAS_ZHIHU_ACCESS_SECRETS"
_FALLBACK = "ZHIHU_ACCESS_SECRET"

_VERIFY_TIMEOUT = 8.0
_CLI_REPAIR_TIMEOUT = 20.0

# 额度耗尽不轮换，但也没必要每次调用都重试
_quota_blocked_until = 0.0
_QUOTA_TTL = 120.0


def _split(raw: str) -> list[str]:
    return [part.strip() for part in raw.replace(",", " ").split() if part.strip()]


def candidates() -> list[str]:
    """按优先级去重后的候选凭证。"""
    found: list[str] = []
    for value in (_split(os.getenv(_PRIMARY, "")), _split(os.getenv(_POOL, "")), _split(os.getenv(_FALLBACK, ""))):
        for secret in value:
            if secret and secret not in found:
                found.append(secret)
    return found


_bad: set[str] = set()
_active: str = ""


def current() -> str:
    """当前使用的凭证；没有可用候选时返回空串。"""
    pool = candidates()
    if not pool:
        return ""
    if _active and _active in pool and _active not in _bad:
        return _active
    for secret in pool:
        if secret not in _bad:
            return secret
    return ""


def masked(secret: str) -> str:
    if not secret:
        return "<none>"
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}...{secret[-4:]}"


def note_invalid(secret: str) -> None:
    """标记失效并推进到下一个候选。"""
    if secret:
        _bad.add(secret)
    global _active
    _active = current()


def note_valid(secret: str) -> None:
    global _active
    if secret:
        _bad.discard(secret)
        _active = secret


def quota_blocked() -> bool:
    return time.monotonic() < _quota_blocked_until


def note_quota_exhausted() -> None:
    global _quota_blocked_until
    _quota_blocked_until = time.monotonic() + _QUOTA_TTL


async def verify(secret: str, timeout: float = _VERIFY_TIMEOUT) -> bool:
    """用额度自查接口验证凭证，不消耗业务额度。"""
    if not secret or not secret.isascii() or any(c.isspace() for c in secret):
        return False
    headers = {
        "Authorization": "Bearer " + secret,
        "X-Request-Timestamp": str(int(time.time())),
        "Content-Type": "application/json",
    }
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=3), trust_env=False, follow_redirects=False
        ) as client:
            response = await client.get(_QUOTA_URL, headers=headers)
        if response.status_code in (401, 403):
            return False
        response.raise_for_status()
        payload = response.json()
        return isinstance(payload, dict) and payload.get("Code") == 0
    except (httpx.HTTPError, TimeoutError, ValueError):
        # 网络故障不算凭证失效：宁可继续用当前凭证，也不要把好凭证误判掉
        return True


async def ensure_valid(timeout: float = _VERIFY_TIMEOUT) -> str:
    """确保手里有一个可用凭证；当前失效就轮换到下一个可用的。全部失效返回空串。"""
    for secret in candidates():
        if secret in _bad:
            continue
        if await verify(secret, timeout):
            note_valid(secret)
            return secret
        note_invalid(secret)
    return ""


async def repair_cli(timeout: float = _CLI_REPAIR_TIMEOUT) -> bool:
    """用当前可用凭证重写 zhihu-cli 的凭证库。成功返回 True。"""
    secret = current()
    if not secret:
        return False
    from .zhihu_search import cli_path  # 延迟导入，避免与 zhihu_search 循环依赖
    try:
        proc = await asyncio.create_subprocess_exec(
            str(cli_path()), "auth", "set", "--secret-stdin",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except (OSError, ValueError):
        return False
    try:
        await asyncio.wait_for(proc.communicate(secret.encode("utf-8")), timeout)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        return False
    return proc.returncode == 0


def status() -> dict:
    """诊断信息：只给掩码，不给明文。"""
    pool = candidates()
    return {
        "candidates": [masked(s) for s in pool],
        "active": masked(current()),
        "invalid": [masked(s) for s in pool if s in _bad],
        "quota_blocked": quota_blocked(),
    }
