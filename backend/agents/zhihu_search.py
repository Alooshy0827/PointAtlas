"""Bounded, read-only access to the installed official Zhihu CLI."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import sys
import time

from .content_safety import check_text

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


def cli_path() -> Path:
    override = os.getenv("POINTATLAS_ZHIHU_CLI")
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            raise SearchUnavailable("invalid_cli_path")
        return candidate
    if sys.platform == "darwin":
        home = Path.home() / "Library/Application Support/zhihu-cli"
    elif sys.platform == "win32":
        home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ZhihuCLI"
    else:
        home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "zhihu-cli"
    home = Path(os.getenv("ZHIHU_CLI_HOME", str(home)))
    return home / "current" / ("zhihu-cli.exe" if sys.platform == "win32" else "zhihu-cli")


async def search_posts(query: str) -> list[dict]:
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
        if proc.returncode or result.get("Code") != 0:
            raise SearchUnavailable("search_unavailable")
        items = result["Data"]["Items"]
        if not isinstance(items, list):
            raise ValueError("items")
        return [i for i in items if isinstance(i, dict)][:8]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise SearchUnavailable("invalid_response") from exc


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


async def fetch_hot_inspirations(limit: int = 3) -> list[dict]:
    """Fetch child-safe curiosity sparks from Zhihu Hot with 30-min cache and clean fallback."""
    global _hot_cache
    now = time.monotonic()
    if _hot_cache is not None and now - _hot_cache[0] < _HOT_CACHE_TTL:
        return [dict(item) for item in _hot_cache[1][:limit]]
    picked: list[dict] = []
    try:
        timeout = max(2., min(8., float(os.getenv("POINTATLAS_ZHIHU_TIMEOUT", "6"))))
        proc = await asyncio.create_subprocess_exec(
            str(cli_path()), "hot", "--limit", "20",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
        if proc.returncode == 0:
            raw = json.loads(stdout)
            for item in _extract_hot_items(raw):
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
    except Exception:
        pass
    seen = {p["title"] for p in picked}
    for fb in _FALLBACK_INSPIRATIONS:
        if len(picked) >= limit:
            break
        if fb["title"] not in seen:
            picked.append(dict(fb))
            seen.add(fb["title"])
    _hot_cache = (now, picked[:limit])
    return [dict(item) for item in picked[:limit]]
