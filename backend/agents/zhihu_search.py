"""Bounded, read-only access to Zhihu search and hot list.

两条通道，顺序固定：

1. 官方 ``zhihu-cli``（已有凭证时最快）；
2. 知乎开放平台 HTTP API（CLI 不可用、凭证失效或被熔断时接管）。

两条通道返回结构一致（``Data.Items``，条目带 Title / ContentText / AuthorName / Url），
调用方不需要区分来源。CLI 认证失败会熔断一段时间，避免每次调用都白付一次子进程开销。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from threading import Lock
import time

from .content_safety import check_text
from .zhihu_api import ApiUnavailable, api_available, cli_available, hot as api_hot, mark_cli_down, search as api_search
from .zhihu_credentials import repair_cli

_HOT_CACHE_TTL = 30 * 60
_hot_lock = asyncio.Lock()
# Public results only. Never store raw queries, account data or failed requests.
_post_cache: OrderedDict[bytes, tuple[float, bytes]] = OrderedDict()
_post_cache_lock = Lock()
_POST_TTL = 300
_POST_LIMIT = 128
_hot_cache: tuple[float, list[dict]] | None = None
_ADULT_HOT_CUES = re.compile(
    r"如何看待|如何评价|怎么评价|怎么看待|怎样评价|怎样看待|"
    r"遇难|身亡|死亡|伤亡|失联|受灾|灾情|救援|救灾|事故|坠机|坍塌|火灾|爆炸|级地震|已致\d+|最新进展|目前.{0,6}进展|值得关注|"
    r"股价|市值|财报|营收|利润|融资|并购|上市|IPO|竞标|订单|供应链|零部件|车企|销量|交付|关税|央行|美联储|汇率|利率|GDP|CPI|"
    r"裁员|降息|通胀|地产|楼市|房价|学区房|房贷|烂尾|骗局|基金|股票|期货|比特币|加密货币|A股|美股|港股|"
    r"离婚|出轨|家暴|婚恋|恋爱|相亲|彩礼|婆媳|明星|绯闻|恋情|饭圈|塌房|娱乐圈|网红|热搜|票房|直播带货|"
    r"选举|外交|战争|袭击|制裁|政坛|总统|总理|法案|刑拘|判刑|逮捕|涉毒|酒驾|猝死|自杀|跳楼|网暴|通报|起诉|维权|投诉|道歉|辟谣|"
    r"内卷|职场|薪资|工资|加班|跳槽|考研|考公|公务员|编制|退休|养老金|医保|社保|抑郁|焦虑|"
    r"比亚迪|丰田|本田|特斯拉|大众汽车|英伟达|马斯克|特朗普|拜登"
)
# 必须命中真实科普/博物/自然/历史/器物/生活奇思主题，绝不凭孤立的「如何/什么」放行成人时事
_CURIOSITY_TOPIC_CUES = re.compile(
    r"动物|植物|昆虫|恐龙|化石|海洋|鲸|海豚|鸟|鱼|猫|狗|蝴蝶|蜜蜂|蚂蚁|树|花|森林|蘑菇|猪笼草|"
    r"古建|故宫|博物馆|文物|青铜|编钟|瓷器|古琴|历史|古代|先秦|唐朝|宋朝|明朝|清朝|考古|汉字|诗词|"
    r"天文|星空|太阳|月亮|火星|行星|星座|银河|宇宙|太空|火箭|航天|空间站|地球|火山|冰川|岩石|矿物|"
    r"自然|天气|彩虹|闪电|云朵|雨|雪|风|物理|化学|光学|声学|力学|磁铁|电路|原理|发明|机械|齿轮|钟表|六分仪|日晷|打字机|留声机|"
    r"建筑|桥梁|榫卯|屋檐|屋脊兽|乐器|音乐|美术|颜色|声音|水果|蔬菜|食材|美食|面包|茶|咖啡|工艺|折纸"
)
_FALLBACK_INSPIRATIONS = (
    {
        "label": "屋脊兽",
        "title": "为什么故宫屋檐上总排着一队小神兽？",
        "hint": "拍一拍古建筑屋檐、瓦当或雕塑细节",
        "tag": "古建冷知识",
        "url": "https://www.zhihu.com/search?type=content&q=%E5%B1%8B%E8%84%8A%E5%85%BD",
    },
    {
        "label": "打字机键盘",
        "title": "老式打字机键盘为什么不按 ABC 顺序排？",
        "hint": "拍一拍机械按钮、键盘、表盘或旧物件",
        "tag": "发明原理",
        "url": "https://www.zhihu.com/search?type=content&q=%E6%89%93%E5%AD%97%E6%9C%BA%E9%94%AE%E7%9B%98",
    },
    {
        "label": "编钟",
        "title": "古代青铜编钟为什么同一口钟能敲出两种音高？",
        "hint": "拍一拍博物馆乐器、青铜器或金属纹饰",
        "tag": "博物观察",
        "url": "https://www.zhihu.com/search?type=content&q=%E7%BC%96%E9%92%9F%E4%B8%80%E9%92%9F%E5%8F%8C%E9%9F%B3",
    },
    {
        "label": "日晷",
        "title": "古代没有手表，石头日晷怎么看准时间？",
        "hint": "拍一拍公园里的日晷、标识或自然植物",
        "tag": "天文计时",
        "url": "https://www.zhihu.com/search?type=content&q=%E6%97%A5%E6%99%B7%E5%8E%9F%E7%90%86",
    },
    {
        "label": "六分仪",
        "title": "没有导航的年代，航海家怎么用六分仪在海上找方向？",
        "hint": "拍一拍望远镜、罗盘、刻度尺或科学仪器",
        "tag": "科学仪器",
        "url": "https://www.zhihu.com/search?type=content&q=%E5%85%AD%E5%88%86%E4%BB%AA%E5%8E%9F%E7%90%86",
    },
    {
        "label": "猪笼草",
        "title": "猪笼草明明不会动，小虫子怎么还是会滑进它的陷阱？",
        "hint": "拍一拍植物园里的奇特花草、叶片或果实",
        "tag": "自然奇观",
        "url": "https://www.zhihu.com/search?type=content&q=%E7%8C%AA%E7%AC%BC%E8%8D%89%E6%8D%95%E8%99%AB",
    },
)


def inspiration_label(title: str) -> str:
    """Only accept curated questions or a title from our filtered hot list."""
    for item in _FALLBACK_INSPIRATIONS:
        if title == item["title"]:
            return item["label"]
    if _hot_cache:
        for item in _hot_cache[1]:
            if title == item["title"]:
                return item["label"]
    return ""


def _hot_topic(title: str) -> str:
    """Prefer a concrete noun such as 蓝鲸 over an isolated 鲸 in a headline."""
    from .object_detail import question_search_terms, safe_open_noun

    terms = [term for term in question_search_terms(title, limit=8) if _CURIOSITY_TOPIC_CUES.search(term)]
    terms.extend(_CURIOSITY_TOPIC_CUES.findall(title))
    return max((safe_open_noun(term) for term in terms), key=len, default="")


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


@dataclass(slots=True)
class _PendingSearch:
    task: asyncio.Task[bytes]
    readers: int = 0


# A task may only be awaited in its own event loop. Completed public posts
# are shared across loops as immutable bytes, with a separate copy per reader.
_pending_searches: dict[tuple[asyncio.AbstractEventLoop, bytes], _PendingSearch] = {}


async def _load_posts(query: str, key: bytes) -> bytes:
    posts = await _fetch_posts(query)
    encoded = json.dumps(posts, ensure_ascii=False).encode("utf-8")
    if posts and len(encoded) <= 128 * 1024:
        with _post_cache_lock:
            _post_cache[key] = (time.monotonic() + _POST_TTL, encoded)
            _post_cache.move_to_end(key)
            if len(_post_cache) > _POST_LIMIT:
                _post_cache.popitem(last=False)
    return encoded


async def search_posts(query: str) -> list[dict]:
    key = hashlib.sha256(query.encode("utf-8")).digest()
    with _post_cache_lock:
        cached = _post_cache.get(key)
        if cached is not None:
            if time.monotonic() < cached[0]:
                _post_cache.move_to_end(key)
            else:
                del _post_cache[key]
                cached = None
    if cached is not None:
        return json.loads(cached[1])

    slot = (asyncio.get_running_loop(), key)
    pending = _pending_searches.get(slot)
    if pending is None or pending.task.done():
        # Keep the registry bounded even outside the HTTP service.
        if len(_pending_searches) >= _POST_LIMIT:
            return json.loads(await _load_posts(query, key))
        pending = _PendingSearch(asyncio.create_task(_load_posts(query, key)))
        _pending_searches[slot] = pending
    pending.readers += 1
    try:
        # wait() detaches a cancelled reader without cancelling the task or
        # reporting a later upstream failure as an unhandled shield exception.
        await asyncio.wait((pending.task,))
        return json.loads(pending.task.result())
    finally:
        pending.readers -= 1
        if not pending.readers:
            if _pending_searches.get(slot) is pending:
                del _pending_searches[slot]
            if not pending.task.done():
                # Drop the slot before cleanup so a retry gets a fresh worker.
                pending.task.cancel()
                await asyncio.shield(asyncio.gather(pending.task, return_exceptions=True))
            elif not pending.task.cancelled():
                # The last reader may have been cancelled as the worker failed.
                pending.task.exception()


async def _fetch_posts(query: str) -> list[dict]:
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
    async with _hot_lock:
        return await _fetch_hot_inspirations(limit)


async def _fetch_hot_inspirations(limit: int) -> list[dict]:
    global _hot_cache
    now = time.monotonic()
    if (_hot_cache is not None and now - _hot_cache[0] < _HOT_CACHE_TTL
            and len(_hot_cache[1]) >= limit):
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
        if _ADULT_HOT_CUES.search(title) or not _CURIOSITY_TOPIC_CUES.search(title):
            continue
        if check_text(title, age=7).action != "pass":
            continue
        label = await asyncio.to_thread(_hot_topic, title)
        if not label:
            continue
        picked.append({
            "label": label,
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
