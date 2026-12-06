"""生词本：把孩子在识字卡（S10）上点读过的汉字收进本地文件。

为什么单独一层：
  - 点字朗读发生在投影端主循环里，但"收藏过哪些字"是要跨会话留存的数据，
    不该塞进只保留最近 30 轮的对话历史；
  - 纯本地文件读写，无 GPU / 无网络 / 无 LLM，投影端在 off 模式也能用；
  - 按字去重并累计点读次数，家长能看到"哪些字反复练、哪些只点过一次"。

文件：data/cache/vocab.json，形如 {字: {char,pinyin,page_id,count,first_seen,last_seen}}。
所有读写都有进程内锁 + 原子替换；文件损坏时重建，绝不影响点字朗读主流程。
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

from backend.config import CACHE_DIR

VOCAB_PATH = CACHE_DIR / "vocab.json"
MAX_WORDS = 500
_LOCK = threading.RLock()
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _read() -> dict[str, dict]:
    try:
        data = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    # 文件可能被手改成 {"你": 1} 这类结构；只收正常条目，
    # 否则后续 entry.get() 在点读主链路上抛 AttributeError。
    return {k: v for k, v in data.items()
            if isinstance(v, dict) and isinstance(v.get("char"), str)}


def _write(data: dict[str, dict]):
    VOCAB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # 唯一 tmp 名：固定 ".tmp" 会让并发写互相覆盖临时文件（同 book_memory）。
    tmp = VOCAB_PATH.with_name(f"{VOCAB_PATH.name}.{uuid.uuid4().hex}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    last: OSError | None = None
    try:
        # 后端进程读 vocab.json 出报告时，Windows 上 replace 会瞬时被独占；
        # 退避重试约 0.2 s，仍失败就放弃这次落盘（点读主流程不受影响）。
        for attempt in range(8):
            try:
                tmp.write_text(payload, encoding="utf-8")
                tmp.replace(VOCAB_PATH)
                return True
            except OSError as exc:
                last = exc
                time.sleep(min(0.05, 0.002 * (2 ** attempt)))
        print(f"[vocab] 写入失败，本次跳过：{last}")
        return False
    finally:
        tmp.unlink(missing_ok=True)


def add(char: str, pinyin: str = "", page_id: str = "",
        now: float | None = None) -> dict | None:
    """收藏一个汉字；重复点读只累计次数。非汉字（标点/空）直接忽略。"""
    char = (char or "").strip()
    if not char or not _CJK.fullmatch(char):
        return None
    now = time.time() if now is None else now
    pinyin = (pinyin or "").strip()
    page_id = (page_id or "").strip()
    with _LOCK:
        data = _read()
        entry = data.get(char)
        if entry is None:
            entry = {"char": char, "pinyin": pinyin, "page_id": page_id,
                     "count": 1, "first_seen": now, "last_seen": now}
            data[char] = entry
        else:
            entry["count"] = int(entry.get("count") or 0) + 1
            entry["last_seen"] = now
            if pinyin:
                entry["pinyin"] = pinyin
            if page_id:
                entry["page_id"] = page_id
        if len(data) > MAX_WORDS:
            # 超出上限：淘汰最久没点读的字，保留最近练过的。
            keep = sorted(data.values(),
                          key=lambda e: e.get("last_seen") or 0)[-MAX_WORDS:]
            data = {e["char"]: e for e in keep}
        _write(data)
        return dict(entry)


def load() -> dict[str, dict]:
    with _LOCK:
        return _read()


def words() -> list[dict]:
    """按点读次数降序、最近点读降序排列，供报告与回看。"""
    with _LOCK:
        items = list(_read().values())
    items.sort(key=lambda e: (int(e.get("count") or 0),
                              e.get("last_seen") or 0), reverse=True)
    return items