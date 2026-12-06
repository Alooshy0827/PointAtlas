"""从 VLM 的 `objects` 里反推角色（VLM 常认出人物却漏掉 `characters` 字段）。

为什么需要这一层：真机实测（官方赛题绘本《小满和花花搭积木》第 2 页）——
VLM 在 `objects` 里明确给出
    {"name": "小满", "desc": "穿红色衣服的小女孩"}
    {"name": "花花", "desc": "穿红色衣服的小女孩"}
而 `characters` 却是 `[]`。后果是整条"角色活过来"链路在真机上**全部失效**：
分角色配音拿不到角色名、角色口吻问答的 `in_character` 恒为 False、
投影端自动点亮找不到可点亮的对象。孩子看到的仍是"一本书在说话"。

`backend/book_pipeline.py`（整书导入）早先有一段同名兜底，但真机翻页走的是
`orchestrator.PagePipeline`，那条路没有——这里提成共用模块，两条路都接上。

判定为什么不能"objects 里的都算角色"：同一页 19 个 object 里有 16 个是 OCR
文字块（"三块、"、"仅供第二届北京市大学生…"、"汉字源流"）。全塞进 characters
会让分角色配音把旁白念成男声、让孩子指到页脚文字时角色乱入。所以用**证据打分**：
`desc` 里出现"穿/衣服/女孩/男孩/动物/他/她"这类生命线索才认，阈值 2 分。

设计取舍：
  - **纯函数、零模型**。VLM 已经给过 desc，这里只做字符串判定，微秒级。
  - **不编造 bbox**。VLM 没给就不给，投影端自然降级为"不画动画但保留配音"；
    指到角色时由 touch 的局部定位补上，不在这里猜坐标。
"""

from __future__ import annotations

import re

# 生命线索词：出现在 desc 里才认为这个 object 是"活的"。
_LIFE_WORDS = (
    ("穿", 2), ("衣服", 1), ("裙子", 2), ("背带裤", 2),
    ("女孩", 2), ("男孩", 2), ("小朋友", 2), ("孩子", 1),
    ("妈妈", 2), ("爸爸", 2), ("爷爷", 2), ("奶奶", 2),
    ("叔叔", 2), ("阿姨", 2), ("老师", 2),
    ("小狗", 2), ("小猫", 2), ("小猫", 2), ("小兔", 2), ("兔子", 2),
    ("小熊", 2), ("小鸟", 2), ("小鱼", 2), ("小鱼", 2), ("小猪", 2),
    ("羊", 1), ("马", 1), ("鸡", 1), ("鸭", 1), ("动物", 2),
    ("他", 1), ("她", 1),
)

# 书页元素/版式词：出现即排除（不管 desc 多像）。
_NOISE = re.compile(
    r"(仅供|参赛|请勿|外传|大赛|版权|出版|印刷|汉字|源流|阅读指导|"
    r"页|页码|标题|封面|封底|书脊|目录|ISBN|纸书|智伴|二维码)")

# 量词/数字结尾：是"三块、""五块，"这类计数量词，不是角色。
_QUANTITY = re.compile(r"^[一二三四五六七八九十百千0-9０-９]+[块个只张条根片页行字句]*[、，,。.]?$")

# 名字只允许汉字/字母/数字，长度 2–6；带标点、空格、括号的一律不是角色名。
_NAME_OK = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9]{2,6}$")

# 正文里判断"这个名字在做动作"（说明是角色而非物品）。
_ACTION = re.compile(
    r"(说|问|喊|叫|答|笑|哭|走|跑|跳|看|想|拿|抱|坐|站|蹲|爬)")

# 句末标点：用来把"小满和花花只好在家里玩"切成"小满"这种名字出现。
_SPLIT = re.compile(r"[，。！？、；：“”‘’（）()\s,.!?;:]+")


