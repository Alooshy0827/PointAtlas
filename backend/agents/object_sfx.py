"""点读音效：指到动物/车/乐器时，"叫一声"再说是谁。

## 为什么不用音效文件

最直觉的做法是准备一套动物叫声 mp3，命中就播。但：

- 素材要打包进 `models/` 或 `data/`，换机器/现场拷贝容易漏；
- 混音要跟 TTS 抢声道（`voice.play` 只有一个主声道）；
- 儿童绘本里的"叫声"本来就是**拟声词**（"汪汪""喵呜"），TTS 念出来的
  语感跟真人讲故事时是一样的。

所以这里走**拟声词 + TTS**：命中"小狗"就在回答前加一句"汪汪！"。
零素材、零声道冲突、离线可用，而且天然支持任意新物体（加一行映射即可）。

## 边界

- 只对 `kind="object"` 生效；指文字（`kind="text"`）不加拟声词。
- 一个物体只加**一次**：`on_object()` 每次调用都返回，由调用方决定是否拼进
  第一句；重复指同一个物体不重复叫（孩子会烦）。
- 匹配用"最长关键词优先"：`"小鸡"` 应该命中鸡而不是"小"。
"""

from __future__ import annotations

import re

# (正则, 拟声词)。顺序即优先级：越具体的写在越前面。
_SFX: tuple[tuple[str, str], ...] = (
    (r"小狗|狗|犬", "汪汪"),
    (r"小猫|猫|猫咪", "喵呜"),
    (r"小鸭|鸭子|鸭", "嘎嘎"),
    (r"小鸡|公鸡|母鸡|鸡", "咯咯哒"),
    (r"小牛|奶牛|牛", "哞——"),
    (r"小羊|绵羊|山羊|羊", "咩咩"),
    (r"小鸟|麻雀|鸟|雀", "叽叽喳喳"),
    (r"青蛙|蛙", "呱呱"),
    (r"小猪|猪", "哼哼"),
    (r"小马|马", "咴咴"),
    (r"老鼠|小鼠|鼠", "吱吱"),
    (r"蜜蜂|蝴蝶|虫子|虫", "嗡嗡"),
    (r"狮子|老虎", "吼——"),
    (r"狼", "嗷呜"),
    (r"大象", "呜——"),
    (r"下雨|小雨|雨", "哗啦啦"),
    (r"风", "呼呼"),
    (r"打雷|雷", "轰隆隆"),
    (r"小河|溪水|河流|水", "哗哗"),
    (r"火车", "呜——哐当哐当"),
    (r"汽车|小车|车", "嘀嘀"),
    (r"飞机", "嗡嗡——"),
    (r"自行车|单车", "铃铃铃"),
    (r"电话|手机", "叮铃铃"),
    (r"门", "吱呀"),
    (r"鼓", "咚咚"),
    (r"喇叭|号", "嘟嘟"),
)

_COMPILED = tuple((re.compile(p), w) for p, w in _SFX)

# 已经叫过的物体（本次进程内）。key = 页 + 物体名，换页自动失效。
_SAID: dict[str, set[str]] = {}


def onomatopoeia(name: str) -> str:
    """物体名 → 拟声词；没有匹配返回空串。

    用"名字里出现关键词"匹配，且按 _SFX 的顺序（具体 → 笼统）。
    """
    s = str(name or "").strip()
    if not s:
        return ""
    for pattern, word in _COMPILED:
        if pattern.search(s):
            return word
    return ""


def decorate(name: str, desc: str, page_id: str = "") -> str:
    """给"这是X。desc"加拟声词前缀，同一页同一物体只叫一次。

    返回完整的播报句（不含"这是"以外的格式改动）。
    """
    base = f"这是{name}。{desc}".strip()
    word = onomatopoeia(name)
    if not word:
        return base
    key = str(page_id or "")
    said = _SAID.setdefault(key, set())
    if str(name) in said:
        return base
    said.add(str(name))
    # 一轮里只要一个"叫"，不要"汪汪汪汪"
    return f"{word}！{base}"


def reset(page_id: str | None = None) -> None:
    """清掉"已叫过"的记录（换页时调用；page_id 为空清全部）。"""
    if page_id is None:
        _SAID.clear()
    else:
        _SAID.pop(str(page_id), None)


def rules() -> list[tuple[str, str]]:
    """映射表（文档/测试用）。"""
    return [(p, w) for p, w in _SFX]
