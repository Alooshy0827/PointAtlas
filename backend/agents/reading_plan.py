"""分龄阅读计划：年龄档 → 交互参数 + 本周精读任务。

## 为什么"分龄"只改三个数

市面上的"分龄阅读体系"是内容运营（书单 + 课程 + 打卡），那是出版业务，
不是我们该做的。我们该做的是：**同样的绘本，对不同年龄的孩子用不同的
交互方式**。所以每个年龄档只调三件事：

1. **CROWD 提问的顺序**：3-4 岁只会"填空"（你跟我念），9 岁以上才问
   "这让你想起自己的什么事"（联系生活）；
2. **跟读通过的门槛**：年龄越小越宽容（发音器官还没长好，苛刻只会打击）；
3. **一页问几轮、等多久开口**：小龄注意力短，问多了就是打扰。

每周精读任务的产物是**给家长的一句话建议**（"这周可以重点读《XX》第 3–5 页，
让他给你讲讲发生了什么"），不是给孩子布置的作业。

## 存储

`data/plan/plan.json`：本机一份，家长在调试台改，孩子侧只读投影。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from backend.config import DATA_DIR

PLAN_DIR = DATA_DIR / "plan"
PLAN_PATH = PLAN_DIR / "plan.json"
_LOCK = threading.Lock()

# 年龄档 → 交互参数。crowd_order 是 CROWD 五问里"这一档会用到的子集"，
# 顺序即轮转顺序（由易到难）。
AGE_BANDS: dict[str, dict] = {
    "3-4": {
        "label": "3–4 岁（入园前）",
        "crowd_order": ("completion", "open"),
        "read_great": 0.85, "read_good": 0.50,
        "max_turns": 2, "idle_s": 15.0, "daily_minutes": 10,
    },
    "5-6": {
        "label": "5–6 岁（学前）",
        "crowd_order": ("completion", "recall", "open", "wh"),
        "read_great": 0.88, "read_good": 0.55,
        "max_turns": 3, "idle_s": 12.0, "daily_minutes": 15,
    },
    "7-8": {
        "label": "7–8 岁（小学低段）",
        "crowd_order": ("recall", "open", "wh", "distancing"),
        "read_great": 0.92, "read_good": 0.60,
        "max_turns": 3, "idle_s": 10.0, "daily_minutes": 20,
    },
    "9-12": {
        "label": "9–12 岁（小学高段）",
        "crowd_order": ("open", "wh", "distancing", "recall"),
        "read_great": 0.92, "read_good": 0.60,
        "max_turns": 3, "idle_s": 9.0, "daily_minutes": 25,
    },
}

_DEFAULT_BAND = "5-6"


def band_for(age) -> str:
    """年龄数字 → 档位名。认不出用 5-6。"""
    try:
        a = int(age)
    except (TypeError, ValueError):
        return _DEFAULT_BAND
    if a <= 4:
        return "3-4"
    if a <= 6:
        return "5-6"
    if a <= 8:
        return "7-8"
    return "9-12"


def profile(age) -> dict:
    """年龄 → 该档的完整交互参数（含档名）。"""
    name = band_for(age)
    out = dict(AGE_BANDS.get(name) or AGE_BANDS[_DEFAULT_BAND])
    out["band"] = name
    return out


def crowd_order(age) -> tuple[str, ...]:
    """这一档的提问轮转顺序。"""
    return tuple(profile(age).get("crowd_order") or ())


def read_thresholds(age) -> tuple[float, float]:
    """这一档的跟读门槛 (great, good)。"""
    p = profile(age)
    return float(p["read_great"]), float(p["read_good"])


# ------------------------------------------------------------------ 本周计划

def _load() -> dict:
    try:
        raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save(data: dict) -> None:
    try:
        PLAN_DIR.mkdir(parents=True, exist_ok=True)
        tmp = PLAN_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, PLAN_PATH)
    except OSError as exc:                      # noqa: BLE001
        print(f"[plan] 计划写入失败：{exc}")


def current(age) -> dict:
    """本周计划（没有就按"本周还没开始"返回空骨架）。"""
    p = profile(age)
    data = _load()
    week = data.get("week") or {}
    return {
        "band": p["band"],
        "label": p["label"],
        "daily_minutes": p["daily_minutes"],
        "max_turns": p["max_turns"],
        "crowd_order": list(p["crowd_order"]),
        "week": week,
        "advice": advice(age, week),
    }


def set_week(age, week: dict) -> dict:
    """家长在调试台改本周计划（book_id + 页码 + 一句目标）。"""
    with _LOCK:
        data = _load()
        data["week"] = {
            "updated_at": round(time.time(), 1),
            "book_id": str((week or {}).get("book_id") or "")[:64],
            "book_title": str((week or {}).get("book_title") or "")[:60],
            "pages": str((week or {}).get("pages") or "")[:40],
            "goal": str((week or {}).get("goal") or "")[:80],
            "done_pages": int((week or {}).get("done_pages") or 0),
        }
        _save(data)
    return current(age)


def advice(age, week: dict | None = None) -> str:
    """给家长的一句话。有计划按计划说，没计划按年龄给通用建议。"""
    w = week if week is not None else (_load().get("week") or {})
    title = str(w.get("book_title") or "").strip()
    pages = str(w.get("pages") or "").strip()
    if title:
        goal = str(w.get("goal") or "").strip()
        tail = f"，{goal}" if goal else ""
        return f"这周可以重点陪读《{title}》{pages or ''}{tail}。"
    p = profile(age)
    if p["band"] in ("3-4", "5-6"):
        return ("这个年龄以「听」为主：你读他听，讲到一半停下来问一句"
                "「你猜接下来怎么了」，比让他认字更有用。")
    return ("这个年龄可以让他给你讲：读完一页问他「刚才发生了什么」，"
            "讲得出来比读得流利更重要。")
