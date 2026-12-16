"""户外藏宝图。路线由项目策划，出处与摘录只取自知乎检索结果。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from hashlib import sha256
import html
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from backend.explore_settings import DATA_DIR
from .content_safety import check_text, contains_private_disclosure
from .object_detail import _public_noun_groups, keywords
from .planets import classify_rules
from .source_match import IRRELEVANT, PSEUDOSCIENCE, SCIENCE, SHOPPING_TITLE
from .zhihu_search import SearchUnavailable, _ADULT_HOT_CUES, search_posts


ROUTES = (
    {"id": "city-engineering", "name": "城市隐藏工程", "scene": "小区楼下 / 人行道 / 天桥",
     "hint": "每天路过却藏着硬核科学的小机关", "color": "#4f7ab8"},
    {"id": "old-eaves", "name": "街角古建密码", "scene": "公园亭台 / 老街 / 寺庙 / 博物馆外檐",
     "hint": "从大门到屋脊，找找古人留下的小巧思", "color": "#c98b6b"},
    {"id": "plant-mechanisms", "name": "植物隐形机关", "scene": "公园步道 / 小区绿化带 / 湖边",
     "hint": "看看叶脉、水珠和果球里藏着什么", "color": "#7fb069"},
    {"id": "micro-nature", "name": "草木微观察", "scene": "树干低处 / 灌木花坛 / 雨后石阶",
     "hint": "放慢脚步，沿着树皮和草丛找线索", "color": "#5fa8a0"},
)

TREASURES = (
    {
        "id": "eng-manhole", "route_id": "city-engineering", "target": "圆形井盖",
        "aliases": ["井盖", "下水道井盖", "马路井盖", "铸铁井盖", "窨井盖"],
        "planet": "life", "difficulty": 1,
        "where_to_find": "小区楼下道路或街边人行道旁",
        "spot_tip": "找一块铸铁圆井盖，观察边缘一圈防滑花纹和撬孔，注意它为什么没有尖角",
        "mission_prompt": "几乎每天都会踩过井盖，为什么马路上的井盖大多做成圆形而不是方形？下楼找一块圆井盖拍下来，验证知乎答主的几何秘密！",
        "zhihu_query": "为什么 下水道 井盖 都是 圆形 科普",
    },
    {
        "id": "eng-tactile-paving", "route_id": "city-engineering", "target": "盲道地砖",
        "aliases": ["盲道", "盲道砖", "导盲砖", "提示盲道", "行进盲道"],
        "planet": "life", "difficulty": 1,
        "where_to_find": "人行道、地铁口或公交站前",
        "spot_tip": "找找看盲道上的两种凸起：长条纹（直行）和圆点点（拐弯或路口提示）",
        "mission_prompt": "人行道上亮黄色的盲道藏着两套“脚底密码”——出门找一处同时有长条和圆点的盲道拍下来看看吧！",
        "zhihu_query": "盲道 条纹 圆点 区别 原理 科普",
    },
    {
        "id": "eng-road-stud", "route_id": "city-engineering", "target": "反光道钉",
        "aliases": ["道钉", "马路猫眼", "突起路标", "反光路钉", "路面反光钉"],
        "planet": "life", "difficulty": 2,
        "where_to_find": "路口斑马线边、小区车库坡道或非机动车道分界线",
        "spot_tip": "注意贴在地面上的小方块，侧面的反光片里像有很多微小三棱镜",
        "mission_prompt": "马路边的“猫眼道钉”不用插电，为什么晚上车灯一照就亮得像星星？白天出门找一颗拍下来认识它！",
        "zhihu_query": "马路 反光 道钉 猫眼 不用电 发光 原理",
    },
    {
        "id": "eng-expansion-joint", "route_id": "city-engineering", "target": "桥梁伸缩缝",
        "aliases": ["伸缩缝", "桥面伸缩缝", "锯齿缝", "天桥伸缩缝", "梳齿板"],
        "planet": "build", "difficulty": 2,
        "where_to_find": "人行天桥、公园小桥桥头或商场连廊地面",
        "spot_tip": "找桥面两端像两排拉链或梳齿一样互相咬合的金属缝隙",
        "mission_prompt": "修得结结实实的桥，为什么要故意切开一道金属锯齿缝？走上天桥或公园小桥拍下这道“防裂机关”！",
        "zhihu_query": "桥梁 伸缩缝 为什么 锯齿 热胀冷缩 科普",
    },
    {
        "id": "build-ridge-beast", "route_id": "old-eaves", "target": "屋脊兽",
        "aliases": ["脊兽", "檐角走兽", "仙人走兽", "吻兽", "吻脊兽"],
        "planet": "build", "difficulty": 2,
        "where_to_find": "公园古亭、老街牌楼、寺庙或博物馆屋檐翘角",
        "spot_tip": "抬头数一数屋檐斜脊上排成一队的小神兽，看看领头的是不是骑凤仙人",
        "mission_prompt": "古建筑屋檐上排队的小神兽，最早其实是为了罩住大铁钉防漏雨！抬头找一处古亭屋檐拍下它们吧！",
        "zhihu_query": "中国 古建筑 屋脊兽 作用 顺序 为什么",
    },
    {
        "id": "build-dougong", "route_id": "old-eaves", "target": "斗拱",
        "aliases": ["斗栱", "古建筑斗拱", "榫卯斗拱", "屋檐斗拱"],
        "planet": "build", "difficulty": 2,
        "where_to_find": "公园亭子、仿古牌楼、古寺或博物馆檐下柱顶",
        "spot_tip": "抬头看柱子和屋顶交界处，像积木一样层层往外挑出的木块组合",
        "mission_prompt": "不用一根铁钉，几块木头咬合在一起怎么托起沉重的屋顶还能抗震？找一处屋檐下的斗拱拍下来瞧瞧！",
        "zhihu_query": "古建筑 斗拱 不用钉子 抗震 原理 科普",
    },
    {
        "id": "build-drum-stone", "route_id": "old-eaves", "target": "抱鼓石",
        "aliases": ["门墩", "门枕石", "石门墩", "石狮子门墩", "门鼓石"],
        "planet": "build", "difficulty": 2,
        "where_to_find": "老宅院门口、古街商铺、祠堂或传统园林大门两侧",
        "spot_tip": "看大门左右两边压在门框下的石雕圆鼓或方墩，留心上面的浮雕纹样",
        "mission_prompt": "传统大门两侧的抱鼓石不只是装饰，它其实是防木门被吹歪的“超级配重块”！去老街或园林门口找一对拍下来！",
        "zhihu_query": "抱鼓石 门墩 作用 为什么 放在门口",
    },
    {
        "id": "build-sundial", "route_id": "old-eaves", "target": "日晷",
        "aliases": ["赤道日晷", "地平日晷", "古代日晷", "晷针", "太阳钟"],
        "planet": "life", "difficulty": 3,
        "where_to_find": "公园广场、科技馆/博物馆庭院或大学校园里",
        "spot_tip": "注意看石盘是不是斜着放的，中间那根金属晷针是不是正对着北方",
        "mission_prompt": "古人看太阳影子就能知道几点钟！找一座公园或广场里的日晷拍下来，看看晷针的影子此刻指向哪里！",
        "zhihu_query": "日晷 原理 为什么 倾斜 纬度 科普",
    },
    {
        "id": "plant-ginkgo", "route_id": "plant-mechanisms", "target": "银杏叶",
        "aliases": ["银杏", "银杏树叶", "白果叶", "银杏树"],
        "planet": "plant", "difficulty": 1,
        "where_to_find": "城市行道树旁、公园草坪或校园林荫道",
        "spot_tip": "捡或拍一片扇形叶子，对着光看它根部放射出的“二叉分枝平行叶脉”",
        "mission_prompt": "银杏和恐龙生活在同一个时代，它的叶脉不像普通树叶那样织成网！出门找一片银杏叶凑近拍拍它的叶脉吧！",
        "zhihu_query": "银杏叶 为什么 扇形 活化石 叶脉 科普",
    },
    {
        "id": "plant-lotus-leaf", "route_id": "plant-mechanisms", "target": "荷叶",
        "aliases": ["莲叶", "荷花叶", "水珠荷叶", "睡莲叶"],
        "planet": "plant", "difficulty": 2,
        "where_to_find": "公园荷花池、水景塘边或植物园水池",
        "spot_tip": "观察叶面粉粉的哑光质感，如果叶面有水珠，看看水珠是不是滚圆不散开",
        "mission_prompt": "为什么荷叶从泥塘里长出来却一尘不染、水珠落上去会滚成银珠？去公园水边找一片荷叶近距离观察拍下来！",
        "zhihu_query": "荷叶 为什么 不沾水 疏水 原理 科普",
    },
    {
        "id": "plant-sycamore-ball", "route_id": "plant-mechanisms", "target": "梧桐果球",
        "aliases": ["悬铃木果球", "法国梧桐果", "法桐毛球", "悬铃木", "法国梧桐", "法桐果球"],
        "planet": "plant", "difficulty": 1,
        "where_to_find": "城市林荫道、老街行道树枝头或树下草地",
        "spot_tip": "抬头找挂在枝头一串串毛茸茸的小圆球，看看它是一个单球还是两个成串",
        "mission_prompt": "马路边常见的法国梧桐为什么会结满毛茸茸的小圆球？每个毛球里居然藏着几百把“迷你降落伞”，出门找一颗拍下来！",
        "zhihu_query": "法国梧桐 悬铃木 果球 飘絮 种子 原理",
    },
    {
        "id": "plant-moss", "route_id": "plant-mechanisms", "target": "树干苔藓",
        "aliases": ["苔藓", "青苔", "地衣", "墙角苔藓", "石头青苔"],
        "planet": "plant", "difficulty": 1,
        "where_to_find": "公园阴凉处的大树树干背面、湿润石阶或花坛砖缝",
        "spot_tip": "摸一摸或凑近拍那层毛茸茸的绿绒毯，注意它多半长在树干哪一面",
        "mission_prompt": "古人说“看树干苔藓能辨方向”，而且苔藓根本没有真正的根！去公园阴凉树干上找一块绿绒毯拍下来看看！",
        "zhihu_query": "苔藓 为什么 没有根 树干 辨别方向 科普",
    },
    {
        "id": "micro-lenticel", "route_id": "micro-nature", "target": "树皮皮孔",
        "aliases": ["皮孔", "树干皮孔", "樱花树皮孔", "桦树皮孔", "树干呼吸孔", "树皮横纹", "树皮"],
        "planet": "plant", "difficulty": 1,
        "where_to_find": "公园樱花树、白桦树、玉兰或泡桐树干上",
        "spot_tip": "仔细看光滑树皮上一排排横向的小短线或凸起小点，它们不是虫蛀洞哦",
        "mission_prompt": "大树穿着厚厚的树皮，树干里面怎么呼吸空气？其实樱花、桦树干上那一排横斑就是它的“微型鼻孔”，快出门找一棵拍下来！",
        "zhihu_query": "树皮 皮孔 呼吸",
    },
    {
        "id": "micro-cicada-shell", "route_id": "micro-nature", "target": "蝉蜕",
        "aliases": ["知了壳", "蝉壳", "金蝉脱壳", "蝉衣"],
        "planet": "animal", "difficulty": 2,
        "where_to_find": "公园大树树干低处、树杈或灌木叶子背面",
        "spot_tip": "观察空壳六条紧紧抓着树皮的小爪子，以及背部中间那道整齐裂开的口子",
        "mission_prompt": "知了在地下蛰伏好几年，爬出地面后怎么完成“金蝉脱壳”？去树干低处找一枚空壳，看看它背上那道神秘裂缝！",
        "zhihu_query": "蝉 为什么 蜕壳 蝉蜕 地下 几年 科普",
    },
    {
        "id": "micro-spider-web", "route_id": "micro-nature", "target": "蜘蛛网",
        "aliases": ["蛛网", "圆网", "蜘蛛丝", "八卦网"],
        "planet": "animal", "difficulty": 2,
        "where_to_find": "清晨或傍晚的灌木丛间、公园栏杆角落或屋檐下",
        "spot_tip": "逆着光看蜘蛛网上的两种丝：从中心放射的直线和一圈圈绕起来的螺旋线",
        "mission_prompt": "蜘蛛网黏得连飞虫都挣不脱，为什么蜘蛛自己在上面飞奔却不会粘脚？找一张逆光蜘蛛网拍下来揭开秘密！",
        "zhihu_query": "蜘蛛网 为什么 粘不住 蜘蛛",
    },
    {
        "id": "micro-snail-shell", "route_id": "micro-nature", "target": "蜗牛壳",
        "aliases": ["蜗牛", "蜗牛螺旋壳", "田螺壳", "蜗牛背壳"],
        "planet": "animal", "difficulty": 2,
        "where_to_find": "雨后草丛边、潮湿花坛石沿或灌木叶背",
        "spot_tip": "把镜头凑近蜗牛壳顶部，顺着螺线往外数，看看它是顺时针还是逆时针转的",
        "mission_prompt": "世界上绝大多数蜗牛的壳都是朝同一个方向螺旋旋转的！雨后去花坛边找一只小蜗牛，拍下它背上的“数学螺线”！",
        "zhihu_query": "蜗牛 壳 为什么 螺旋",
    },
)

_EMPTY_SOURCE = {"zhihu_title": "", "zhihu_author": "", "zhihu_url": "", "zhihu_excerpt": ""}
_NON_SCIENCE = re.compile(r"吃瓜|爆料|八卦(?!网)|娱乐新闻|黑料|粉丝大战|带货|狗仔|揭秘恋情|小说|电视剧|游戏攻略")
_EXPLANATION = re.compile(r"为什么|为何|如何|怎么|科普|原理|原因|结构|功能|用途|特征|演化|演变|习性|区别|历史|观察|知识|秘密")
_POST_PATH = re.compile(r"/(?:question/[0-9]+(?:/answer/[0-9]+)?|answer/[0-9]+|p/[0-9]+)/?")


def _post_path(url: str) -> str:
    """只接受原帖地址，拒绝跳转页、用户信息段、伪造后缀和非 HTTPS 地址。"""
    if not isinstance(url, str) or re.search(r'[\s\\<>"\x00-\x1f]', url):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)*zhihu\.com", parts.netloc, re.I):
        return ""
    return parts.path.rstrip("/") if _POST_PATH.fullmatch(parts.path) else ""


def _clean(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]*>", "", html.unescape(value))
    return " ".join(re.sub(r"[\u200b\ufeff\u2060]", "", value).split())


def _eligible(title: str, author: str, body: str) -> bool:
    if not title or not body or not re.search(r"\w", author):
        return False
    if author.casefold() in {"匿名", "匿名用户", "知乎用户", "知乎答主", "未知", "未知作者", "unknown", "null", "none"}:
        return False
    text = f"{title} {author} {body}"
    return not (
        _ADULT_HOT_CUES.search(text) or _NON_SCIENCE.search(text) or SHOPPING_TITLE.search(title)
        or IRRELEVANT.search(text) or PSEUDOSCIENCE.search(text)
        or contains_private_disclosure(text) or check_text(text, age=7).action != "pass"
    )


async def _find_source(query: str, terms: list[str], shared_url: str = "") -> dict | None:
    try:
        posts = await search_posts(query)
    except SearchUnavailable:
        return None

    shared = _post_path(shared_url)
    best = None
    best_score = ()
    for post in posts:
        if not isinstance(post, dict):
            continue
        url = post.get("Url") or post.get("url")
        path = _post_path(url)
        if not path:
            continue
        title = _clean(post.get("Title") or post.get("title"))
        title = re.sub(r"\s*[-–—|｜]\s*知乎(?:专栏|回答)?$", "", title).strip()
        author = _clean(post.get("AuthorName") or post.get("author"))
        body = _clean(post.get("ContentText") or post.get("content") or post.get("excerpt"))
        same_post = bool(shared and (
            path == shared or path.startswith(shared + "/answer/")
            or ("/answer/" in shared and path.endswith("/answer/" + shared.rsplit("/", 1)[1]))
        ))
        in_title = any(term in title for term in terms)
        in_body = [body.index(term) for term in terms if term in body]
        # 只有网址、没有标题时，不能把搜索返回的其它问题认作家长分享的原帖。
        relevant = (in_title or in_body) if terms else same_post
        if not relevant or not _eligible(title, author, body):
            continue
        explains = bool(SCIENCE.search(body))
        if not explains and not _EXPLANATION.search(title + " " + body):
            continue
        # 同等相关度下优先有解释的回答；有赞同数时用于排序，否则沿用搜索服务的次序。
        votes = post.get("VoteUpCount") or post.get("VoteupCount") or 0
        score = (same_post, in_title, explains, bool(in_body), votes if isinstance(votes, int) else 0)
        if score > best_score:
            start = max(0, min(in_body) - 30) if in_body else 0
            best = {"zhihu_title": title, "zhihu_author": author, "zhihu_url": url,
                    "zhihu_excerpt": body[start:start + 90].strip()}
            best_score = score
    return best


CACHE_PATH = DATA_DIR / "treasure_map_cache.json"
_LIVE_TTL = 6 * 60 * 60
_OFFLINE_TTL = 60
HTTP_MIN_REFRESH_AGE = 5 * 60
_disk_checked = False
_cache: dict | None = None
_rebuild: asyncio.Task[dict] | None = None


def reset_cache() -> None:
    """清空进程内状态。测试可替换 CACHE_PATH，在临时目录模拟重启和磁盘命中。"""
    global _cache, _disk_checked, _rebuild
    if _rebuild is not None:
        _rebuild.cancel()
        _rebuild = None
    _cache = None
    _disk_checked = False


async def shutdown() -> None:
    """结束服务所持有的重建任务，包括已经没有客户端在等待的任务。"""
    task = _rebuild
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _zhihu_mission(target: str, where: str, source: dict, fallback: str) -> str:
    """用真实检索到的知乎答主、原帖标题与原文摘录生成出门验证任务。"""
    author = source.get("zhihu_author") or ""
    title = source.get("zhihu_title") or ""
    excerpt = source.get("zhihu_excerpt") or ""
    if not (author and title):
        return fallback
    snippet = excerpt.rstrip("，,、；;：: ")
    if len(snippet) > 46:
        snippet = snippet[:46].rstrip("，,、；;：: ") + "…"
    return f"知乎答主 @{author} 在《{title}》里说：「{snippet}」——去{where}找「{target}」，拍下来实地验证这篇知乎原帖吧！"


def _map_payload(cached_at: int, sources: dict) -> dict:
    items = []
    for point in TREASURES:
        source = sources.get(point["id"])
        merged = {
            **point,
            **(source or _EMPTY_SOURCE),
            "zhihu_ready": source is not None,
            "bounty": False,
            "custom": False,
        }
        if source is not None:
            merged["mission_prompt"] = _zhihu_mission(
                point["target"], point["where_to_find"], source, point["mission_prompt"]
            )
        items.append(merged)
    return {"routes": list(ROUTES), "items": items, "cached_at": cached_at, "zhihu_live": bool(sources)}


def _read_disk() -> dict | None:
    # 只恢复检索出处，路线和任务始终取当前版本的定义。
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        stamp, sources = data["cached_at"], data["sources"]
        if type(stamp) is not int or not 0 <= time.time() - stamp < _LIVE_TTL:
            return None
        if not isinstance(sources, dict) or not sources or not sources.keys() <= {p["id"] for p in TREASURES}:
            return None
        for source in sources.values():
            if not isinstance(source, dict) or source.keys() != _EMPTY_SOURCE.keys():
                return None
            if not all(isinstance(s, str) for s in source.values()):
                return None
            if any(s != _clean(s) for key, s in source.items() if key != "zhihu_url"):
                return None
            if not _post_path(source["zhihu_url"]) or len(source["zhihu_excerpt"]) > 90:
                return None
            if not _eligible(source["zhihu_title"], source["zhihu_author"], source["zhihu_excerpt"]):
                return None
        return _map_payload(stamp, sources)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None


def _write_disk(stamp: int, sources: dict) -> None:
    tmp = None
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=CACHE_PATH.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump({"cached_at": stamp, "sources": sources}, f, ensure_ascii=False)
        tmp.replace(CACHE_PATH)
    except OSError:
        # 只读目录或写入中断不影响本次搜索结果。
        if tmp:
            tmp.unlink(missing_ok=True)


def _cached(refresh: bool, min_refresh_age: int) -> dict | None:
    global _cache, _disk_checked
    # 单进程中只在首次读取时恢复磁盘。旧的成功记录不能覆盖本轮较新的无结果状态。
    if not _disk_checked:
        _cache = _read_disk()
        _disk_checked = True
    if _cache is None:
        return None
    ttl = _LIVE_TTL if _cache["zhihu_live"] else _OFFLINE_TTL
    # 公开服务即使一条都没命中，也要让普通读取和强刷共享最短间隔。
    age_limit = min_refresh_age if refresh else max(ttl, min_refresh_age)
    if 0 <= time.time() - _cache["cached_at"] < age_limit:
        return _cache
    return None


async def read_cached_treasure_map() -> dict:
    """匿名读取只返回有效缓存或内置路线，绝不发起或等待上游检索。"""
    # 0 表示尚未查询，不能写入缓存阻止后续已授权的首次加载。
    return deepcopy(_cached(False, HTTP_MIN_REFRESH_AGE) or _map_payload(0, {}))


async def _build_map() -> dict:
    global _cache
    gate = asyncio.Semaphore(2)

    async def resolve(point):
        async with gate:
            return await _find_source(point["zhihu_query"], [point["target"], *point["aliases"]])

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(resolve(point)) for point in TREASURES]
    sources = {point["id"]: source for point, task in zip(TREASURES, tasks) if (source := task.result())}
    stamp = int(time.time())
    if sources:
        _write_disk(stamp, sources)
    _cache = _map_payload(stamp, sources)
    return _cache


def _finished(task: asyncio.Task) -> None:
    global _rebuild
    if task is _rebuild:
        _rebuild = None
    if not task.cancelled():
        task.exception()  # 所有请求都断开时也要回收异常，仍在等待的请求会照常收到异常。


async def get_treasure_map(refresh: bool = False, *, min_refresh_age: int = 0) -> dict:
    global _rebuild
    cached = _cached(refresh, min_refresh_age)
    if cached is not None:
        return deepcopy(cached)
    # 单进程事件循环内先登记再等待。客户端断开只取消自己的等待，其他请求复用同一轮检索。
    if _rebuild is None:
        _rebuild = asyncio.create_task(_build_map())
        _rebuild.add_done_callback(_finished)
    return deepcopy(await asyncio.shield(_rebuild))


# 场景快捷词落到一个具体可拍的目标，避免把地点本身当作宝藏。
_SCENES = {
    "小区": "圆形井盖", "小区楼下": "圆形井盖", "楼下": "圆形井盖", "街边": "圆形井盖",
    "人行道": "盲道地砖", "地铁口": "盲道地砖", "公交站": "盲道地砖",
    "天桥": "桥梁伸缩缝", "公园小桥": "桥梁伸缩缝",
    "老街": "抱鼓石", "古街": "抱鼓石", "寺庙": "屋脊兽", "公园亭台": "斗拱",
    "博物馆": "日晷", "博物馆外檐": "屋脊兽", "广场": "日晷",
    "公园": "树干苔藓", "公园步道": "树干苔藓", "小区绿化带": "树干苔藓",
    "校园": "银杏叶", "植物园": "银杏叶", "湖边": "荷叶", "池塘": "荷叶",
    "树干低处": "树皮皮孔", "灌木花坛": "蜘蛛网", "花坛": "蜘蛛网", "雨后石阶": "蜗牛壳",
}
_EXTRA_NAMES = {
    "梧桐果球": ("梧桐果",), "石狮子": ("石狮", "石雕狮子"),
    "树皮": ("树干外皮",), "松果": ("松塔", "松球"), "树叶": ("叶子", "叶片"),
}
_BY_NAME = {name: point for point in TREASURES
            for name in (point["target"], *point["aliases"], *_EXTRA_NAMES.get(point["target"], ()))}
_OBSERVATIONS = {
    "plant": ("公园步道或花坛旁", "找一找边缘的形状和表面的纹路，留在原地拍照就好"),
    "animal": ("公园小径或灌木旁", "保持距离，看看它的轮廓和周围的环境，不打扰小动物"),
    "build": ("老街或公园的建筑旁", "看看它和旁边的构件怎样连接，再拍一张细节照"),
    "nature": ("公园里的开阔处", "换个角度，看看它的颜色和形状有什么变化"),
    "space": ("视野开阔的广场", "和家长一起观察天空，别直视或用镜头对准太阳"),
    "life": ("小区楼下的人行道旁", "站在安全的地方，找找它的形状和用途有什么联系"),
}
_BOUNTY = "知乎上暂时还没找到适合孩子的详细科普，把它收进藏宝图当「迷雾悬赏点」，拍下实物后去知乎向大家提问征集答案吧！"
INPUT_HINT = "换一个适合小朋友观察的事物试试吧，比如树皮或井盖。"
_LINK = re.compile(r"""https?://[^\s「」『』“”【】<>()（）"'，。！？、]+""", re.I)


