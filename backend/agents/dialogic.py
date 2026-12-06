"""对话式阅读：CROWD 提问轮转 + PEER 应答闭环（纯规则，零模型）。

## 为什么是这两个缩写

世界银行与 EEF 的循证综述里，对话式阅读（dialogic reading）是少数被反复
随机对照试验验证过的共读方法，已被 WHO 纳入"养育终身健康"倡议。它由两个
部件组成：

- **CROWD**：五种提问类型
    Completion（填空）· Recall（回忆）· Open-ended（开放）·
    Wh-（谁/什么/哪里/为什么）· Distancing（联系孩子自己的生活）
- **PEER**：一轮应答的四个动作
    Prompt（提问）→ Evaluate（评估）→ Expand（扩展）→ Repeat（请孩子再说一遍）

对照我们原来的实现：讲述结束后只有一句固定的 `open_question`，孩子答完
系统只说"嗯，说得真好"，既没有评估也没有扩展——这不是对话式阅读，是
"提问 + 捧场"。

## 为什么纯规则而不是让 LLM 决定

1. 五类提问的**顺序**是有教学意义的（先回忆再开放，最后才联系生活），
   交给 LLM 会漂移；
2. 每轮多一次 LLM 就多 700 ms，而孩子等不起；
3. 规则产出的是"提问模板 + 槽位"，把槽位填进 LLM 的一句提示词里即可，
   仍然保留内容生成能力。

设计取舍：`next_prompt()` 只负责"这一轮问哪一类"，具体措辞由调用方
（有 LLM 时用 LLM 按类型生成，没 LLM 时用模板兜底）。
"""

from __future__ import annotations

import re

# 五类提问，顺序即默认轮转顺序：由易到难，最后一类才联系孩子自己的生活。
CROWD = ("completion", "recall", "open", "wh", "distancing")

# 每一类的中文说明（给提示词与日志用）
LABELS = {
    "completion": "填空（把句子最后一个词留白）",
    "recall": "回忆（问前面发生过什么）",
    "open": "开放（问画面里在发生什么）",
    "wh": "六要素（谁/什么/哪里/为什么）",
    "distancing": "联系生活（把书里的事连到孩子自己）",
}

# 没有 LLM 时的兜底模板：{name} 角色名、{object} 画面主体、{action} 动作。
_TEMPLATES = {
    # 填空类：中文绘本很少整齐的重复句式，硬留白会变成"猜谜"。改成
    # "我说一遍、你接一遍"，与跟读检测天然衔接（孩子只需复述，成功率最高）。
    "completion": "{actor}在{action}，你跟我说一遍好不好？",
    "recall": "刚才那一页，{actor}先做了什么？",
    "open": "你看看这一页，{actor}在干什么呢？",
    "wh": "{actor}为什么要{action}呀？",
    "distancing": "你有没有像{actor}一样{action}过？",
}

# 孩子说"不知道"时的过渡句：先卸下压力，再换简单问法。
SOFTEN = (
    "没关系，我们换个简单的。",
    "不要紧，我陪你一起看。",
)

# 一句孩子回答，判断"答没答到点上"的粗糙线索（有 LLM 时交给 LLM 判）。
_EMPTY_ANSWER = re.compile(r"^(不知道|不会|嗯+|啊+|哦+|忘了|不记得)[。！？…\s]*$")


def next_kind(turn_index: int, order=None) -> str:
    """第 n 轮该问哪一类（0 起）。越界自动回环，永远给得出答案。

    `order` 是分龄轮转（reading_plan.crowd_order）：3-4 岁只用填空/开放，
    9 岁以上才问"联系生活"。不给就用全五类默认顺序。
    """
    try:
        i = int(turn_index)
    except (TypeError, ValueError):
        i = 0
    # 负数不能靠 Python 的取模（-1 % 5 == 4 会跳到 distancing），按 0 处理
    if i < 0:
        i = 0
    seq = tuple(order) if order else CROWD
    if not seq:
        seq = CROWD
    return seq[i % len(seq)]


