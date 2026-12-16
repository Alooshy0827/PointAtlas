"""印章星球：定义与分类。

分类链路：

1. **规则**：本地关键词表，永远可用，不依赖任何凭证；
2. **知乎搜索**：规则判不出来时，用知乎开放平台的搜索接口查这个物品，
   拿真实检索结果的标题与正文片段重新计分；
3. 都判不出来就留在「迷雾星球」，不阻塞任何功能。

凭证由 :mod:`backend.agents.zhihu_credentials` 管理：失效会自动轮换到下一个候选。

直答模型（zhida）不参与分类：它的额度池很小，而且已经被讲解链路占满。
"""
from __future__ import annotations

import asyncio

from .zhihu_api import ApiUnavailable, api_available, search as api_search

PLANETS: tuple[dict, ...] = (
    {
        "id": "animal",
        "name": "动物星球",
        "hint": "会跑会飞会爬的",
        "color": "#e8a35c",
        "goal": 6,
        "terms": (
            "蝉", "虫", "鸟", "鱼", "猫", "狗", "兽", "蝶", "蜂", "蛙", "蛇", "龟", "兔", "马", "牛", "羊",
            "猪", "鸡", "鸭", "鹅", "象", "猴", "虎", "狮", "狼", "熊", "鹿", "鲸", "豚", "虾", "蟹", "贝",
            "螺", "蚂蚁", "蜘蛛", "蜻蜓", "螳螂", "萤火虫", "恐龙", "化石", "骨骼", "羽毛", "卵", "蛋", "巢",
            "蜕", "蛹", "幼虫", "成虫",
        ),
    },
    {
        "id": "plant",
        "name": "植物星球",
        "hint": "长在地上和枝头的",
        "color": "#7fb069",
        "goal": 6,
        "terms": (
            "花", "草", "树", "叶", "根", "茎", "果", "种子", "莲", "蓬", "竹", "松", "梅", "兰", "菊",
            "桃", "李", "杏", "梨", "苹果", "香蕉", "西瓜", "葡萄", "草莓", "蘑菇", "菌", "苔", "蕨",
            "稻", "麦", "豆", "瓜", "藤", "芽", "苗", "枝", "树干", "年轮", "花瓣", "花粉",
        ),
    },
    {
        "id": "space",
        "name": "太空星球",
        "hint": "抬头就能看见的远方",
        "color": "#6c80c4",
        "goal": 6,
        "terms": (
            "星", "月", "太阳", "火星", "宇宙", "火箭", "卫星", "宇航", "航天", "陨石", "彗星", "银河",
            "行星", "黑洞", "望远镜", "空间站", "登月", "流星", "星座", "星云", "地球",
        ),
    },
    {
        "id": "build",
        "name": "建筑星球",
        "hint": "人盖出来的东西",
        "color": "#c98b6b",
        "goal": 6,
        "terms": (
            "屋", "房", "楼", "塔", "桥", "墙", "门", "窗", "柱", "瓦", "砖", "脊", "寺", "庙", "宫",
            "殿", "城", "碑", "钟", "亭", "阁", "廊", "台阶", "屋檐", "斗拱", "拱", "檐", "梁", "榫",
            "卯", "石狮", "门墩", "照壁",
        ),
    },
    {
        "id": "nature",
        "name": "自然星球",
        "hint": "山水云雨和石头",
        "color": "#5fa8a0",
        "goal": 6,
        "terms": (
            "石", "岩", "山", "水", "河", "湖", "海", "泉", "瀑", "云", "雨", "雪", "雷", "电", "风",
            "雾", "霜", "虹", "火", "冰", "沙", "土", "泥", "矿", "晶", "钟乳", "火山", "地震", "潮",
            "浪", "沙滩", "泥土", "岩石", "水滴",
        ),
    },
    {
        "id": "life",
        "name": "生活星球",
        "hint": "每天都会用到的小东西",
        "color": "#d9a441",
        "goal": 6,
        "terms": (
            "车", "船", "机", "钟", "表", "灯", "杯", "碗", "盘", "筷", "勺", "锅", "刀", "书", "笔",
            "纸", "墨", "棋", "琴", "鼓", "笛", "相机", "电脑", "电话", "电视", "冰箱", "洗衣机", "鞋",
            "帽", "衣", "伞", "锁", "钥", "镜", "梳", "皂", "刷", "票", "卡", "钱", "币", "邮票", "章",
            "晷", "秤", "算盘", "钥匙", "纽扣", "拉链", "电池", "磁铁",
        ),
    },
    # 花时记美术包接入的七颗星球：24 花信 + 六大功效分组。
    # 归属由前端内容库（pointatlas-home/src/data/flower-library.js）决定，
    # 这里不设关键词表，分类规则与搜索链路都不会把它们判进来。
    {
        "id": "huaxin",
        "name": "花信星球",
        "hint": "二十四番花信风",
        "color": "#d98aa5",
        "goal": 24,
        "terms": (),
    },
    {
        "id": "qingre",
        "name": "清热星球",
        "hint": "清热类的花",
        "color": "#4f9d8b",
        "goal": 8,
        "terms": (),
    },
    {
        "id": "liqi",
        "name": "理气星球",
        "hint": "理气类的花",
        "color": "#8fa0d9",
        "goal": 8,
        "terms": (),
    },
    {
        "id": "huoxue",
        "name": "活血星球",
        "hint": "活血类的花",
        "color": "#c9667a",
        "goal": 8,
        "terms": (),
    },
    {
        "id": "zhixue",
        "name": "止血星球",
        "hint": "止血类的花",
        "color": "#9a8f6b",
        "goal": 8,
        "terms": (),
    },
    {
        "id": "zhike",
        "name": "止咳星球",
        "hint": "止咳平喘类的花",
        "color": "#6fa3c7",
        "goal": 8,
        "terms": (),
    },
    {
        "id": "anshen",
        "name": "安神星球",
        "hint": "养心安神类的花",
        "color": "#9b86c9",
        "goal": 8,
        "terms": (),
    },
)