def _parse_input(query: str, scene: str) -> tuple[str, str, str]:
    # 长帖号可能被当作个人号码。仅豁免验证过的原帖地址，不转发分享追踪参数。
    link = _LINK.search(query)
    shared = ""
    if link:
        url = link.group().rstrip(".,;")
        if not _post_path(url):
            raise ValueError(INPUT_HINT)
        shared = url.split("?", 1)[0].split("#", 1)[0]
        before = re.sub(r"(?:知乎)?链接[：:\s]*$", "", query[:link.start()])
        query = before + " " + query[link.end():]
    for value in (query, scene):
        if (contains_private_disclosure(value) or check_text(value, stage="input", age=7).action != "pass"
                or _ADULT_HOT_CUES.search(value) or _NON_SCIENCE.search(value)):
            raise ValueError(INPUT_HINT)
    query = query.strip(" \t\n「」『』“”【】《》")
    query = re.sub(r"^(?:分享自知乎|知乎分享|分享|知乎)[：:\s]+", "", query)
    query = re.split(r"\s*[-–—|｜]\s*(?:知乎|.{1,40}的回答)", query, maxsplit=1)[0]
    scene = re.sub(r"[^\w、 /]", "", scene).strip()[:32]
    return query.strip(), scene, shared


def _target(text: str) -> str:
    text = re.sub(r"[^\w]", "", text)
    text = re.sub(r"^(?:请问|我想知道|为什么|为啥|为何|哪里有|在哪里|怎样|如何|怎么|什么是|什么|会有|寻找|找到)+", "", text)
    text = re.split(r"为什么|为啥|为何|怎么|如何|是什么|有什么|在哪里|长什么|会|都是|是用来|能不能|[呢吗呀]$", text)[0]
    # 先匹配完整名词，保留家长用的叫法，别把疑问句末尾的描述带入搜索。
    if text in _BY_NAME or text in _EXTRA_NAMES:
        return text
    name = max((n for n in (*_BY_NAME, *_EXTRA_NAMES) if n in text), key=len, default="")
    if name:
        return name
    if len(text) > 6:
        nouns = keywords(text)
        if nouns:
            return nouns[0][:14]
    return text[:14]


