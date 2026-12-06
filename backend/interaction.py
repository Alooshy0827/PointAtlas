"""C06：播放中点击与语音动作的统一交互器。

回答不只是一句话：证据位置 + 拟议动作（seek/highlight/pause/play）一起返回，
由播放器真实执行。动作带 action_transaction_id / interaction_epoch，
旧响应迟到时客户端按世代丢弃。

官方脚本（FAQ A11/A35）要求四类检索：
- 跳到指定帧；
- 框选指定人物/动物；
- 描述指定帧内容；
- 查找指定字/单词并框出。
这些走确定性快路径，不先调 LLM；开放问答才返回 needs_llm 交给上层。
"""
from __future__ import annotations

import re
import uuid

from backend.agents import video_targets
from backend.config import INTERACT_CLARIFY_MIN, INTERACT_GROUNDING

_STOP = ("结束播放", "停止播放", "关掉视频", "stop playback", "end playback",
         "finish playing",
         # 孩子不说“结束播放”，只说“别放了/不看了/关掉”。
         "别放了", "不要放了", "别播了", "不看了", "关掉")
_PAUSE = ("暂停", "停一下", "先停", "pause")
_RESUME = ("继续", "接着播", "播放", "继续播放", "接着讲", "接着看",
           "play", "resume", "continue")
_REPLAY = ("重播", "重新播放", "再放一遍", "从头放", "从头播",
           "replay", "start over")
_LOCATE = ("找到", "查找", "在哪", "哪里", "什么时候", "第几秒", "哪个画面",
           # 口语里“框一下/圈出来/指一下”就是定位并框选（O08 明确要求），
           # 之前只认“找到/在哪”，孩子说“框一下小狗”会直接掉进 LLM 兜底。
           "框", "圈出", "圈一下", "指一下", "show me", "point to",
           "where", "find", "when", "which scene")
_DESCRIBE = ("描述", "这一帧", "这个画面", "现在", "当前帧", "有什么", "有哪些",
             "画面里", "看到了什么", "what is in this frame", "what's in",
             "describe this frame", "what do you see", "current frame")
_TEXT_HINT = ("字", "单词", "句子", "文字", "word", "text", "sentence")
_TEXT_REF = ("这句话", "这个单词", "这个词", "这几个字", "this sentence",
             "this word", "these words")
_MEANING = ("什么意思", "是什么意思", "含义", "meaning", "what does")
_DEICTIC = ("这个", "那个", "它", "这里", "这", "this", "that", "it")
# 日常播放调节：孩子不会说“调整播放速率”，只会说“慢一点/大声点”。
_SLOWER = ("放慢", "慢一点", "慢点", "慢些", "slower", "slow down")
_FASTER = ("快一点", "快点", "快些", "加速", "faster", "speed up")
_LOUDER = ("大声", "大点声", "声音大", "听不见", "louder", "turn it up")
_QUIETER = ("小声", "小点声", "声音小", "轻一点", "quieter", "turn it down")
_MUTE = ("静音", "mute")
_REPEAT = ("再讲一遍", "再说一遍", "再读一遍", "重讲一遍",
           "repeat that", "say that again")
# 带疑问词的是“问内容”，不是“下指令”：“为什么爸爸关掉电视？”不该结束播放。
_QUESTION = ("为什么", "怎么", "什么", "吗", "呢", "?", "？",
             "why", "how", "what", "who")
# 上一轮没有给过候选时，孤零零一句“第二个”没有指代对象。
_ORDINAL_ONLY = re.compile(
    r"^(?:第一个|第1个|第二个|第2个|前者|后者|first|second|former|latter)"
    r"[。.!！?？]*$", re.I)


def _is_deictic(text: str) -> bool:
    """“这/这个/它”是定语还是指代：描述当前帧不算指代。"""
    return (_has(text, _DEICTIC)
            and not _has(text, ("这一帧", "这个画面", "当前画面",
                                "描述", "describe")))
_JUMP_RE = re.compile(
    r"(?:跳到|跳到第|第)\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec|second)", re.I)


def _has(text: str, words) -> bool:
    low = (text or "").lower()
    for w in words:
        wl = str(w).lower()
        if re.fullmatch(r"[a-z']+", wl):
            # 英文按词边界：there 不能命中 here，play 不能命中 player。
            if re.search(rf"\b{re.escape(wl)}\b", low):
                return True
        elif wl in low:
            return True
    return False


