"""Narrow follow-ups where sharing a noun or generic verb is insufficient."""
from __future__ import annotations

import re


_CLASSIFY = re.compile(r"哪几[种类]|哪些(?:种类|类别|类型)|分(?:为|成)哪|怎么(?:分[类组]|划分)")
_LIST = re.compile(r"(?:分为|分成|有|包括|列[出举]|提到|比如|例如|分别是|主要是|一类是|一种是)"
                   r"[^。！？]{1,28}(?:、|和|以及|还有|另一[种类]|及)[^，。！？]{1,18}")
_MOUNT = re.compile(r"(?:为什么|为啥|为何)[^，。！？]{0,10}?(?:挂|装|安|固定|系|套|插|放|绑|贴|设)(?:在|到)"
                    r"([\u3400-\u9fff]{2,10})(?=[，。！？?]|$)")
_RAISE = re.compile(r"(?:为什么|为何|为啥)[^，。！？]{0,18}(?:撑起|架起|垫高|架高|抬高|支起|托起)")
_FORCE = re.compile(r"(?:推|吹|冲|打|敲|压|拉|拍)(?:动|击)?(?:到|在|向)?(?:哪里|哪儿|哪个部位|什么位置)")
_LOCATION = re.compile(r"边缘|外沿|外圈|两侧|一侧|一端|中间|中心|顶部|底部|上方|下方|末端|侧面|"
                       r"(?:冲击|打在|落在|作用在|拍在|压在|推着|推动|推在|吹在|吹到|敲在|推到|冲在|冲到)"
                       r"[^，。！？]{1,12}(?:上|处|面|板|片|端|边|侧|部|柄|把)")
_REASON = re.compile(r"因为|为了|这样|便于|方便|用来|能|让|使|起到|可以|用作|有助于|避免|防止|既|象征|寓意|寄托|希望|愿望|好像|看起来像|像是|之意|作为|底座")
_PLACEMENT = re.compile(r"[^，。]{1,10}(?:上|下|处|旁|边|内|外|层)(?:安放|放置|放着|摆放|装有|安有|是|有)[^，。]{1,12}")


def mounting_place(question: str) -> str:
    match = _MOUNT.search(question)
    if not match:
        return ""
    place = re.sub(r"(?:上面|里面|外面|旁边|下方|上方|[上下里内外边处前后呢呀啊的])+$", "", match[1])
    return "" if place in ("这", "那", "它") else place


def focus_hint(question: str) -> str:
    """Only fixed instructions. Never copy a question into a lookup or review hint."""
    if _CLASSIFY.search(question):
        return "列出文中所说的各类名称。区分作者举例和严格分类，不自行推断等级、总数或分类标准。"
    if mounting_place(question):
        return "直接讲这个位置或造型与部件怎样配合。装饰图案可用“看起来像”解释。只说外形和作用，省略内部连接、安装步骤和寓意。"
    if _RAISE.search(question):
        return "直接说明为什么要把它抬高或撑起来，留出空间有什么作用。不能只复述整体用途。"
    if _FORCE.search(question):
        return "明确说出受力的部位和效果。不能只重复物品名称或指定唯一位置。"
    return ""


def grouped_by_position(text: str) -> bool:
    return len(_PLACEMENT.findall(text)) >= 2


def position_evidence(question: str, evidence: str) -> str:
    """Select a complete parallel description when a list mixes names and roles."""
    if ((question and not _CLASSIFY.search(question)) or not _LIST.search(evidence)
            or re.search(r"按|根据|标准|作者|文中|原文|刚才", question)
            or re.search(r"不|未|仅|可能|也许|通常|有时|一般|如果|部分|争议|除了|但是", evidence)):
        return ""
    _, _, tail = evidence.partition("。")
    return tail if tail.startswith("其中") and grouped_by_position(tail) else ""


def covers_focus(text: str, question: str, label: str) -> bool | None:
    """None leaves less constrained questions to the ordinary intent checks."""
    if _CLASSIFY.search(question):
        return bool(_LIST.search(text) or grouped_by_position(text))
    if place := mounting_place(question):
        # A body part can be written as a compound or described separately.
        place = place.replace("嘴", "口")
        normalized = text.replace("嘴", "口")
        located = any(place[i:i+2] in normalized for i in range(max(1, len(place)-1)))
        if len(place) == 2 and place[-1] == "口":
            located |= place[0] in normalized and bool(re.search(r"口|衔|咬", normalized))
        return located and bool(_REASON.search(text))
    if _RAISE.search(question):
        return bool(re.search(r"撑起|架起|垫高|架高|抬高|支起|托起|悬空|高度|留出|间距|离开|支撑|抬起|距离|空隙", text)
                    and _REASON.search(text))
    if _FORCE.search(question):
        reduced = text.replace(label, "") if label else text
        # The moving object often appears verbatim in the second clause.
        for moving in re.findall(r"[，,]\s*([\u3400-\u9fff]{2,6}?)(?:才|就|会|能)", question):
            reduced = reduced.replace(moving, "")
        return bool(_LOCATION.search(reduced) and re.search(r"冲|吹|击|压|推|敲|带动|受力|转|动|拉|拍", text))
    return None
