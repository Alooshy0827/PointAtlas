"""本地汉字小字典：点字朗读的"解释"来源。

孩子点到一个字时，除了读三遍，还要用一句他能听懂的话解释这个字。
解释由本地/云端 LLM 生成，一次生成后落到 data/char_dict.json，
之后这个字直接读缓存——字典随孩子读过的字慢慢长大（纯本地、可离线复用）。

并发：写入用"临时文件 + 原子替换"，读多写少，进程内加锁即可。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "char_dict.json"

_LOCK = threading.Lock()
_CACHE: dict[str, str] | None = None


def _load() -> dict[str, str]:
    global _CACHE
    if _CACHE is None:
        try:
            raw = json.loads(PATH.read_text("utf-8"))
            _CACHE = {str(k): str(v) for k, v in raw.items()
                      if str(k).strip() and str(v).strip()}
        except Exception:
            _CACHE = {}
    return _CACHE


def get(char: str) -> str:
    """查缓存；没有返回空串（不猜、不临时编）。"""
    return _load().get((char or "").strip(), "")


def put(char: str, text: str) -> None:
    """写入字典（落盘失败不影响本次朗读）。"""
    ch = (char or "").strip()
    body = (text or "").strip()
    if not ch or not body:
        return
    global _CACHE
    with _LOCK:
        data = dict(_load())
        data[ch] = body
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(f".{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False,
                                      indent=1, sort_keys=True), "utf-8")
            os.replace(tmp, PATH)
            _CACHE = data
        except Exception:
            pass
        finally:
            tmp.unlink(missing_ok=True)


def fallback(char: str, context: str = "") -> str:
    """LLM 不可用时的兜底解释：用这页原文里的真词组词，不编意思。"""
    if not char:
        return ""
    try:
        from . import pinyin_label
        word = pinyin_label.word_example(char, context or "")
    except Exception:
        word = ""
    if word:
        return f"“{char}”可以组词“{word}”。"
    return f"“{char}”是书里常见的字，记住它的样子，下次就能认出来。"