def _detect_language(text: str, fallback: str = "zh") -> str:
    text = str(text or "")
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk == 0 and latin >= 3:
        return "en"
    if cjk >= 2 and latin == 0:
        return "zh"
    if latin > cjk * 2 and latin >= 6:
        return "en"
    return fallback


def _lang(language: str | None, fallback: str = "zh",
          question: str = "") -> str:
    lang = (language or "").strip().lower()
    if lang.startswith("en"):
        return "en"
    if lang.startswith("zh"):
        return "zh"
    return _detect_language(question, fallback)


def _answer_key(key: str, lang: str, **kw) -> str:
    zh = {
        "pause": "好，先暂停。",
        "resume": "好，继续播放。",
        "stop": "好，结束播放。",
        "replay": "好，从头再放一遍。",
        "repeat": "好，再讲一遍。",
        "slower": "好，放慢一点。",
        "faster": "好，快一点。",
        "louder": "好，大声一点。",
        "quieter": "好，小一点声。",
        "muted": "好，静音。",
        "ordinal": "你是想找哪一个？先说名字，我就能带你过去。",
        "jump": "好，跳到第 {sec} 秒。",
        "entity": "找到了：{name}在这里。{desc}",
        "text": "这句话在这里：{text}",
        "scene": "找到了这个画面。{caption}",
        "current": "这一帧里有：{names}。{caption}",
        "describe": "这一帧是：{caption}{names}",
        "notfound": "这一页我没有找到“{query}”，换一种说法再问我好吗？",
        "nothing": "这一帧我没有看清可指的对象。",
        "no_visible": "这个位置现在没有可识别的对象。",
    }
    en = {
        "pause": "Okay, pausing.",
        "resume": "Okay, playing.",
        "stop": "Okay, stopping playback.",
        "replay": "Okay, replaying from the start.",
        "repeat": "Okay, one more time.",
        "slower": "Okay, slower.",
        "faster": "Okay, faster.",
        "louder": "Okay, louder.",
        "quieter": "Okay, quieter.",
        "muted": "Okay, muted.",
        "ordinal": "Which one do you mean? Tell me the name and I'll take you there.",
        "jump": "Okay, jumping to {sec} seconds.",
        "entity": "Here is the {name}. {desc}",
        "text": "Here: {text}",
        "scene": "I found that scene. {caption}",
        "current": "In this frame: {names}. {caption}",
        "describe": "This frame shows: {caption}{names}",
        "notfound": "I couldn't find “{query}” here. Could you ask another way?",
        "nothing": "I couldn't find a clear target in this frame.",
        "no_visible": "There is no recognizable object at that spot right now.",
    }
    return (en if lang == "en" else zh).get(key, key).format(**kw)


def _action(kind: str, **kw) -> dict:
    return {"type": kind, **kw}


def _remember(memory: dict | None, **fields) -> None:
    if isinstance(memory, dict):
        memory.update({k: v for k, v in fields.items() if v})


def _ambiguous(cands: list[dict]) -> bool:
    """第一名不够确定，且第二名已达到第一名的 70%：才值得问一句“是A还是B”。

    旧规则要求两者绝对差 <0.12，但置信度是 1.0 / 0.78 / 0.58 这类离散值，
    实测几乎不可能同时满足，澄清分支等于永远不触发。改为相对差距：
    1.0 vs 0.58 直接定位，0.78 vs 0.58（积木城 → 积木/积木城堡）才澄清。
    """
    if INTERACT_GROUNDING == "legacy" or len(cands) < 2:
        return False
    a, b = cands[0], cands[1]
    ca = float(a.get("confidence") or 0)
    cb = float(b.get("confidence") or 0)
    if str(a.get("label")) == str(b.get("label")):
        return False
    # 0.62 是“单个目标可确定”的置信线；第二名至少要达到它的 70%，
    # 才值得占孩子一次注意力去问“是A还是B”。
    ratio = 0.7
    return (ca < 0.95 and cb >= ca * ratio
            and cb >= INTERACT_CLARIFY_MIN * ratio)


