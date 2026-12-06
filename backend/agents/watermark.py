"""书页水印/版权声明过滤（纯文本、无 IO、可离线单测）。

真机样本页（`book01_p2.png`）把参赛水印识别进了正文：
「仅供第二届北京市大学生……请勿外传」。它会被 VLM/OCR 当成绘本原文，
进而污染故事、问答和指读锚点。这里只删**明确的水印/版权声明**，
不碰正常故事句；宁可漏删一句，也不误删孩子书里的内容。
"""
from __future__ import annotations

import re

# 水印常见句式：只匹配声明本身，长度受限，避免吞掉后面的故事。
_PATTERNS = (
    # 没有结尾标点的参赛声明（OCR 常把半行截断），到行尾一起删。
    re.compile(r"仅供[^。！？\n]{0,120}"),
    # 只删声明词本身，不能把后面的正常故事一起吞掉（样本：“请勿外传我的秘密”）。
    re.compile(r"请勿(?:外传|外|传播|复制|转载|使用|拍照|扫描"
               r"|以任何形式传播)"),
    re.compile(r"(?:第[一二三四五六七八九十]+届)?北京市大学生"
               r"[^。！？\n]{0,80}"),
    re.compile(r"[^\n]{0,24}(?:参赛|赛题)[^。！？\n]{0,80}"),
    re.compile(r"[^\n]{0,24}(?:创新|创作|绘本|绘画|故事)大赛"
               r"[^。！？\n]{0,80}"),
    re.compile(r"内部资料[^。！？\n]{0,40}"),
    re.compile(r"版权所有[^。！？\n]{0,60}"),
    re.compile(r"翻印必究"),
    re.compile(r"未经[^。！？\n]{0,50}?(?:许可|授权)"
               r"[^。！？\n]{0,30}?(?:复制|转载|传播|使用)"),
    re.compile(r"水印"),
)
# 单行只剩标点/空白时也丢掉。
_ONLY_PUNCT = re.compile(r"^[\s，。！？、；：,.!?;:（）()【】\[\]—\-…·]*$")
# OCR 会把水印切成半行，逐行判断时不能只依赖完整句式。
_STRONG_MARKERS = (
    "仅供", "请勿", "参赛", "赛题", "北京市大学生", "创新大赛",
    "创作大赛", "绘本大赛", "版权所有", "翻印必究", "内部资料", "水印",
)


def is_watermark(text: str) -> bool:
    """整行是否是水印/版权声明（用于 OCR 行过滤）。"""
    s = str(text or "").strip()
    if not s or _ONLY_PUNCT.match(s):
        return False
    if any(m in s for m in _STRONG_MARKERS):
        return True
    return any(p.search(s) for p in _PATTERNS)


def clean_text(text: str) -> str:
    """删除文本中的水印片段，保留正常句子。"""
    s = str(text or "")
    if not s:
        return ""
    for p in _PATTERNS:
        s = p.sub("", s)
    # 删除后常留下双空格/空行；收敛但不改变原句标点。
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def filter_rows(rows) -> list[dict]:
    """过滤 OCR 行列表，保留原行结构（box/score 不动）。"""
    return [r for r in (rows or [])
            if not is_watermark(str(r.get("text") or ""))]
