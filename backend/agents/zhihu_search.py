"""Bounded, read-only access to Zhihu search and hot list.

两条通道，顺序固定：

1. 官方 ``zhihu-cli``（已有凭证时最快）；
2. 知乎开放平台 HTTP API（CLI 不可用、凭证失效或被熔断时接管）。

两条通道返回结构一致（``Data.Items``，条目带 Title / ContentText / AuthorName / Url），
调用方不需要区分来源。CLI 认证失败会熔断一段时间，避免每次调用都白付一次子进程开销。
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import sys
import time

from .content_safety import check_text
from .zhihu_api import ApiUnavailable, api_available, cli_available, hot as api_hot, mark_cli_down, search as api_search
from .zhihu_credentials import repair_cli

_HOT_CACHE_TTL = 30 * 60
_hot_cache: tuple[float, list[dict]] | None = None
_ADULT_HOT_CUES = re.compile(
    r"股价|市值|财报|裁员|降息|通胀|地产|离婚|出轨|家暴|明星|绯闻|恋情|相亲|彩礼|暴跌|暴涨|基金|股票|期货|比特币|加密货币|选举|外交|战争|袭击|刑拘|判刑|逮捕|涉毒|酒驾|猝死|自杀|跳楼|网暴|内卷|职场|薪资|考研|考公|房价|烂尾|骗局"
)
_CURIOSITY_HOT_CUES = re.compile(
    r"为什么|为何|怎么|什么|如何|原理|设计|动物|植物|昆虫|古建|博物馆|天文|星空|太阳|月亮|自然|物理|化学|发明|机器|乐器|美食|建筑|海洋|化石|恐龙|地球|太空|科学|历史|文物|工艺|颜色|声音|天气|云|花|树|鸟|猫|狗|鱼|茶|咖啡"
)
_FALLBACK_INSPIRATIONS = (
    {
        "title": "为什么故宫屋檐上总排着一队小神兽？",
        "hint": "拍一拍古建筑屋檐、瓦当或雕塑细节",
        "tag": "古建冷知识",
        "url": "https://www.zhihu.com/search?type=content&q=%E5%B1%8B%E8%84%8A%E5%85%BD",
    },
    {
        "title": "老式打字机键盘为什么不按 ABC 顺序排？",
        "hint": "拍一拍机械按钮、键盘、表盘或旧物件",
        "tag": "发明原理",
        "url": "https://www.zhihu.com/search?type=content&q=%E6%89%93%E5%AD%97%E6%9C%BA%E9%94%AE%E7%9B%98",
    },
    {
        "title": "古代没有手表，石头日晷怎么看准时间？",
        "hint": "拍一拍公园里的日晷、标识或自然植物",
        "tag": "博物观察",
        "url": "https://www.zhihu.com/search?type=content&q=%E6%97%A5%E6%99%B7%E5%8E%9F%E7%90%86",
    },
)


class SearchUnavailable(Exception):
    """No backend details or credentials should be exposed to the browser."""

    def __init__(self, reason: str = "search_unavailable", *, auth: bool = False):
        super().__init__(reason)
        self.auth = auth


def cli_path() -> Path:
    override = os.getenv("POINTATLAS_ZHIHU_CLI")
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            raise SearchUnavailable("invalid_cli_path", auth=True)
        return candidate
    if sys.platform == "darwin":
        home = Path.home() / "Library/Application Support/zhihu-cli"
    elif sys.platform == "win32":
        home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ZhihuCLI"
    else:
        home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "zhihu-cli"
    home = Path(os.getenv("ZHIHU_CLI_HOME", str(home)))
    return home / "current" / ("zhihu-cli.exe" if sys.platform == "win32" else "zhihu-cli")


def _extract_hot_items(payload: object) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("Data") or payload.get("data") or {}
    if isinstance(data, list):
        return [i for i in data if isinstance(i, dict)]
    if isinstance(data, dict):
        for key in ("Items", "items", "List", "list"):
            val = data.get(key)
            if isinstance(val, list):
                return [i for i in val if isinstance(i, dict)]
    return []


async def _search_via_cli(query: str) -> list[dict]:
    try:
        timeout = max(1., min(30., float(os.getenv("POINTATLAS_ZHIHU_TIMEOUT", "10"))))
        proc = await asyncio.create_subprocess_exec(
            str(cli_path()), "search", "zhihu", "--query", query, "--count", "8",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except (OSError, ValueError) as exc:
        raise SearchUnavailable("cli_unavailable") from exc
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise SearchUnavailable("timeout") from exc
    try:
        result = json.loads(stdout)
        code = result.get("Code")
        if code == 20001:
            raise SearchUnavailable("cli_unauthorized", auth=True)
        if proc.returncode or code != 0:
            raise SearchUnavailable("search_unavailable")
        items = result["Data"]["Items"]
        if not isinstance(items, list):
            raise ValueError("items")
        return [i for i in items if isinstance(i, dict)][:8]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise SearchUnavailable("invalid_response") from exc


async def search_posts(query: str) -> list[dict]:
    """先走 CLI；CLI 不可用或凭证失效时退到开放平台 HTTP API。"""
    has_api = api_available()
    if cli_available():
        try:
            return await _search_via_cli(query)
        except SearchUnavailable as exc:
            if has_api:
                mark_cli_down(auth=exc.auth)
                if exc.auth:
                    # CLI 凭证库里可能是过期凭证：用当前可用的凭证修好它
                    await repair_cli()
            else:
                raise
    if not has_api:
        raise SearchUnavailable("search_unavailable", auth=True)
    try:
        return await api_search(query, count=8)
    except ApiUnavailable as exc:
        raise SearchUnavailable(str(exc), auth=exc.auth) from exc


async def _hot_via_cli(limit: int) -> list[dict]:
    timeout = max(2., min(8., float(os.getenv("POINTATLAS_ZHIHU_TIMEOUT", "6"))))
    try:
        proc = await asyncio.create_subprocess_exec(
            str(cli_path()), "hot", "--limit", str(limit),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except (OSError, ValueError) as exc:
        raise SearchUnavailable("cli_unavailable") from exc
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise SearchUnavailable("timeout") from exc
    if proc.returncode != 0:
        raise SearchUnavailable("hot_unavailable")
    try:
        raw = json.loads(stdout)
    except ValueError as exc:
        raise SearchUnavailable("invalid_response") from exc
    if isinstance(raw, dict) and raw.get("Code") == 20001:
        raise SearchUnavailable("cli_unauthorized", auth=True)
    return _extract_hot_items(raw)


async def fetch_hot_inspirations(limit: int = 3) -> list[dict]:
    """Fetch child-safe curiosity sparks from Zhihu Hot with 30-min cache and clean fallback."""
    global _hot_cache
    now = time.monotonic()
    if _hot_cache is not None and now - _hot_cache[0] < _HOT_CACHE_TTL:
        return [dict(item) for item in _hot_cache[1][:limit]]

    items: list[dict] = []
    has_api = api_available()
    if cli_available():
        try:
            items = await _hot_via_cli(20)
        except SearchUnavailable as exc:
            if has_api:
                mark_cli_down(auth=exc.auth)
                if exc.auth:
                    await repair_cli()
            items = []
    if not items and has_api:
        try:
            items = await api_hot(20)
        except ApiUnavailable:
            items = []

    picked: list[dict] = []
    for item in items:
        title = str(item.get("Title") or item.get("title") or "").strip()
        url = str(item.get("Url") or item.get("url") or "").strip()
        if not (8 <= len(title) <= 38) or not url.startswith("https://"):
            continue
        if _ADULT_HOT_CUES.search(title) or not _CURIOSITY_HOT_CUES.search(title):
            continue
        if check_text(title, age=7).action != "pass":
            continue
        picked.append({
            "title": title,
            "hint": "知乎今日热议 · 拍一拍身边的实物来探索",
            "tag": "知乎热榜灵感",
            "url": url,
        })
        if len(picked) >= limit:
            break

    seen = {p["title"] for p in picked}
    for fb in _FALLBACK_INSPIRATIONS:
        if len(picked) >= limit:
            break
        if fb["title"] not in seen:
            picked.append(dict(fb))
            seen.add(fb["title"])
    _hot_cache = (now, picked[:limit])
    return [dict(item) for item in picked[:limit]]
