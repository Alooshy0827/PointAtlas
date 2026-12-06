"""指读高亮：讲述/朗读时把光打在"正在读的那一行"上（纯函数，零 pygame）。

## 为什么值得做

投影绘本的物理铁律是"只能加光，不能遮挡印刷内容"。这条限制反过来给了我们
一个别人做不到的能力：**光可以落在纸面上任何位置**。孩子听到哪一句、光就
亮在哪一行，视线不用在"听的声音"和"整页画"之间来回找——这是纸质书 + 投影
独有的指读体验，平板和点读笔都做不到（它们得先盖住纸）。

## 为什么用行级而不是逐字

`text_spans` 是 OCR 行框，一行几个字到十几个字。逐字高亮需要字级坐标，
现在没有；行级的视觉收益已经占大部分（"读到这段了"），而实现成本低一个
数量级。等以后有了字级 bbox，只要换 `build_cues` 的切分粒度，渲染层不用动。

## 时间怎么分

TTS 音频是连续的，没有逐句时间戳。用**字符数比例**分摊总时长：
中文 TTS 的语速在同一句内基本恒定，按字数分已经足够准（每行误差通常在
100 ms 内，人眼感知不到光和声音错位）。标点不发音，先剔掉再计数。

设计取舍：
  - 没有音频时长（no-audio 模式 / 音频还没就绪）时返回空清单，渲染层直接跳过——
    宁可不亮，也不亮错位置。
  - 行数很少（<2）时不启用：整页就一行时"高亮"等于整页发光，没有意义。
"""

from __future__ import annotations

import re

# 不发音的字符：标点、空白。按"发音字数"分配时间才对得上耳朵。
_SILENT = re.compile(r"[\s，。、；：！？…—～·「」『』“”‘’（）()《》〈〉,.!?;:\"'\-]")

# 少于这么多行就不做高亮（整页一行时高亮等于整页亮）
MIN_LINES = 2


def _spoken_len(text: str) -> int:
    """一句话里真正发音的字数。"""
    return len(_SILENT.sub("", str(text or "")))


def _bbox_ok(bbox) -> bool:
    if not bbox or len(bbox) != 4:
        return False
    try:
        x, y, w, h = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return False
    return w > 0.005 and h > 0.003 and 0 <= x <= 1 and 0 <= y <= 1


def build_cues(spans, duration: float, min_chars: int = 1) -> list[dict]:
    """把文字行框摊成时间轴：[{t0, t1, bbox, text}]。

    spans 来自页档案 `text_spans`（[{"text","bbox","source","aux"}]）。
    duration 是这一段音频的总时长（秒）。返回按时间升序。
    """
    try:
        total = float(duration or 0.0)
    except (TypeError, ValueError):
        return []
    if total <= 0:
        return []

    rows = []
    for s in spans or []:
        if not isinstance(s, dict) or s.get("aux"):
            continue
        bbox = s.get("bbox")
        if not _bbox_ok(bbox):
            continue
        text = str(s.get("text") or "").strip()
        n = _spoken_len(text)
        if n < int(min_chars):
            continue
        rows.append({"text": text, "bbox": [float(v) for v in bbox], "n": n})

    if len(rows) < MIN_LINES:
        return []
    # 阅读顺序：先上后下，同一行内先左后右。OCR 返回的顺序不保证。
    rows.sort(key=lambda r: (round(r["bbox"][1] / 0.01), r["bbox"][0]))

    total_chars = sum(r["n"] for r in rows) or 1
    cues = []
    t = 0.0
    for r in rows:
        span = total * (r["n"] / total_chars)
        cues.append({"t0": round(t, 3), "t1": round(t + span, 3),
                     "bbox": r["bbox"], "text": r["text"]})
        t += span
    return cues


def current_cue(cues, t: float) -> dict | None:
    """当前时刻该亮哪一行。超出范围返回 None（讲完了就别亮着）。"""
    return _cue_at(cues, t)[1]


def cue_index(cues, t: float) -> int:
    """当前行索引；未开始或已结束返回 -1。"""
    return _cue_at(cues, t)[0]


def _cue_at(cues, t: float) -> tuple[int, dict | None]:
    try:
        now = float(t)
    except (TypeError, ValueError):
        return -1, None
    for i, c in enumerate(cues or []):
        if c["t0"] <= now < c["t1"]:
            return i, c
    return -1, None


def prev_cue(cues, t: float) -> dict | None:
    """刚读完的那一行。

    双色高亮要它：当前行亮、上一行留一点余光，孩子能看出"读到哪儿了"，
    而不用整页都亮着（那样等于没高亮）。只回看一行是刻意的——留太多行会
    让整页越来越亮，反而失去指示作用。
    """
    i, _cur = _cue_at(cues, t)
    if i <= 0:
        return None
    return cues[i - 1]


def fade(cue: dict, t: float, fade_s: float = 0.12) -> float:
    """行内亮度：进入/离开时淡入淡出，避免硬切造成的"闪烁感"。"""
    if not cue:
        return 0.0
    try:
        now = float(t)
    except (TypeError, ValueError):
        return 0.0
    f = max(0.02, float(fade_s))
    into = now - cue["t0"]
    left = cue["t1"] - now
    if into < 0 or left < 0:
        return 0.0
    return max(0.0, min(1.0, min(into / f, left / f)))
