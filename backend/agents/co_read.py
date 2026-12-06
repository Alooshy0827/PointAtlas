"""把对话式阅读接到"具体某一页"（组合 dialogic + 页档案，纯规则零模型）。

`dialogic` 只关心"问哪一类、怎么组装话术"，不知道书里有什么。这一层负责
把页档案（characters / objects / action / emotion / story）填进槽位：

- **提问**：优先用角色名当 `actor`、`action` 当动作，这样同一句模板在
  不同页会说不同的话，不会让孩子听出"这就是那句固定台词"。
- **应答（PEER）**：孩子在回答里说了什么，就在页档案里找对应实体——
  找到了就是"评估点"（他确实看到了），没找到也不否定（用通用肯定）；
  "扩展"则挑一条孩子**没说**的信息补上。

为什么不用 LLM：一轮多 700 ms，而这里要的是"立刻接上话"。信息全部来自
页档案，本来就不需要生成能力。需要更自然措辞时再把这句话丢给 LLM 润色即可。
"""

from __future__ import annotations

import re

from backend.agents import dialogic

# 中文短句切分：用来从 story 里挑"孩子没提到的那一句"当扩展素材。
_SENT = re.compile(r"[^。！？!?；;]+[。！？!?；;]?")


def _names(content) -> list[str]:
    """页档案里所有可当"主体"的名字（角色优先，物体其次）。"""
    out: list[str] = []
    for item in getattr(content, "characters", None) or []:
        name = str((item or {}).get("name") if isinstance(item, dict)
                   else item or "").strip()
        if name:
            out.append(name)
    for obj in getattr(content, "objects", None) or []:
        if not isinstance(obj, dict):
            continue
        name = str(obj.get("name") or "").strip()
        # 跳过 OCR 文字块（名字里带标点的都不是角色/物体）
        if name and not re.search(r"[，。！？、,.!?]", name) and len(name) >= 2:
            out.append(name)
    return list(dict.fromkeys(out))[:10]


def _actor(content) -> str:
    """本轮提问的主体：第一个角色，没有角色就用第一个物体名。"""
    names = _names(content)
    return names[0] if names else ""


def prompt(content, turn: int = 0, age=None) -> dict:
    """按轮次给下一句 CROWD 提问。

    `age` 分龄：3-4 岁只问填空/开放，9 岁以上才问"联系生活"。
    页档案缺信息时也能给出一句可用的话。
    """
    from backend.agents import reading_plan
    order = reading_plan.crowd_order(age) if age is not None else None
    kind = dialogic.next_kind(turn, order=order)
    actor = _actor(content)
    action = str(getattr(content, "action", "") or "").strip()
    if not action:
        # 没有动作字段时，退到故事第一句里的动词短语（截短，别把整句念出来）
        story = str(getattr(content, "story", "") or "")
        first = next((s.strip() for s in _SENT.findall(story) if s.strip()), "")
        action = first[:12] if first else ""
    text = dialogic.prompt_for(kind, actor=actor, action=action)
    return {"kind": kind, "label": dialogic.LABELS.get(kind, ""), "text": text}


def _point_in(answer: str, content) -> str:
    """孩子回答里提到了哪个页内实体 —— 用作 PEER 的"评估点"。"""
    s = str(answer or "")
    if not s:
        return ""
    for name in _names(content):
        if name and name in s:
            return name
    return ""


def _extra_for(answer: str, content) -> str:
    """挑一条孩子**没说**的信息当扩展素材。"""
    s = str(answer or "")
    actor = _actor(content)
    action = str(getattr(content, "action", "") or "").strip()
    if action and action not in s and len(action) >= 2:
        # action 里已经带主体名时不要再拼一遍（"小满搭积木城堡"→"小满小满搭…"）
        if actor and actor not in action and actor not in s[:len(actor) + 2]:
            return f"{actor}{action}"
        return action
    emotion = str(getattr(content, "emotion", "") or "").strip()
    if emotion and emotion not in s and len(emotion) >= 2:
        return f"{actor}看起来{emotion}" if actor else f"看起来{emotion}"
    for sent in _SENT.findall(str(getattr(content, "story", "") or "")):
        sent = sent.strip()
        # 至少要有点信息量，且不能是孩子刚说过的那句
        if 6 <= len(sent) <= 28 and sent not in s:
            return sent
    return ""


def reply(content, answer: str, prompt_text: str = "",
          index: int = 0) -> dict:
    """孩子在回答上一问时的 PEER 应答。

    孩子说"不知道"时不追答案：先卸压力（`dialogic.soften`），再降一档难度
    重新提问——对话要继续，不是要考住他。
    `prompt_text` 为空时自动取本轮该问的那句，保证 PEER 的"重复"环节成立
    （否则应答会缺一环，变成"评估 + 扩展"就结束）。
    """
    s = str(answer or "").strip()
    if dialogic.looks_like_giveup(s):
        easier = dialogic.next_easier(dialogic.next_kind(index))
        ask = dialogic.prompt_for(
            easier, actor=_actor(content),
            action=str(getattr(content, "action", "") or ""))
        text = f"{dialogic.soften(index)}{ask}"
        return {"mode": "easier", "kind": easier, "text": text, "reply": text,
                "point": "", "extra": ""}
    point = _point_in(s, content)
    extra = _extra_for(s, content)
    base_prompt = str(prompt_text or "").strip()
    if not base_prompt:
        base_prompt = prompt(content, index).get("text") or ""
    text = dialogic.peer_reply(point=point, extra=extra,
                              prompt=base_prompt, index=index)
    return {"mode": "peer", "kind": "peer", "text": text, "reply": text,
            "point": point, "extra": extra}


def crowd_list(content) -> list[dict]:
    """一次生成五句（页档案就绪时预生成，投影端随取随用，零延迟）。"""
    return [prompt(content, i) for i in range(len(dialogic.CROWD))]
