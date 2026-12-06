"""词汇账本：跨页、跨书的字词资产 + 间隔复习调度。

## 为什么要有"一本账"

生字本、生字复现、间隔复习这三件事，说白了是同一件事的三个阶段：
**记下来 → 在别处再遇到时轻提示 → 按遗忘节奏调回来**。
如果拆成三个模块，它们会各自维护一份"哪些字要关注"，迟早互相打架。

所以这里是唯一的写入点：指到字、问到的字、跟读通过/失败，全部落到这一本账；
生字本只是它的一个投影（按 stage 分组），复习只是它的一个查询（due_at 到期）。

## 调度为什么是"简化 SM-2"而不是完整 SM-2

完整 SM-2 的 ease/interval 公式是为成人背单词设计的，参数多、行为难解释。
给孩子用的场景里，家长需要能一眼看懂"为什么这个字今天要复习"。所以：

- 六个 stage，对应**固定基数间隔** 1/2/4/7/15/30 天；
- `ease` 只做 ±0.1 微调（通顺时拉长、卡壳时缩短），range 1.3–3.0；
- 通过 → stage+1；卡壳 → stage-1（**不归零**，避免一次失误把进度清零）。

这套规则可以用一句话讲清楚："今天读顺了就隔久一点再来，卡住了就早点再见。"

## 产品形态（已拍板）

复习用**生字卡片**（家长陪练用），不做"引导翻书"。卡片是给家长的工具，
不是给孩子单独玩的——纸书场景里把孩子拉到屏幕上做题是本末倒置。

## 边界

- 只收**汉字**（单字）。词组由字组成，先做字，词后面再说。
- 每字的 `pages` / `books` 各保留最近 20 条，防止账本无限膨胀。
- 账本只存本机 `data/vocab/ledger.json`，原子写，一把进程内锁。
- **不记录语境原文**：只记"哪个字、在哪一页、什么时候"，不存整句（隐私）。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from backend.config import DATA_DIR

LEDGER_DIR = DATA_DIR / "vocab"
LEDGER_PATH = LEDGER_DIR / "ledger.json"

# 六个阶段对应的基数间隔（天）。索引 = stage。
_BASE_DAYS = (1.0, 2.0, 4.0, 7.0, 15.0, 30.0)
MAX_STAGE = len(_BASE_DAYS) - 1
MAX_DAYS = 60.0

# "还没掌握"的门槛：stage <= 这个值的字，在别的页遇到时值得轻提示一次。
WEAK_STAGE = 2

_HANZI = re.compile(r"[\u4e00-\u9fa5]")
_LOCK = threading.Lock()
_CACHE: dict | None = None


# ------------------------------------------------------------------ 读写

def _load() -> dict:
    """读账本（进程内缓存）。损坏时返回空账本，绝不抛给调用方。"""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    data: dict = {"version": 1, "words": {}}
    try:
        if LEDGER_PATH.is_file():
            raw = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("words"), dict):
                data = raw
    except (OSError, json.JSONDecodeError):
        pass
    _CACHE = data
    return _CACHE


def _save(data: dict) -> None:
    """原子写：先写 .tmp 再 replace，避免半截 JSON 把账本写坏。"""
    try:
        LEDGER_DIR.mkdir(parents=True, exist_ok=True)
        tmp = LEDGER_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, LEDGER_PATH)
    except OSError as exc:                      # noqa: BLE001
        print(f"[vocab] 账本写入失败：{exc}")


def _new_word(ch: str, now: float) -> dict:
    return {
        "ch": ch,
        "first_seen": now,
        "last_seen": now,
        "pages": [],
        "books": [],
        "touches": 0,
        "asked": 0,
        "pass_n": 0,
        "fail_n": 0,
        "stage": 0,
        "ease": 2.5,
        "interval_d": _BASE_DAYS[0],
        "due_at": now + _BASE_DAYS[0] * 86400.0,
    }


def _push_unique(seq: list, value: str, limit: int = 20) -> None:
    if not value:
        return
    if value in seq:
        seq.remove(value)
    seq.append(value)
    if len(seq) > limit:
        del seq[:-limit]


def _touch_word(ch: str, page_id: str = "", book_id: str = "",
                now: float | None = None) -> dict | None:
    """取出（或新建）一个字的记录，不改变调度状态。调用方持有锁。"""
    if not _HANZI.match(ch or ""):
        return None
    t = time.time() if now is None else now
    words = _load()["words"]
    w = words.get(ch)
    if w is None:
        w = _new_word(ch, t)
        words[ch] = w
    w["last_seen"] = t
    _push_unique(w["pages"], page_id)
    _push_unique(w["books"], book_id)
    return w


def _schedule(w: dict, passed: bool, now: float) -> None:
    """按"通过/卡壳"推进 stage 与下次到期时间。"""
    if passed:
        w["stage"] = min(MAX_STAGE, int(w["stage"]) + 1)
        w["pass_n"] = int(w.get("pass_n") or 0) + 1
        w["ease"] = min(3.0, float(w.get("ease") or 2.5) + 0.1)
    else:
        # 不归零：一次卡壳不代表前面白学了
        w["stage"] = max(0, int(w["stage"]) - 1)
        w["fail_n"] = int(w.get("fail_n") or 0) + 1
        w["ease"] = max(1.3, float(w.get("ease") or 2.5) - 0.2)
    base = _BASE_DAYS[int(w["stage"])]
    days = min(MAX_DAYS, base * (float(w["ease"]) / 2.5))
    w["interval_d"] = round(days, 2)
    w["due_at"] = now + days * 86400.0


# ------------------------------------------------------------------ 写入

def note_touch(ch: str, page_id: str = "", book_id: str = "") -> None:
    """孩子指到了这个字（点读文字行）。只记次数，不推进调度。"""
    with _LOCK:
        w = _touch_word(ch, page_id, book_id)
        if w is None:
            return
        w["touches"] = int(w.get("touches") or 0) + 1
        _save(_load())


def note_text(text: str, page_id: str = "", book_id: str = "") -> None:
    """把一整页文字里出现过的字都登记一次（不推进调度，只建立"见过"）。

    页就绪时调用一次即可，让生字本覆盖"读到的字"而不只是"指过的字"。
    每页落盘一次（账本约几十 KB），相对 7 s 的页理解可忽略，不做伪优化。
    """
    chars = list(dict.fromkeys(_HANZI.findall(str(text or ""))))
    if not chars:
        return
    with _LOCK:
        for ch in chars:
            _touch_word(ch, page_id, book_id)
        _save(_load())


def note_read(target: str, missing: list[str] | None = None,
             passed: bool = False, page_id: str = "") -> dict:
    """跟读结果落账：漏掉的字记"卡壳"，其余念到的字记"通过"。

    返回本次实际更新的字数，便于日志与测试断言。
    """
    chars = list(dict.fromkeys(_HANZI.findall(str(target or ""))))
    miss = set(missing or [])
    now = time.time()
    updated = 0
    with _LOCK:
        for ch in chars:
            w = _touch_word(ch, page_id, "", now)
            if w is None:
                continue
            # 漏读的字一定算卡壳；其余按整体结果算（整句读顺 → 都算过）
            ok = passed and ch not in miss
            if ok or ch in miss:
                _schedule(w, ok, now)
                updated += 1
        if updated:
            _save(_load())
    return {"updated": updated, "chars": chars}


def grade(ch: str, passed: bool) -> None:
    """手动复习（生字卡片上的"认识了/还不熟"）。"""
    now = time.time()
    with _LOCK:
        w = _touch_word(ch, "", "", now)
        if w is None:
            return
        _schedule(w, passed, now)
        _save(_load())


# ------------------------------------------------------------------ 查询

def due(limit: int = 20, now: float | None = None) -> list[dict]:
    """到期该复习的字（先到期先出）。"""
    t = time.time() if now is None else now
    items = [w for w in _load()["words"].values()
             if float(w.get("due_at") or 0) <= t]
    items.sort(key=lambda w: (float(w.get("due_at") or 0),
                              -int(w.get("fail_n") or 0)))
    return [_public(w) for w in items[:max(1, int(limit))]]


def weak_in(text: str, max_stage: int = WEAK_STAGE, limit: int = 5) -> list[str]:
    """这段文字里"孩子确实表现出困难"的字（用于本页轻提示）。

    两个条件同时满足才提示：
      1. 账本里 stage <= max_stage（还没学会）；
      2. **他指过，或者跟读时卡过**。

    为什么必须有第 2 条：页就绪时会把整页字都登记成 stage 0，如果只看 stage，
    "本页生字"就等于整页文字——每翻一页都在提示五个字，等于没有提示。真正
    该提示的是"他卡在这儿过"的字。
    """
    words = _load()["words"]
    out: list[str] = []
    for ch in _HANZI.findall(str(text or "")):
        w = words.get(ch)
        if not w:
            continue
        if int(w.get("stage") or 0) > max_stage:
            continue
        if int(w.get("touches") or 0) <= 0 and int(w.get("fail_n") or 0) <= 0:
            continue
        if ch in out:
            continue
        out.append(ch)
        if len(out) >= limit:
            break
    return out


def list_words(stage_max: int | None = None, limit: int = 200) -> list[dict]:
    """生字本列表（按 stage 升序，stage 相同的按最近出现倒序）。"""
    items = list(_load()["words"].values())
    if stage_max is not None:
        items = [w for w in items if int(w.get("stage") or 0) <= int(stage_max)]
    items.sort(key=lambda w: (int(w.get("stage") or 0),
                              -float(w.get("last_seen") or 0)))
    return [_public(w) for w in items[:max(1, int(limit))]]


def stats(now: float | None = None) -> dict:
    t = time.time() if now is None else now
    words = _load()["words"]
    by_stage = {str(i): 0 for i in range(MAX_STAGE + 1)}
    for w in words.values():
        by_stage[str(int(w.get("stage") or 0))] += 1
    return {
        "total": len(words),
        "by_stage": by_stage,
        "due": sum(1 for w in words.values()
                   if float(w.get("due_at") or 0) <= t),
        "weak": sum(1 for w in words.values()
                    if int(w.get("stage") or 0) <= WEAK_STAGE),
        "max_stage": MAX_STAGE,
        "weak_stage": WEAK_STAGE,
    }


def _public(w: dict) -> dict:
    """对外字段：去掉内部细节，只留家长/前端需要的。"""
    return {
        "ch": w.get("ch"),
        "stage": int(w.get("stage") or 0),
        "interval_d": float(w.get("interval_d") or 0),
        "due_at": float(w.get("due_at") or 0),
        "touches": int(w.get("touches") or 0),
        "pass_n": int(w.get("pass_n") or 0),
        "fail_n": int(w.get("fail_n") or 0),
        "first_seen": float(w.get("first_seen") or 0),
        "last_seen": float(w.get("last_seen") or 0),
        "pages": list(w.get("pages") or [])[-3:],
        "books": list(w.get("books") or [])[-2:],
    }


def reset_cache() -> None:
    """测试用：丢掉进程内缓存，强制下次从磁盘读。"""
    global _CACHE
    _CACHE = None
