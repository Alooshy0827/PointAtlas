"""角色 → 音色映射（分角色配音的路由层，纯函数、无 IO、可离线单测）。

为什么需要这一层：VLM 产出的 `characters[].desc` 是自由文本（实证
"黑色的小鱼在水里游"），而可用音色是固定枚举（xiao_ya / chaowen）。
两者没有天然同名关系，直接把 desc 当音色名只会永远回退默认音色，
把"黑色的小鱼"读成男声。所以按三级回落：

    1. 显式配置表：POINTATLAS_CHAR_VOICE_MAP="小和尚=chaowen,小鱼=xiao_ya"
       （先按名字精确匹配，再按名字包含匹配——处理"小乌龟"vs"绿色小乌龟"）
    2. 描述性别启发式：desc 出现"男/爸爸/爷爷/他"→ 男声，"女/妈妈/她"→ 女声
    3. 默认音色（xiao_ya，女声旁白底子）

只输出音色 id，不负责加载模型；可用性由 tts_cpu.voice_available() 判定，
不可用时由调用方回退默认音色（宁可音色不对，不要没声音）。
"""

from __future__ import annotations

import os
import re

# 默认音色 / 男声音色：与 backend.agents.tts_cpu.VOICE_MODELS 保持一致。
DEFAULT_VOICE = "xiao_ya"
MALE_VOICE = "chaowen"
VOICE_MAP_ENV = "POINTATLAS_CHAR_VOICE_MAP"

# 中文绘本里角色性别的可用线索。只做"明显指向"的判断，不含模糊词
# （"孩子/小朋友/它"都不判性别，避免把中性角色硬塞男声）。
_MALE_HINTS = ("男", "爸", "爷爷", "外公", "叔叔", "哥哥", "弟弟",
               "王子", "先生", "他")
_FEMALE_HINTS = ("女", "妈", "奶奶", "外婆", "阿姨", "姐姐", "妹妹",
                 "公主", "小姐", "她")


def parse_voice_map(raw: str | None) -> dict[str, str]:
    """解析 "小和尚=chaowen,小鱼=xiao_ya"；坏项静默丢弃，不抛错。"""
    out: dict[str, str] = {}
    for item in str(raw or "").split(","):
        name, _, voice = item.partition("=")
        name, voice = name.strip(), voice.strip()
        if not name or not voice:
            continue
        voice = re.sub(r"[^0-9A-Za-z_\-]", "", voice)
        if voice:
            out[name] = voice
    return out


def voice_map() -> dict[str, str]:
    """当前生效的显式映射（读环境变量，每次读便于测试注入）。"""
    return parse_voice_map(os.getenv(VOICE_MAP_ENV, ""))


def _explicit_voice(name: str, mapping: dict[str, str]) -> str:
    if not name:
        return ""
    if name in mapping:
        return mapping[name]
    # 名字包含匹配：地图里写"小乌龟"，VLM 给"绿色小乌龟"也能命中。
    # 取最长的键，避免"小"这种短键误吞所有角色。
    hits = [k for k in mapping if k and (k in name or name in k)]
    if not hits:
        return ""
    return mapping[max(hits, key=len)]


def gender_voice(desc: str) -> str:
    """描述里的性别线索 → 音色；无线索返回空串（交给下一级回落）。"""
    text = str(desc or "")
    if not text:
        return ""
    female = sum(1 for w in _FEMALE_HINTS if w in text)
    male = sum(1 for w in _MALE_HINTS if w in text)
    if male > female:
        return MALE_VOICE
    if female > male:
        return DEFAULT_VOICE
    return ""


def voice_for_character(name: str, desc: str = "",
                        mapping: dict[str, str] | None = None,
                        available: set[str] | None = None) -> str:
    """角色 → 音色 id。纯函数；available 给定时只在这些音色里选。

    available=None 表示不校验（离线单测/投影端不关心后端模型）。
    """
    name = str(name or "").strip()
    if not name:
        # 没名字就没有"角色"可言：返回空串让调用方走默认链路，
        # 不要拿默认音色冒充一个角色（会让孩子以为旁白在演角色）。
        return ""
    table = voice_map() if mapping is None else dict(mapping)
    picked = (_explicit_voice(name, table)
              or gender_voice(desc)
              or DEFAULT_VOICE)
    if available is not None and picked not in available:
        return DEFAULT_VOICE if DEFAULT_VOICE in available else ""
    return picked


def char_names(characters) -> list[str]:
    """从页档案 characters 抽名字（兼容 [{name,desc}] 与 ["小鱼"] 两种形态）。"""
    out: list[str] = []
    for item in characters or []:
        if isinstance(item, dict):
            n = str(item.get("name") or "").strip()
        else:
            n = str(item or "").strip()
        if n and n not in out:
            out.append(n)
    return out


def match_character(name: str, characters) -> dict | None:
    """指物命中的对象名 → 页档案里的角色条目；不匹配返回 None。

    匹配顺序：完全相等 → 互相包含（"绿色小乌龟" vs "小乌龟"）→ 描述关键词。
    不做模糊编辑距离：儿童绘本角色名短，误配比不配更糟。
    """
    target = str(name or "").strip()
    if not target:
        return None
    items = [c if isinstance(c, dict) else {"name": str(c)}
             for c in (characters or [])]
    for item in items:
        if str(item.get("name") or "").strip() == target:
            return item
    for item in items:
        cname = str(item.get("name") or "").strip()
        if cname and (cname in target or target in cname):
            return item
    for item in items:
        desc = str(item.get("desc") or "").strip()
        if desc and (target in desc or desc in target):
            return item
    return None


def voice_for_object(obj_name: str, characters,
                     available: set[str] | None = None) -> str:
    """指物对象名 → 音色；不是角色就返回空串（调用方沿用默认链路）。"""
    item = match_character(obj_name, characters)
    if item is None:
        return ""
    return voice_for_character(item.get("name") or obj_name,
                              item.get("desc") or "", available=available)