def _clarify(base: dict, lang: str, cands: list[dict],
             memory: dict | None) -> dict:
    opts = []
    for c in cands[:2]:
        item = c.get("item") or {}
        kind = str(c.get("kind") or "")
        label = str(c.get("label") or "")
        opts.append({
            "label": label,
            # 下一轮必须继续走定位/高亮，而不是退回开放问答。
            "query": (f"查找{label}" if kind == "text" else f"找到{label}"),
            "kind": kind,
            "entity_id": item.get("entity_id") or "",
            "start_ms": int(item.get("start_ms") or 0),
        })
    _remember(memory, pending_choices=opts)
    if lang == "en":
        answer = f"Did you mean “{opts[0]['label']}” or “{opts[1]['label']}”?"
    else:
        answer = f"你是指“{opts[0]['label']}”还是“{opts[1]['label']}”？"
    return {**base, "answer": answer, "clarify": {"options": opts},
            "actions": [_action("pause")], "resume_policy": "clarify"}


def _pick_choice(query: str, opts: list[dict]) -> dict | None:
    q = str(query or "").strip()
    low = q.lower()
    if not opts:
        return None
    if re.search(r"第一个|第1个|前者|first|former", low):
        return opts[0]
    if re.search(r"第二个|第2个|后者|second|latter", low) and len(opts) > 1:
        return opts[1]
    # “积木城堡”同时包含“积木”：先看完全相等，再取最长的那个标签，
    # 否则点“积木城堡”的候选按钮会命中更短的“积木”。
    for opt in opts:
        if str(opt.get("label") or "") == q:
            return opt
    best = None
    for opt in opts:
        label = str(opt.get("label") or "")
        if label and (label in q or q in label):
            if best is None or len(label) > len(str(best.get("label") or "")):
                best = opt
    return best


