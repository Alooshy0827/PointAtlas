"""把一段回答切成"可以边合成边播"的句子段（纯函数，零依赖）。

为什么要有这个模块
------------------
语音链路的串行等待是最贵的：等 LLM 出完整段 → 等 TTS 合成完整段 → 才开始
出声。同一份计算量，只把"整段合成"换成"首段合成完就先播"，孩子的等待就
从"整段"降到"第一句"。

外部基线（2026-11 调研，见 docs/semantics 与轮次记录）：
  * 句级流水线是语音延迟里杠杆最大的一项：串行约 2.0 s，句级约 0.6 s，
    计算量不变，只是顺序变了。
  * 不能按词切：TTS 需要完整句子才有自然语调，逐词 flush 会变得机器味。
  * 需要有最小缓冲（15–25 字符），否则会出现"好。""嗯。"这种碎片段，
    每段一次合成调用的固定开销反而更慢。
  * 流结束时必须 flush 残余（模型经常以半句结束）。

所以这里的规则是：**只在句末标点切**、**太短的段并到下一段**、**太长的段
尽量在逗号处再切**、**残余一定输出**。

最强的不变量
------------
`"".join(split_segments(t)) == t`，对所有 t 成立（含空串、纯标点、未闭合
引号）。这条不变量保证分段是"播放层面的切分"，不丢字、不改字——孩子的
回答不会因为优化而少半句。
"""
from __future__ import annotations

# 句末标点：中文句号问号叹号分号、英文对应、省略号、换行。
# 分号算弱断点：语义上仍是并列分句，播出来有停顿感，切成两段不突兀。
_TERMINATORS = "。！？!?；;…\n"

# 段末可能跟着的收尾符号，必须并进前一段（不能单独成段）。
_CLOSERS = "」』”’）)》】〕］}])、，,."

# 成对符号：在这些里面时不切（引号/括号内的句号不算断句）。
_PAIRS = {"「": "」", "『": "』", "“": "”", "‘": "’",
          "（": "）", "(": ")", "《": "》", "【": "】", "〔": "〕"}
_CLOSER_SET = frozenset(_PAIRS.values())

# 长段二次切分的候选点（有停顿但不断句）。
_SOFT = "，,、"


def _quote_depths(text: str) -> list[int]:
    """逐字符的"嵌套深度"（在任何成对符号内部时 > 0）。

    只做一层够用的近似：开符号 +1、闭符号 -1（下限 0）。不追求严格配对，
    目标只是"别在引号中间断句"。
    """
    depth = 0
    out = []
    for ch in text:
        if ch in _PAIRS:
            depth += 1
            out.append(depth)          # 开符号本身算"里面"
            continue
        if ch in _CLOSER_SET:
            depth = max(0, depth - 1)
            out.append(depth)
            continue
        out.append(depth)
    return out


def _hard_cut_points(text: str, depths: list[int]) -> list[int]:
    """所有可行的硬切位置（切在这个下标之前）。"""
    cuts = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        # 英文句号只有在"后接空白/收尾/结尾"时才算断句：否则 "3.5"、"Mr."
        # 这类会被切碎。中文全角句号没有歧义，直接算。
        is_end = ch in _TERMINATORS or (
            ch == "." and (i + 1 >= n or text[i + 1].isspace()
                           or text[i + 1] in _CLOSERS))
        if is_end and depths[i] == 0:
            j = i + 1
            # 连续的终结符（"？！"、"……"）一起吃掉，后面紧跟的收尾符号也并进来
            while j < n and (text[j] in _TERMINATORS or text[j] in _CLOSERS
                             or (text[j] == "." and j + 1 < n
                                 and text[j + 1] == ".")):
                j += 1
            cuts.append(j)
            i = j
            continue
        i += 1
    return cuts


def _slice_by_cuts(text: str, cuts: list[int]) -> list[str]:
    out = []
    start = 0
    for c in cuts:
        if c > start:
            out.append(text[start:c])
            start = c
    if start < len(text):
        out.append(text[start:])
    return out


def _merge_short(parts: list[str], min_chars: int) -> list[str]:
    """把短于 min_chars 的段并到下一段（最后一段并到上一段）。

    目的是避开"好。""嗯！"这种碎片：单独合成一次要付固定开销，播出来还
    像卡了一下。合并后语义仍然是连续的，孩子听不出差别。
    """
    if min_chars <= 0 or len(parts) <= 1:
        return parts
    out: list[str] = []
    buf = ""
    for p in parts:
        buf += p
        if len(buf.strip()) >= min_chars:
            out.append(buf)
            buf = ""
    if buf:
        if out:
            out[-1] += buf          # 尾巴太短：并进上一段，不单独成段
        else:
            out.append(buf)
    return out


def _split_long(part: str, max_chars: int, min_chars: int) -> list[str]:
    """单段超过 max_chars 时，尽量在逗号/顿号处再切一刀。

    找不到合适逗号就按长度硬切（中文逐字切不会切断词；英文补一个空格
    回退，避免把单词劈两半）。
    """
    if max_chars <= 0 or len(part) <= max_chars:
        return [part]
    out = []
    rest = part
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = -1
        # 取窗口内最靠后的软断点（"最后一个逗号"），切出来的前半段最长、
        # 段数最少——每多一段就多一次 TTS 调用的固定开销。
        for ch in _SOFT:
            pos = window.rfind(ch)
            if pos >= min_chars - 1 and pos + 1 > cut:
                cut = pos + 1
        if cut <= 0:
            cut = max_chars
            # 英文：别把单词劈开，往回找一个空格
            if (rest[cut - 1].isascii() and rest[cut - 1].isalnum()
                    and rest[cut].isascii() and rest[cut].isalnum()):
                sp = rest.rfind(" ", max(1, cut - 8), cut)
                if sp > 0:
                    cut = sp + 1
        out.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        out.append(rest)
    return out


def split_segments(text: str, min_chars: int = 15, max_chars: int = 48,
                   max_segments: int = 8) -> list[str]:
    """把 text 切成有序段；空文本返回 []，拼回原文逐字相等。

    min_chars: 段的最小长度（太短就并进下一段），0 表示不合并。
    max_chars: 段的软上限（超过就找逗号再切），0 表示不限。
    max_segments: 段数上限，超过就把尾部全部并进最后一段——避免一次回答
        触发十几次 TTS 调用，反而把总时长拖长。
    """
    if not text:
        return []
    if not text.strip():
        return [text]

    depths = _quote_depths(text)
    cuts = _hard_cut_points(text, depths)
    parts = _slice_by_cuts(text, cuts)
    parts = _merge_short(parts, min_chars)

    expanded: list[str] = []
    for p in parts:
        expanded.extend(_split_long(p, max_chars, min_chars))
    parts = _merge_short(expanded, min_chars)

    if max_segments > 0 and len(parts) > max_segments:
        head = parts[:max_segments - 1]
        head.append("".join(parts[max_segments - 1:]))
        parts = head
    return parts