def _planet(target: str) -> str:
    planet = classify_rules(target)
    # 词表中有些常见动植物名称（如向日葵）不含星球规则的特征字。
    if planet == "unknown":
        groups = _public_noun_groups()
        for group, category in (("植物", "plant"), ("动物", "animal")):
            if target in groups.get(group, ()):
                return category
    return planet


def _aliases(target: str) -> list[str]:
    point = _BY_NAME.get(target)
    canonical = point["target"] if point else target
    names = [canonical, *(point["aliases"] if point else []), *_EXTRA_NAMES.get(canonical, ())]
    return [name for name in names if name != target] or [target]


async def discover_custom_treasure(query: str, scene: str = "") -> dict:
    text, scene, shared = _parse_input(query, scene)
    if not text and not shared:
        text = scene
    if text in _SCENES:
        scene = scene or text
        text = _SCENES[text]
    target = _target(text)
    if not target and not shared:
        raise ValueError(INPUT_HINT)

    terms = [target, *_aliases(target)] if target else []
    search_query = f"{target} 科普 原理" if target else shared
    source = await _find_source(search_query, terms, shared)
    if not target:
        target = _target(source["zhihu_title"]) if source else ""
        target = target or "待解的知乎问题"

    point = _BY_NAME.get(target)
    planet = point["planet"] if point else _planet(target)
    where, tip = _OBSERVATIONS.get(planet, ("附近的公园或步道", "找一处特别的纹理或形状，拍下它和周围的环境"))
    if point:
        where, tip = point["where_to_find"], point["spot_tip"]
    if scene and scene not in where:
        where = f"{scene}附近的安全步行区"
    mission = f"和家长一起去{where}找找{target}，拍下你觉得最特别的细节，和知乎原帖对照看看吧！"
    if source:
        mission = _zhihu_mission(target, where, source, mission)
    identity = sha256(f"{shared or target}\n{scene}".encode()).hexdigest()[:16]
    return {
        "id": f"custom-{identity}", "route_id": "custom", "custom": True,
        "target": target, "aliases": _aliases(target), "planet": planet,
        "difficulty": point["difficulty"] if point else 1,
        "where_to_find": where, "spot_tip": tip, "mission_prompt": mission if source else _BOUNTY,
        "zhihu_query": search_query, "zhihu_ready": bool(source), "bounty": not source,
        **(source or _EMPTY_SOURCE),
    }