def respond(index: dict, question: str, *, frame_time_ms: int | None = None,
            language: str | None = None, video_record: dict | None = None,
            interaction_epoch: int = 0, memory: dict | None = None,
            point_xy: list[float] | None = None) -> dict:
    """同步部分：播放控制 / 定位 / 当前帧 / 文字检索。

    返回 `needs_llm=True` 时由调用方补开放问答；`llm_intent` 说明意图，
    便于上层用全书上下文或场景候选列表做一次短回答。
    """
    q = (question or "").strip()
    book_lang = str((video_record or {}).get("language") or "zh")
    lang = _lang(language, book_lang, q)
    txn = uuid.uuid4().hex[:12]
    base = {"answer": "", "answer_language": lang, "evidence": [],
            "actions": [], "action_transaction_id": txn,
            "interaction_epoch": interaction_epoch,
            "render_id": (video_record or {}).get("render_id", "")}

    if not q:
        return {**base, "answer": _answer_key("notfound", lang, query=q)}

    # 上一轮澄清的选项：孩子说“第一个/城堡”时继续解析，不必重新猜。
    pending = (memory or {}).get("pending_choices") if isinstance(memory, dict) else None
    if pending:
        picked = _pick_choice(q, pending)
        if picked:
            memory.pop("pending_choices", None)
            return respond(index, str(picked.get("query") or ""),
                           frame_time_ms=frame_time_ms, language=language,
                           video_record=video_record,
                           interaction_epoch=interaction_epoch,
                           memory=memory, point_xy=point_xy)
    # 没有候选时的“第二个”不能静默交给 LLM（实测返回空回答，孩子会以为
    # 系统没听见）。给一句明确的反问，再要一次目标名。
    if _ORDINAL_ONLY.match(q):
        return {**base, "answer": _answer_key("ordinal", lang)}

    # 播放控制优先于定位：避免“找到……继续”被“继续”误判成 resuming。
    cmd = not _has(q, _QUESTION)
    if cmd and _has(q, _STOP):
        return {**base, "answer": _answer_key("stop", lang),
                "actions": [_action("stop")]}
    if cmd and _has(q, _REPLAY):
        return {**base, "answer": _answer_key("replay", lang),
                "actions": [_action("seek", time_ms=0),
                            _action("play", resume_policy="play")]}
    if cmd and _has(q, _PAUSE) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("pause", lang),
                "actions": [_action("pause")]}
    if cmd and _has(q, _RESUME) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("resume", lang),
                "actions": [_action("play", resume_policy="resume")]}

    m = _JUMP_RE.search(q)
    if m:
        sec = max(0.0, float(m.group(1)))
        return {**base,
                "answer": _answer_key("jump", lang, sec=int(sec)),
                "actions": [_action("seek", time_ms=int(sec * 1000)),
                            _action("pause")],
                "resume_policy": "locate"}

    # 日常口语的播放调节：慢一点/快一点/大声点，确定性处理，不等 LLM。
    if cmd and _has(q, _SLOWER) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("slower", lang),
                "actions": [_action("rate", factor=0.75)]}
    if cmd and _has(q, _FASTER) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("faster", lang),
                "actions": [_action("rate", factor=1.25)]}
    if cmd and _has(q, _MUTE):
        return {**base, "answer": _answer_key("muted", lang),
                "actions": [_action("volume", volume=0)]}
    if cmd and _has(q, _LOUDER) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("louder", lang),
                "actions": [_action("volume", delta=0.2)]}
    if cmd and _has(q, _QUIETER) and not _has(q, _LOCATE):
        return {**base, "answer": _answer_key("quieter", lang),
                "actions": [_action("volume", delta=-0.2)]}

    # “再讲一遍”是重听当前这一段，不是从头重播整片。
    if cmd and _has(q, _REPEAT):
        start = None
        if frame_time_ms is not None:
            for s in index.get("scenes") or []:
                if int(s.get("start_ms") or 0) <= int(frame_time_ms) < int(
                        s.get("end_ms") or 0):
                    start = int(s.get("start_ms") or 0)
                    break
        if start is None and isinstance(memory, dict):
            start = int(memory.get("last_scene_time") or 0)
        if start is not None:
            return {**base, "answer": _answer_key("repeat", lang),
                    "actions": [_action("seek", time_ms=start),
                                _action("play", resume_policy="play")]}

    # “描述指定视频帧的内容”：有帧号就用当前帧，没有就用当前播放位置。
    # 但“这个/那个”+实时指点时先走下面的指代融合，不能被帧描述抢走；
    # “找一下画面里的字”是文字检索，也不能被“画面里”误判成整帧描述。
    wants_textish = (_has(q, _TEXT_HINT)
                     or _has(q, ("查找", "高亮", "find the word", "highlight")))
    if (_has(q, _DESCRIBE) and not wants_textish
            and not (point_xy and _is_deictic(q))):
        return _describe_frame(index, frame_time_ms, lang, base, video_record)

    # 指代融合：孩子指着某个对象问“这个/那个/它”，优先用实时指点解析，
    # 不再只依赖上一轮记忆。没有 point_xy 时保持原有 last_* 记忆路径。
    if point_xy and frame_time_ms is not None and _is_deictic(q):
        hit = touch(index, int(frame_time_ms), point_xy)
        if hit.get("matched"):
            name = str(hit.get("name") or "")
            desc = str(hit.get("description") or "").strip()
            _remember(memory, last_entity_name=name,
                      last_entity_id=hit.get("entity_id") or "")
            if "叫什么" in q or "名字" in q or re.search(
                    r"what is (it|this)\b", q, re.I):
                ans = f"It is {name}." if lang == "en" else f"它叫{name}。"
            elif "是什么" in q or re.search(r"what is (it|this)\b", q, re.I):
                ans = (f"This is {name}. {desc}" if lang == "en"
                       else f"这是{name}。{desc}")
            else:
                ans = (f"You mean {name}. {desc}" if lang == "en"
                       else f"你指的是{name}。{desc}")
            return {**base, "answer": ans[:120],
                    "evidence": [{"video_id": (video_record or {}).get(
                        "video_id", ""), "time_ms": int(frame_time_ms),
                        "entity_id": hit.get("entity_id") or ""}],
                    "actions": [_action("highlight_entity",
                                        entity_id=hit.get("entity_id") or "",
                                        label=name,
                                        box_xywh_norm=hit.get("box_xywh_norm") or [],
                                        time_ms=int(frame_time_ms)),
                                _action("pause")],
                    "resume_policy": "locate"}

    wants_text = (_has(q, _TEXT_HINT)
                  or _has(q, ("查找", "高亮", "find the word", "highlight"))
                  or (bool(re.search(r"[“\"《][^”\"》]{1,20}[”\"》]", q))
                      and _has(q, ("找到", "find"))))
    if wants_text or _has(q, _TEXT_REF):
        ref = _has(q, _TEXT_REF)
        target = ""
        if ref and isinstance(memory, dict):
            target = str(memory.get("last_text") or "")
        if not target:
            target = q
        hit_text = video_targets.find_text(index, target)
        if (hit_text is None and isinstance(memory, dict)
                and memory.get("last_text")
                and _has(q, ("高亮", "查找", "highlight", "find"))):
            # ASR 把目标读错（KARATE → carrot）时，退回上一轮刚高亮的文字；
            # 这是连续对话里的“这句话”，不是凭空猜目标。
            hit_text = video_targets.find_text(
                index, str(memory.get("last_text") or ""))
        if hit_text:
            text = str(hit_text.get("text") or "")
            if not ref and INTERACT_GROUNDING == "ranked":
                cands = video_targets.find_text_candidates(index, target)
                if _ambiguous(cands):
                    return _clarify(base, lang, cands, memory)
            _remember(memory, last_text=text,
                      last_text_time=int(hit_text.get("start_ms") or 0))
            if _has(q, _MEANING):
                return {**base, "needs_llm": True, "llm_intent": "explain_text",
                        "focus_text": text,
                        "answer_language": lang}
            return {
                **base,
                "answer": _answer_key(
                    "text", lang,
                    text=(text[:36] + "…") if len(text) > 40 else text),
                "evidence": [{"video_id": (video_record or {}).get("video_id", ""),
                              "time_ms": hit_text.get("start_ms", 0),
                              "text": text}],
                "actions": [
                    _action("seek", time_ms=hit_text.get("start_ms", 0)),
                    _action("highlight_text", text=text,
                            box_xywh_norm=hit_text.get("bbox_xywh_norm", []),
                            time_ms=hit_text.get("start_ms", 0)),
                    _action("pause"),
                ],
                "resume_policy": "locate_and_highlight",
            }
        if _has(q, _MEANING) and isinstance(memory, dict) and memory.get("last_text"):
            return {**base, "needs_llm": True, "llm_intent": "explain_text",
                    "focus_text": memory.get("last_text"),
                    "answer_language": lang}
        # “找一下画面里的字”这类没有具体目标的文字检索：直接框出当前帧
        # 所有文字。之前 find_text 拿整句去匹配必然落空，最后掉进 LLM 兜底。
        if (not hit_text and frame_time_ms is not None
                and _has(q, _TEXT_HINT) and not _has(q, _LOCATE)):
            vt_texts = video_targets.visible_texts(index, int(frame_time_ms))
            if vt_texts:
                acts = [_action("highlight_text",
                                text=str(t.get("text") or ""),
                                box_xywh_norm=t.get("bbox_xywh_norm") or [],
                                time_ms=int(frame_time_ms))
                        for t in vt_texts[:4]]
                acts.append(_action("pause"))
                return {**base,
                        # 只画前 4 个框，就别对 13 处文字都说“我框出来了”，
                        # 否则画面里只出现 4 个框，孩子会以为漏了。
                        "answer": (f"This frame has {len(vt_texts)} text items; "
                                   f"I boxed {len(acts) - 1}."
                                   if lang == "en"
                                   else f"这一帧有 {len(vt_texts)} 处文字，"
                                        f"我先框出 {len(acts) - 1} 处。"),
                        "actions": acts,
                        "resume_policy": "locate_and_highlight"}

    # “Where is it? / 它在哪里？”是上一轮定位的追问：直接回到上一目标，
    # 不要再拿整句去猜实体（官方脚本里紧跟“Find the tomato.”出现）。
    if (isinstance(memory, dict)
            and re.search(r"where\s+is\s+it|where's\s+it|它在哪|在哪里", q, re.I)):
        t = int(memory.get("last_scene_time")
                or memory.get("last_text_time") or 0)
        if t:
            return {**base,
                    "answer": ("Here it is." if lang == "en"
                               else "在这里，我带你回去。"),
                    "actions": [_action("seek", time_ms=t),
                                _action("pause")],
                    "resume_policy": "locate"}

    # “去花花那里 / 带我去城堡那边”：口语里没有“找到/在哪”，语义仍是定位。
    # 改写成“X在哪”直接复用下面的实体定位分支（候选澄清、记忆都一致）。
    m_to = re.search(
        r"(?:带我去|走到|去|到)\s*([^\s，。！？,.!?]{1,12}?)\s*"
        r"(?:那里|那儿|这边|那边|跟前|旁边|一下吧|吧)", q)
    if m_to:
        target = str(m_to.group(1) or "").strip()
        if len(target) >= 2:
            q = f"{target}在哪"

    if _has(q, _LOCATE):
        ent = video_targets.find_entity(index, q, lang)
        # 整句 OCR 行不是可定位实体；超过 12 字交给下面的文字检索。
        if ent and ent.get("visible") and len(str(ent.get("name") or "")) <= 12:
            if INTERACT_GROUNDING == "ranked":
                cands = video_targets.find_entity_candidates(index, q)
                if _ambiguous(cands):
                    return _clarify(base, lang, cands, memory)
            vis = ent["visible"][0]
            name = ent.get("name") or ""
            raw_target = video_targets._strip_query(q)
            if (raw_target and name and name in raw_target
                    and len(raw_target) <= 12):
                name = raw_target
            desc = str(ent.get("desc") or "").strip()
            _remember(memory, last_entity_id=ent.get("entity_id"),
                      last_entity_name=name)
            return {
                **base,
                "answer": _answer_key("entity", lang, name=name, desc=desc),
                "evidence": [{
                    "video_id": (video_record or {}).get("video_id", ""),
                    "time_ms": vis.get("start_ms", 0),
                    "entity_id": ent.get("entity_id"),
                }],
                "actions": [
                    _action("seek", time_ms=vis.get("start_ms", 0)),
                    _action("highlight_entity", entity_id=ent.get("entity_id"),
                            label=name,
                            box_xywh_norm=vis.get("bbox_xywh_norm", []),
                            time_ms=vis.get("start_ms", 0)),
                    _action("pause"),
                ],
                "resume_policy": "locate_and_highlight",
            }
        scene = video_targets.find_scene(index, q, lang)
        if scene:
            # “找到‘还不倒’”既像场景又像文字：场景用于跳转，同时把命中的
            # 短句记进 last_text，下一句“这句话什么意思”才有指代。
            hit_text = video_targets.find_text(index, q)
            if hit_text:
                _remember(memory, last_text=str(hit_text.get("text") or ""),
                          last_text_time=int(hit_text.get("start_ms") or 0))
            _remember(memory, last_scene_id=scene.get("scene_id"),
                      last_scene_time=int(scene.get("start_ms") or 0))
            return {
                **base,
                "answer": _answer_key("scene", lang,
                                      caption=str(scene.get("caption") or "")[:24]),
                "evidence": [{
                    "video_id": (video_record or {}).get("video_id", ""),
                    "time_ms": scene.get("start_ms", 0),
                    "scene_id": scene.get("scene_id"),
                }],
                "actions": [_action("seek", time_ms=scene.get("start_ms", 0)),
                            _action("pause")],
                "resume_policy": "locate",
            }
        # “找到……的画面”允许上层用场景候选/LLM 再选一次；普通“找到大象”
        # 仍走确定性未命中，避免编造目标。
        if _has(q, ("画面", "场景", "scene", "frame")):
            return {**base, "needs_llm": True, "llm_intent": "locate_scene",
                    "answer_language": lang}
        # “找到‘还不倒’”这类带引号/无引号的短句：实体/场景都没命中时，
        # 退回文字检索，避免下一句“这句话什么意思”失去指代。
        hit_text = video_targets.find_text(index, q)
        if hit_text:
            text = str(hit_text.get("text") or "")
            _remember(memory, last_text=text,
                      last_text_time=int(hit_text.get("start_ms") or 0))
            return {
                **base,
                "answer": _answer_key(
                    "text", lang,
                    text=(text[:36] + "…") if len(text) > 40 else text),
                "evidence": [{"video_id": (video_record or {}).get("video_id", ""),
                              "time_ms": hit_text.get("start_ms", 0),
                              "text": text}],
                "actions": [
                    _action("seek", time_ms=hit_text.get("start_ms", 0)),
                    _action("highlight_text", text=text,
                            box_xywh_norm=hit_text.get("bbox_xywh_norm", []),
                            time_ms=hit_text.get("start_ms", 0)),
                    _action("pause"),
                ],
                "resume_policy": "locate_and_highlight",
            }
        return {**base, "answer": _answer_key("notfound", lang, query=q)}

    # 当前帧/开放问答：只有明确“描述这一帧/当前画面”才走描述，
    # “这张卡片送给谁”里的“这”是定语，不是要看画面描述。
    if (frame_time_ms is not None
            and _has(q, ("这一帧", "当前画面", "现在画面", "描述", "说说",
                         "describe", "this frame", "current frame",
                         "这是什么"))
            and not re.search(r"what\s+is\s+(this|it)\b|what's\s+this", q,
                              re.I)):
        return _describe_frame(index, frame_time_ms, lang, base, video_record)

    return {**base, "needs_llm": True, "llm_intent": "book_qa",
            "answer_language": lang}