def _life_score(name: str, desc: str, text: str) -> int:
    """给一个 object 打"像不像活角色"的分。>=2 才认。"""
    score = 0
    d = str(desc or "")
    for word, weight in _LIFE_WORDS:
        if word in d:
            score += weight
            break                       # 只取最高权重的第一个线索
    # 正文里的行为线索：名字后面紧跟动作动词
    if text and name:
        for seg in _SPLIT.split(str(text)):
            if name in seg and _ACTION.search(seg.replace(name, "", 1)):
                score += 2
                break
    # 正文里出现两次以上（主角通常反复出现）
    if text and name and str(text).count(name) >= 2:
        score += 1
    return score


# 明确的非生命名词：角色名里出现这些词、且 desc 没有任何生命线索时判为物品。
# 只列会真的被 VLM 误当角色的（真机实测"积木城堡"被写进 characters）。
_INANIMATE = re.compile(
    r"(城堡|积木|房子|屋子|桌子|椅子|床|门|窗|桥|船|车|气球|"
    r"书|笔|花|树|草|云|太阳|月亮|星星|石头|山|河|路|墙|屋顶|"
    r"篮子|帽子|鞋子|雨伞|台灯|蜡烛|地毯|沙发)")


def _has_life_hint(desc: str) -> bool:
    """desc 里有没有任何生命线索（与 _LIFE_WORDS 同一套词，避免两处漂移）。"""
    d = str(desc or "")
    return any(word in d for word, _w in _LIFE_WORDS)


def looks_inanimate(name: str, desc: str = "") -> bool:
    """名字像物品、且描述里没有任何生命线索 → 判为物品（不该进 characters）。

    真机实测：VLM 有时会把「积木城堡 / 用积木搭的城堡」直接写进 characters，
    于是投影端把整座城堡点亮成"角色"，分角色配音也把它当人。
    注意"小花/小云"这类既可能是人名也可能是物体：只要 desc 给了"穿/她/小狗"
    之类的线索就保留，只有"名字含物体词 + 无任何生命线索"才删。
    """
    n = str(name or "").strip()
    if not n:
        return True
    return bool(_INANIMATE.search(n)) and not _has_life_hint(desc)


def sanitize(items, limit: int = 4) -> list[dict]:
    """清掉混进 characters 的物品，保留真角色（保序、去重）。"""
    out: list[dict] = []
    seen: set[str] = set()
    for item in (items or []):
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            desc = str(item.get("desc") or "").strip()
            row = dict(item)
        else:
            name = str(item or "").strip()
            desc = ""
            row = {"name": name, "desc": ""}
        if not name or name in seen:
            continue
        if looks_inanimate(name, desc):
            continue
        seen.add(name)
        out.append(row)
        if len(out) >= int(limit):
            break
    return out


def from_objects(objects, text: str = "", limit: int = 4) -> list[dict]:
    """从 VLM objects 反推角色列表。返回 [{name, desc, bbox}]。

    `bbox` 原样带过来（VLM 给了就用，没给就 None，不猜）。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for obj in (objects or []):
        if not isinstance(obj, dict):
            continue
        name = str(obj.get("name") or "").strip()
        desc = str(obj.get("desc") or "").strip()
        if not name or name in seen:
            continue
        if not _NAME_OK.match(name):
            continue
        if _NOISE.search(name) or _QUANTITY.match(name):
            continue
        if _life_score(name, desc, text) < 2:
            continue
        seen.add(name)
        out.append({"name": name, "desc": desc,
                    "bbox": obj.get("bbox")})
        if len(out) >= int(limit):
            break
    return out


def merge(existing, extra, limit: int = 4) -> list[dict]:
    """合并两批角色（以 existing 优先，extra 补空缺），按名字去重。"""
    out: list[dict] = []
    seen: set[str] = set()
    for src in (existing or [], extra or []):
        for c in src:
            if isinstance(c, dict):
                name = str(c.get("name") or "").strip()
            else:
                name = str(c or "").strip()
                c = {"name": name, "desc": ""}
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(c if isinstance(c, dict) else {"name": name})
            if len(out) >= int(limit):
                return out
    return out
