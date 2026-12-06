"""跟读检测：复用现有 ASR，做字级对齐（纯规则，零新模型、零联网）。

## 为什么不用商业语音评测

驰声、讯飞 ISE、微信智聆都能给音素级评分，但都要联网 + Key。赛场断网就废，
且一次调用几百毫秒。我们已经有 sense-voice 做 ASR，复用它做**完整性检查**
足够支撑"跟读"这件事——孩子需要的不是 87.5 分，而是"这个字再读一次"。

## 核心设计判断：不判对错，只判完整性

ASR 会把同音字认错（"城堡"→"成保"），把轻声吞掉，把儿化音合并。拿它判
"读错了"会频繁冤枉孩子——而冤枉一次，孩子就不肯再读了。

但"**漏读**"是可靠信号：目标句里有这个字、识别结果里没有，那不是被认错
（认错会占一个位置），而是真的没读。

所以对齐时按操作类型分流：
  - `equal`    → 读到了
  - `replace`  → 位置对上了但字不同 → **算读到了**（大概率是同音误识）
  - `delete`   → 目标有、结果无 → **漏读**（唯一会报告的问题）
  - `insert`   → 多读了字（不影响完整度，只记个数）

完整度 = (equal + replace) 字数 / 目标字数。

## 儿童友好原则

低分不指责。0.6 以下不说"你读错了"，说"我们一起再读一遍"；漏字只点一个
（≤2 个），点多了孩子记不住也挫败。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

# 只保留汉字/字母/数字参与对齐：标点、空格、引号在朗读里本来就不发音，
# 留着会让"少一个句号"也算漏读。
_KEEP = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]")

# 完整度分档。低于 TRY 档不展示具体漏字，只邀请再读一次。
GREAT = 0.92
GOOD = 0.60

# 一次最多点几个漏字：点多了孩子记不住，也容易挫败。
MAX_HINT_CHARS = 2


def normalize(text: str) -> str:
    """去掉不发音的字符，统一小写（英文跟读用）。"""
    return "".join(_KEEP.findall(str(text or ""))).lower()


def compare(target: str, heard: str, thresholds=None) -> dict:
    """把"听到的"和"要读的"做字级对齐。

    `thresholds=(great, good)` 分龄门槛：年龄越小越宽容（发音器官没长好，
    苛刻只会打击）。不给就用模块默认。
    返回：
      ratio      完整度 0~1（equal+replace 占比）
      level      great / good / try
      missing    漏读的字（去重、最多 MAX_HINT_CHARS 个）
      extra      多读的字数
      target_len 目标字数（0 表示没得比）
    """
    great, good = (thresholds or (GREAT, GOOD))
    t = normalize(target)
    h = normalize(heard)
    if not t:
        return {"ratio": 0.0, "level": "try", "missing": [],
                "extra": 0, "target_len": 0}
    if not h:
        # 完全没听到：可能孩子没开口，也可能录音失败。都按"再读一次"处理。
        return {"ratio": 0.0, "level": "try", "missing": [],
                "extra": 0, "target_len": len(t)}

    sm = SequenceMatcher(None, t, h, autojunk=False)
    matched = 0
    missing: list[str] = []
    extra = 0
    for tag, i1, i2, _j1, _j2 in sm.get_opcodes():
        if tag == "equal":
            matched += i2 - i1
        elif tag == "replace":
            # 位置对上了：算读到（ASR 同音误识不该算孩子错）
            matched += i2 - i1
        elif tag == "delete":
            # 目标有、结果无：真漏读
            missing.extend(list(t[i1:i2]))
        elif tag == "insert":
            extra += _j2 - _j1
            continue
    ratio = matched / len(t)
    if ratio >= great:
        level = "great"
    elif ratio >= good:
        level = "good"
    else:
        level = "try"
    # 长句（≥8 字）只漏一个不算问题：11 字漏 1 是 91%，但按比例会被压到
    # "good"，然后提示"少了一个字"——对一句已经读得很顺的长句来说，
    # 这句提示纯属打断。短句（7 字以内）漏一个就该点出来，因为占比大。
    if level != "great" and len(t) >= 8 and len(missing) <= 1 and ratio >= 0.85:
        level = "great"
    # 漏字去重保序，最多两个
    uniq = list(dict.fromkeys(missing))[:MAX_HINT_CHARS]
    # 完整度够高时不必点漏字（避免"你少读了一个字"打断成就感）
    if level == "great":
        uniq = []
    return {"ratio": round(ratio, 3), "level": level, "missing": uniq,
            "extra": extra, "target_len": len(t)}


# 分档话术：先肯定，再给下一步。不出现"错/不对/失败"这类词。
PRAISE = {
    "great": (
        "读得真准，一个字都没落下！",
        "哇，这句你读得很顺！",
    ),
    "good": (
        "大部分都读到了，还差一点点。",
        "很接近了，我们一起把这句补完整。",
    ),
    "try": (
        "我们一起再读一遍好不好？我读一句你跟一句。",
        "没关系，慢慢来，我陪你一起读。",
    ),
}


def hint_for(result: dict, index: int = 0) -> str:
    """把比较结果变成一句可以对孩子说的话。"""
    level = str((result or {}).get("level") or "try")
    lines = PRAISE.get(level) or PRAISE["try"]
    base = lines[int(index) % len(lines)]
    missing = list((result or {}).get("missing") or [])
    if level in ("good", "try") and missing:
        chars = "、".join(f"“{c}”" for c in missing)
        return f"{base}这个字我们再看看：{chars}"
    return base


def is_pass(result: dict, thresholds=None) -> bool:
    """是否算"跟读通过"（用于生字本：通过的就不再重复提示）。"""
    great = (thresholds or (GREAT, GOOD))[0]
    return float((result or {}).get("ratio") or 0.0) >= great


# 分档 → 投影端表现。**不显示分数、不显示红叉**：
# 纸书场景里任何评分界面都会把亲子共读变成考试。只用"光和一句话"。
TONES: dict[str, dict] = {
    "great": {"glow": "L2", "rings": 2, "say": "读得真准，一个字都没落下"},
    "good": {"glow": "L1", "rings": 1, "say": "大部分都读到了，还差一点点"},
    "try": {"glow": "L1", "rings": 0, "say": "我们一起再读一遍"},
}


def tone(result: dict) -> dict:
    """把比较结果映射成分级反馈（给投影端决定光效与话术）。"""
    level = str((result or {}).get("level") or "try")
    base = dict(TONES.get(level) or TONES["try"])
    base["level"] = level
    base["text"] = hint_for(result)
    base["missing"] = list((result or {}).get("missing") or [])
    base["ratio"] = float((result or {}).get("ratio") or 0.0)
    return base