def _describe_frame(index: dict, frame_time_ms: int | None, lang: str,
                    base: dict, video_record: dict | None) -> dict:
    if frame_time_ms is None:
        return {**base, "answer": _answer_key("nothing", lang)}
    frame_time_ms = int(frame_time_ms)
    scene = None
    for s in index.get("scenes") or []:
        if int(s.get("start_ms") or 0) <= frame_time_ms < int(
                s.get("end_ms") or 0):
            scene = s
            break
    visible = video_targets.visible_at(index, frame_time_ms)
    texts = video_targets.visible_texts(index, frame_time_ms)
    names = _unique([e.get("name") for e in visible])
    caption = str((scene or {}).get("caption") or "").strip()
    text_bits = "、".join(_unique([t.get("text") for t in texts])[:4])
    if not caption and not names and not text_bits:
        return {**base, "answer": _answer_key("nothing", lang)}
    detail = caption
    if text_bits:
        detail = (detail + " 画面文字：" + text_bits).strip()
    names_text = ("、".join(names) if lang == "zh" else ", ".join(names))
    if names:
        answer = _answer_key("describe", lang, caption=detail,
                             names=(" 可见：" + names_text) if names_text else "")
    else:
        answer = _answer_key("describe", lang, caption=detail, names="")
    actions = []
    if visible:
        # 把每个可见实体的框一起发下去：前端按 boxes 循环画，多目标才真的
        # 有框（只给 entity_id 时前端只能留一段文字）。
        boxes = []
        covered = 0.0
        for e in sorted(visible, key=lambda x: _box_area(
                (x.get("visible") or {}).get("bbox_xywh_norm")), reverse=True):
            box = (e.get("visible") or {}).get("bbox_xywh_norm") or []
            if len(box) < 4:
                continue
            boxes.append({"entity_id": e.get("entity_id") or "",
                          "label": str(e.get("name") or ""),
                          "box_xywh_norm": box})
            covered += _box_area(box)
            # 按面积从大到小累计：大字/主角先画，覆盖到 60% 或 6 个就停，
            # 避免一页 13 行 OCR 全画出来糊满整帧。
            if len(boxes) >= 6 or covered >= 0.6:
                break
        actions.append(_action(
            "highlight_many",
            entities=[b["entity_id"] for b in boxes],
            boxes=boxes, time_ms=frame_time_ms))
    if scene:
        actions.append(_action("pause"))
    return {**base, "answer": answer,
            "evidence": [{"video_id": (video_record or {}).get("video_id", ""),
                          "time_ms": frame_time_ms,
                          "scene_id": (scene or {}).get("scene_id")}],
            "actions": actions}