UNKNOWN = {
    "id": "unknown",
    "name": "迷雾星球",
    "hint": "还没认出来属于哪里",
    "color": "#9aa7b8",
    "goal": 0,
    "terms": (),
}

_MAX_LABEL = 40
_MAX_LABELS = 24
_SEARCH_COUNT = 5
_SEARCH_TIMEOUT = 10.0
_SEARCH_CONCURRENCY = 4
_CACHE_LIMIT = 400

# 同一枚印章只查一次：搜索额度按天计，没必要重复消耗
_search_cache: dict[str, str] = {}


def public_planets() -> list[dict]:
    """给前端的星球定义，不含关键词表。"""
    return [
        {k: v for k, v in planet.items() if k != "terms"}
        for planet in (*PLANETS, UNKNOWN)
    ]


def planet_by_id(planet_id: str) -> dict:
    for planet in (*PLANETS, UNKNOWN):
        if planet["id"] == planet_id:
            return planet
    return UNKNOWN


def _score(text: str, planet: dict) -> int:
    return sum(len(term) for term in planet["terms"] if term and term in text)


def _best_planet(text: str) -> str:
    """命中词越长越具体，按命中词长度之和计分；同分取靠前的星球。"""
    if not text:
        return UNKNOWN["id"]
    best = UNKNOWN["id"]
    best_score = 0
    for planet in PLANETS:
        score = _score(text, planet)
        if score > best_score:
            best_score = score
            best = planet["id"]
    return best


def classify_rules(label: str) -> str:
    return _best_planet((label or "").strip())


def search_available() -> bool:
    return api_available()


async def _classify_with_search(label: str) -> str:
    """用真实检索结果判定：标题权重高于正文，标题里的词更贴近物品本身。"""
    if label in _search_cache:
        return _search_cache[label]
    try:
        items = await api_search(label, count=_SEARCH_COUNT, timeout=_SEARCH_TIMEOUT)
    except ApiUnavailable:
        items = []
    title_text = " ".join(str(item.get("Title") or "") for item in items)
    body_text = " ".join(str(item.get("ContentText") or "")[:400] for item in items)
    best = UNKNOWN["id"]
    best_score = 0
    for planet in PLANETS:
        score = _score(title_text, planet) * 2 + _score(body_text, planet)
        if score > best_score:
            best_score = score
            best = planet["id"]
    if len(_search_cache) >= _CACHE_LIMIT:
        _search_cache.clear()
    _search_cache[label] = best
    return best


async def classify_labels(labels: list[str], *, before_search=None, search_gate=None) -> dict[str, dict]:
    """返回 {label: {"planet": id, "source": "rules" | "zhihu_search"}}。"""
    cleaned: list[str] = []
    for raw in labels:
        text = (raw or "").strip()[:_MAX_LABEL]
        if text and text not in cleaned:
            cleaned.append(text)
        if len(cleaned) >= _MAX_LABELS:
            break

    result = {label: {"planet": classify_rules(label), "source": "rules"} for label in cleaned}
    if not search_available():
        return result

    pending = [label for label in cleaned if result[label]["planet"] == UNKNOWN["id"]]
    if not pending:
        return result

    # Admit a batch atomically before any external work. Existing classifications
    # and labels resolved by local rules do not consume the search budget.
    cached = {label: _search_cache[label] for label in pending if label in _search_cache}
    if before_search is not None:
        before_search(len(pending) - len(cached))
    gate = asyncio.Semaphore(_SEARCH_CONCURRENCY)

    async def resolve(label: str) -> None:
        # The bounded cache may be cleared while this batch is running.
        if label in cached:
            planet = cached[label]
        else:
            async with gate:
                if search_gate is None:
                    planet = await _classify_with_search(label)
                else:
                    async with search_gate:
                        planet = await _classify_with_search(label)
        if planet != UNKNOWN["id"]:
            result[label] = {"planet": planet, "source": "zhihu_search"}

    await asyncio.gather(*(resolve(label) for label in pending))
    return result
