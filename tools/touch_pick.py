"""离线触点评测的几何命中规则。

1. 距离取「到 bbox 矩形的最短距离」，点在框内为 0（不是到中心点距离）；
2. 距离相同时取面积更小的框；
3. 有可用名字/描述的对象优先；
4. 命中阈值 ``max_d`` 为页归一化距离，默认 0.12 页（约 3 cm）；
5. 单锚点页面且局部 VLM 关闭时，指哪儿都答它（旧行为保留）。

"""
from __future__ import annotations

import math
import os
import re

TOUCH_LOCAL_VLM = os.getenv(
    "POINTATLAS_TOUCH_LOCAL_VLM", "1").strip().lower() not in ("0", "false", "off", "no")
DEFAULT_TOUCH_MAX_D = 0.12

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CONS_RUN_RE = re.compile(r"[bcdfghjklmnpqrstvwxyz]{4,}")


def usable_object_name(obj: dict | None) -> str:
    """对象名是否像“人话”。

    现场反馈：英文页 OCR 读成乱码时，锚点名会变成 "rmywon"，
    "这是rmywon。" 既听不懂也不是绘本内容。这里只接受短、形似
    单词/词组的名字，其余交给描述或通用兜底句。
    """
    if not isinstance(obj, dict):
        return ""
    name = str(obj.get("name") or obj.get("label")
               or obj.get("text") or "").strip()
    if not name or len(name) > 16:
        return ""
    if _CJK_RE.search(name):
        # 整句/整行（"这一页的画面真有意思"）不是名字
        return name if len(name) <= 6 else ""
    if not re.fullmatch(r"[A-Za-z][A-Za-z' -]{0,15}", name):
        return ""
    words = re.findall(r"[A-Za-z']+", name)
    if not words or len(words) > 2:
        return ""
    if _CONS_RUN_RE.search("".join(words).lower()):
        return ""
    return name


def usable_object_desc(obj: dict | None) -> str:
    """能直接说给孩子听的描述：中文、短句；OCR 行原文/英文不收。"""
    if not isinstance(obj, dict):
        return ""
    desc = str(obj.get("desc") or obj.get("description") or "").strip()
    if not desc or len(desc) > 60 or not _CJK_RE.search(desc):
        return ""
    return desc


def pick_object_near(objects: list | None, u: float, v: float,
                     max_d: float = DEFAULT_TOUCH_MAX_D,
                     *, touch_local_vlm: bool | None = None):
    """取页坐标 ``(u, v)`` 最近的对象。

    Args:
        objects: 页面锚点列表，元素形如 ``{"name","desc","bbox":[x,y,w,h]}``。
        u, v: 页归一化坐标（左上 0,0；右下 1,1）。
        max_d: 邻近兜底半径（页归一化），默认 0.12。
        touch_local_vlm: 局部 VLM 是否开启。None 时读 ``TOUCH_LOCAL_VLM``；
            测评侧可显式传值，避免依赖进程环境变量。

    Returns:
        ``(picked_obj, pick_dist)``。``picked_obj`` 为 None 表示未命中；
        ``pick_dist`` 命中为最短距离，
        单锚点兜底为 ``best_d if best_d < 9.0 else None``，未命中为 None。
    """
    if touch_local_vlm is None:
        touch_local_vlm = TOUCH_LOCAL_VLM
    if not objects:
        return None, None

    best = None
    best_d = 9.9
    best_area = 9.9
    best_named = None
    best_named_d = 9.9
    best_named_area = 9.9
    for obj in objects:
        bbox = obj.get("bbox") or []
        if len(bbox) < 4:
            continue
        x, y = float(bbox[0]), float(bbox[1])
        w, h = float(bbox[2]), float(bbox[3])
        # 到矩形的最短距离：指在框内就是 0，比“到中心点距离”更符合
        # “我指着这个东西”的直觉（大框也不会被小框抢走）。
        dx = max(x - u, 0.0, u - (x + w))
        dy = max(y - v, 0.0, v - (y + h))
        d = math.hypot(dx, dy)
        area = max(0.0, w) * max(0.0, h)
        if (best is None or d < best_d - 1e-9
                or (abs(d - best_d) <= 1e-9 and area < best_area)):
            best, best_d, best_area = obj, d, area
        if usable_object_name(obj) or usable_object_desc(obj):
            if (best_named is None or d < best_named_d - 1e-9
                    or (abs(d - best_named_d) <= 1e-9
                        and area < best_named_area)):
                best_named, best_named_d = obj, d
                best_named_area = area

    # 有名字的对象优先，避免答半句“这是”。
    if best_named is not None and best_named_d <= max_d:
        return best_named, best_named_d
    if best is not None and best_d <= max_d:
        return best, best_d
    # 旧行为：单锚点指哪儿都答它。局部 VLM 开启时必须让未命中继续走到
    # 后端真实触点识别，否则稀疏页会把任何指点都答成同一个物体。
    if len(objects) == 1 and not touch_local_vlm:
        return objects[0], (best_d if best_d < 9.0 else None)
    return None, None