def context_at(index: dict, frame_time_ms: int | None = None,
               query: str = "") -> str:
    """给 LLM 的最小全书上下文：定位段落 + 当前场景 + 对话目标。"""
    parts = []
    if frame_time_ms is not None:
        for s in index.get("scenes") or []:
            if int(s.get("start_ms") or 0) <= int(frame_time_ms) < int(
                    s.get("end_ms") or 0):
                parts.append(f"当前画面：{s.get('caption')}")
                if s.get("page_text"):
                    parts.append(f"画面对应原文：{str(s.get('page_text'))[:800]}")
                break
    scene = video_targets.find_scene(index, query) if query else None
    if scene:
        parts.append(f"相关画面（{scene.get('start_ms', 0) / 1000:.1f}s）："
                     f"{scene.get('caption')}")
        if scene.get("page_text"):
            parts.append(f"相关原文：{str(scene.get('page_text'))[:800]}")
    for s in index.get("scenes") or []:
        if s.get("caption") and s is not scene:
            parts.append(f"{s.get('start_ms', 0) / 1000:.1f}s：{s.get('caption')}")
    return "\n".join(parts)[:3000]


def _display_name(ent: dict) -> str:
    """点击介绍用最好读的名字：优先“包含本体名的中文长别名”，不要拼音。"""
    base = str(ent.get("name") or "").strip()
    aliases = [str(a).strip() for a in (ent.get("aliases") or [])]
    cjk = [a for a in aliases
           if base and base in a and 2 <= len(a) <= 12
           and re.search(r"[\u3400-\u9fff]", a)
           and not re.fullmatch(r"[a-z]+", a)]
    if cjk:
        return max(cjk, key=len)
    return base or (aliases[0] if aliases else "")