def prompt_for(kind: str, *, actor: str = "", action: str = "",
               object_name: str = "") -> str:
    """按类型给一句兜底提问（模板填槽，不需要模型）。"""
    k = str(kind or "").strip().lower()
    tpl = _TEMPLATES.get(k) or _TEMPLATES["open"]
    actor = str(actor or "").strip() or "他"
    action = str(action or "").strip() or "做这件事"
    # object_name 目前只用于 open 类更具体的指代
    if k == "open" and object_name:
        actor = str(object_name)
    return tpl.format(actor=actor, action=action)


def soften(index: int = 0) -> str:
    """孩子答不上来时先说的一句缓冲话，避免"又问一句"的生硬感。"""
    return SOFTEN[int(index) % len(SOFTEN)]


def looks_like_giveup(answer: str) -> bool:
    """孩子说"不知道/不会"——这时不该追着要答案，而是换成更简单的问法。"""
    s = str(answer or "").strip()
    if not s:
        return True
    return bool(_EMPTY_ANSWER.match(s))


def next_easier(kind: str) -> str:
    """答不上来时降一档难度（开放 → 六要素 → 填空）。

    对话式阅读的关键不是"考住孩子"，而是让对话继续。降档到填空题时，
    孩子只需接一个词，成功率最高。
    """
    k = str(kind or "").strip().lower()
    order = {"distancing": "open", "wh": "recall", "open": "completion",
             "recall": "completion", "completion": "completion"}
    return order.get(k, "completion")


# ---------------------------------------------------------------- PEER 应答

# 评估用语：先肯定"说了"，再具体到"说了什么"，避免空泛的"真棒"。
_PRAISE = (
    "你看到{point}了，眼睛真尖",
    "你注意到{point}了，说得很清楚",
    "对，就是{point}",
)

# 扩展：在孩子的答案上加一层信息（数量/颜色/动作/因果），不是重复孩子的话。
_EXPAND = (
    "而且{extra}",
    "你看，{extra}",
    "再仔细看看，{extra}",
)

# 重复：把问题换个更小的说法再问一次，让孩子有机会说完整。
_REPEAT = (
    "你再说一遍：{prompt}",
    "我们一起说：{prompt}",
)


def evaluate_line(point: str = "", index: int = 0) -> str:
    """PEER 的 E（评估）：肯定孩子说到的那一点。"""
    p = str(point or "").strip()
    if not p:
        return "你说了自己的想法，很好"
    return _PRAISE[int(index) % len(_PRAISE)].format(point=p)


def expand_line(extra: str = "", index: int = 0) -> str:
    """PEER 的第二个 E（扩展）：补一条孩子没提到的信息。"""
    e = str(extra or "").strip()
    if not e:
        return ""
    return _EXPAND[int(index) % len(_EXPAND)].format(extra=e)


def repeat_line(prompt: str = "", index: int = 0) -> str:
    """PEER 的 R（重复）：请孩子把答案说得更完整。"""
    p = str(prompt or "").strip()
    if not p:
        return ""
    return _REPEAT[int(index) % len(_REPEAT)].format(prompt=p)


def peer_reply(point: str = "", extra: str = "", prompt: str = "",
               index: int = 0, include_repeat: bool = True) -> str:
    """组装一轮完整的 PEER 应答（评估 → 扩展 → 重复）。

    三段都为空时返回空串，调用方据此跳过本轮（不要把空串念出来）。
    """
    parts = [evaluate_line(point, index)]
    ex = expand_line(extra, index)
    if ex:
        parts.append(ex)
    if include_repeat:
        rp = repeat_line(prompt, index)
        if rp:
            parts.append(rp)
    text = "，".join(p for p in parts if p)
    return text.strip()


def kinds() -> list[str]:
    """提问类型清单（文档/测试用）。"""
    return list(CROWD)


def labels() -> dict[str, str]:
    """类型 → 中文说明（文档/测试用）。"""
    return dict(LABELS)