def touch(index: dict, frame_time_ms: int, point_xy: list[float]) -> dict:
    """点击命中：当前帧可见对象/文字中，bbox 包含点击点的最小面积者。"""
    from backend.agents import frame_targets
    x, y = float(point_xy[0]), float(point_xy[1])
    best_ent = None
    for ent in video_targets.visible_at(index, int(frame_time_ms)):
        vis = ent.get("visible") or {}
        # AI 视频启用关键帧跟踪后，按当前播放时间取轨迹框；静态页退回原框。
        box = frame_targets.box_at(vis, int(frame_time_ms)) or []
        if not _inside(box, x, y):
            continue
        area = float(box[2]) * float(box[3])
        if best_ent is None or area < best_ent[0]:
            best_ent = (area, ent, box, "entity")
    # 对象优先于文字：点“积木城堡”不应被同位置的单字“木”抢走。
    if best_ent is not None:
        best = best_ent
    else:
        best_text = None
        for item in video_targets.visible_texts(index, int(frame_time_ms)):
            text = str(item.get("text") or "")
            if len(text) < 2:
                continue
            box = item.get("bbox_xywh_norm") or []
            if not _inside(box, x, y):
                continue
            area = float(box[2]) * float(box[3])
            if best_text is None or area < best_text[0]:
                best_text = (area, item, box, "text")
        best = best_text
    if best is None:
        return {"matched": False, "reason": "这一帧的该位置没有可识别对象",
                "box_xywh_norm": []}
    _, obj, box, kind = best
    if kind == "entity":
        name = _display_name(obj)
        desc = str(obj.get("desc") or "").strip()
        if not desc:
            desc = _entity_desc(index, obj)
        return {
            "matched": True, "kind": "entity",
            "entity_id": obj.get("entity_id"),
            "name": name, "text": name,
            "box_xywh_norm": box,
            "frame_time_ms": int(frame_time_ms),
            "description": desc,
            "text_hint": video_targets.find_text(index, name),
        }
    text = str(obj.get("text") or "")
    return {
        "matched": True, "kind": "text", "text": text,
        "name": text, "box_xywh_norm": box,
        "frame_time_ms": int(frame_time_ms),
        "description": f"画面文字：{text}",
    }


def _box_area(box) -> float:
    if not box or len(box) < 4:
        return 0.0
    try:
        return max(0.0, float(box[2]) * float(box[3]))
    except (TypeError, ValueError):
        return 0.0


def _inside(box, x: float, y: float) -> bool:
    if not box or len(box) < 4:
        return False
    bx, by, bw, bh = [float(v) for v in box[:4]]
    return bx <= x <= bx + bw and by <= y <= by + bh


def _entity_desc(index: dict, ent: dict) -> str:
    desc = str(ent.get("desc") or "").strip()
    if desc:
        return desc[:120]
    visible = ent.get("visible") or []
    if isinstance(visible, dict):
        visible = [visible]
    shot_ids = [v.get("shot_id") for v in visible if isinstance(v, dict)]
    for scene in index.get("scenes") or []:
        if scene.get("scene_id") in shot_ids:
            cap = str(scene.get("caption") or "").strip()
            if cap:
                return cap[:80]
    return ent.get("name", "")


def _unique(items):
    out = []
    for x in items:
        x = str(x or "").strip()
        if x and x not in out:
            out.append(x)
    return out
