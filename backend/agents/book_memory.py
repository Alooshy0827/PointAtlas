"""页间连贯的共享记忆（多 Agent 共用）。

每本书一份 JSON，记录：
- 本书固定角色（名字 + 外观描述），后续页沿用同一称呼与设定；
- 最近读过的页（页序、原文、故事摘要、最后阅读时间）；
- 轻量 style bible（给故事/视频提示词的统一约束）。

为什么不用 ContentCache：页面缓存以 dHash 为键，只回答“这一页是什么”，
不回答“这本书读到哪里了、上一页发生了什么”。翻回旧页时缓存会命中，
但仍要更新阅读轨迹，所以记忆单独存。

所有读写都有进程内锁；文件损坏时重建，不影响主链路。

并发边界：`_LOCK` 只保护**单个进程**内的写入。目标部署若允许多个进程
（HTTP 多 worker / direct 与后端同写一个数据目录）同时写同一本书，需要
额外的共享文件锁或明确单写者；这里不宣称 RLock 解决了跨进程并发。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from backend.config import (
    BOOK_CONTEXT_PAGES,
    BOOK_MEMORY_MAX_PAGES,
    BOOK_SESSION_GAP_S,
    CACHE_DIR,
)
from backend.agents import book_kb

_LOCK = threading.RLock()
MEMORY_DIR = CACHE_DIR / "books"

STYLE_NOTE = "沿用本书既有角色称呼与外观设定，不要新增同名不同人的角色"


@dataclass
class BookMemory:
    book_id: str
    title: str = ""
    characters: list[dict] = field(default_factory=list)
    style_bible: dict = field(default_factory=dict)
    pages: list[dict] = field(default_factory=list)
    next_index: int = 0
    last_page_id: str = ""
    updated_at: float = 0.0


def _slug(book_id: str) -> str:
    safe = re.sub(r"[^\w.-]+", "_", book_id).strip("_")[:40]
    digest = hashlib.md5(book_id.encode("utf-8")).hexdigest()[:8]
    return f"{safe or 'book'}_{digest}"


def memory_path(book_id: str) -> Path:
    return MEMORY_DIR / f"{_slug(book_id)}.json"


def _last_path() -> Path:
    return MEMORY_DIR / "_last.json"


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    # 唯一 tmp 名：固定 ".tmp" 会让并发写（含跨进程）互相覆盖对方的临时文件，
    # replace 时读到半截 JSON 或直接 FileNotFoundError。各自写各自的再原子替换。
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def load(book_id: str) -> BookMemory:
    data = _read_json(memory_path(book_id)) or {}
    if not isinstance(data, dict):
        data = {}
    known = {f for f in BookMemory.__dataclass_fields__}
    mem = BookMemory(book_id=book_id,
                     **{k: v for k, v in data.items() if k in known
                        and k != "book_id"})
    if not mem.style_bible:
        mem.style_bible = {"note": STYLE_NOTE}
    return mem


def save(mem: BookMemory):
    with _LOCK:
        _write_json(memory_path(mem.book_id), asdict(mem))


def _brief(hit: dict) -> dict:
    return {"id": str(hit.get("id") or ""),
            "title": str(hit.get("title") or "")}


def resolve(text: str, page_id: str, requested: str = "",
            now: float | None = None) -> BookMemory:
    """确定这一页属于哪本书，并返回它的共享记忆。

    优先级：调用方显式 book_id > 30 min 内最近一本（同一本书连续阅读）
    > 页面文字命中书名（至少 4 字，避免“兔子”“一天”这类短词误判）
    > 新建 misc:<page_id>。

    换书时最可靠的是调用方传 book_id：只靠页面文字，纯图页/无书名的页
    无法判断是同一本还是新书。
    """
    now = time.time() if now is None else now
    requested = (requested or "").strip()
    with _LOCK:
        if requested:
            mem = load(requested)
            if not mem.title and requested.startswith("kb:"):
                try:
                    meta = book_kb.get_kb().get(requested[3:])
                except Exception:
                    meta = None
                if meta:
                    mem.title = str(meta.get("title") or "")
            _remember_as_last(mem.book_id, now)
            return mem

        hit = None
        try:
            hits = book_kb.get_kb().match_text(text or "", limit=1, min_len=4)
            hit = _brief(hits[0]) if hits else None
        except Exception:
            hit = None

        last = _read_json(_last_path()) or {}
        if not isinstance(last, dict):
            last = {}
        last_id = str(last.get("book_id") or "")
        if last_id and now - float(last.get("updated_at") or 0) <= BOOK_SESSION_GAP_S:
            mem = load(last_id)
            # 当前记忆还没书名、这页又明确出现一个长书名：视为刚进入新书
            if hit and hit["id"] and not mem.title and (
                    f"kb:{hit['id']}" != last_id):
                book_id = f"kb:{hit['id']}"
                mem = load(book_id)
                mem.title = mem.title or hit["title"]
                _remember_as_last(book_id, now)
                return mem
            _remember_as_last(last_id, now)
            return mem

        if hit and hit["id"]:
            book_id = f"kb:{hit['id']}"
            mem = load(book_id)
            mem.title = mem.title or hit["title"]
            _remember_as_last(book_id, now)
            return mem

        book_id = f"misc:{page_id}"
        mem = load(book_id)
        _remember_as_last(book_id, now)
        return mem


def _remember_as_last(book_id: str, now: float):
    # remember/touch 会在 save() 释放锁之后再调这里；RLock 可重入，
    # resolve 已持锁时再拿一次也安全，保证 _last.json 的写始终串行。
    with _LOCK:
        _write_json(_last_path(), {"book_id": book_id, "updated_at": now})


def _summary(story: str, text: str) -> str:
    """前文只留一句，够模型接住剧情即可，不把 200 字全文重复注入。"""
    src = (story or text or "").strip()
    if not src:
        return ""
    first = re.split(r"[。！？!?]", src, maxsplit=1)[0].strip()
    return (first or src)[:60]


def merge_characters(mem: BookMemory, characters: list) -> list[dict]:
    """按名字合并角色；已有外观描述不被覆盖，避免跨页画风漂移。"""
    by_name = {str(c.get("name") or ""): c for c in mem.characters
               if isinstance(c, dict)}
    for raw in characters or []:
        item = raw if isinstance(raw, dict) else {"name": str(raw)}
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        desc = str(item.get("desc") or "").strip()
        if name in by_name:
            if desc and not by_name[name].get("desc"):
                by_name[name]["desc"] = desc
            continue
        by_name[name] = {"name": name, "desc": desc}
        mem.characters.append(by_name[name])
    mem.characters = list(by_name.values())[:12]
    return mem.characters


def remember(mem: BookMemory, page_id: str, text: str = "", story: str = "",
             characters: list | None = None,
             now: float | None = None) -> dict:
    """把这一页写进阅读轨迹；翻回旧页只更新 last_seen，页序不变。

    提交锁内按 book_id 重新加载最新记录，只合并本次增量（R10）。调用方
    手里的 `mem` 只是生成上下文用的快照，不能拿它全量覆盖全书——两页并发
    建档时各从旧快照分配页序会把另一页抹掉。
    """
    now = time.time() if now is None else now
    with _LOCK:
        latest = load(mem.book_id)
        entry = next((p for p in latest.pages
                      if p.get("page_id") == page_id), None)
        summary = _summary(story, text)
        if entry is None:
            # 页序只从磁盘最新记录分配，避免两个旧快照拿到同一个编号。
            latest.next_index += 1
            entry = {
                "page_id": page_id,
                "index": latest.next_index,
                "text": (text or "")[:200],
                "story": (story or "")[:400],
                "summary": summary,
                "first_seen": now,
                "last_seen": now,
            }
            latest.pages.append(entry)
        else:
            if story:
                entry["story"] = story[:400]
            if text:
                entry["text"] = text[:200]
            if summary:
                entry["summary"] = summary
            entry["last_seen"] = now

        merge_characters(latest, characters or [])
        # 书名可能来自 resolve 的 KB 补录而尚未落盘：磁盘没有时沿用调用方快照。
        if not latest.title and mem.title:
            latest.title = mem.title
        latest.last_page_id = page_id
        latest.updated_at = now
        latest.style_bible.setdefault("note", STYLE_NOTE)

        if len(latest.pages) > BOOK_MEMORY_MAX_PAGES:
            keep = sorted(latest.pages, key=lambda p: p.get("index", 0))[
                -BOOK_MEMORY_MAX_PAGES:]
            latest.pages = keep
        save(latest)
        # 调用者后续 context(mem)/报告必须看到刚合并的状态，而不是旧快照。
        mem.title = latest.title
        mem.characters = latest.characters
        mem.style_bible = latest.style_bible
        mem.pages = latest.pages
        mem.next_index = latest.next_index
        mem.last_page_id = latest.last_page_id
        mem.updated_at = latest.updated_at
        _remember_as_last(latest.book_id, now)
        return entry


def session_prev(book_id: str) -> str:
    """当前阅读位置（上一次读到的页），用于缓存命中页回答“上一页是谁”。"""
    if not book_id:
        return ""
    with _LOCK:
        return load(book_id).last_page_id


def touch(book_id: str, page_id: str, now: float | None = None) -> bool:
    """缓存命中的旧页：只把阅读位置挪到这一页，不重写故事。"""
    if not book_id:
        return False
    now = time.time() if now is None else now
    # load→改→save 整段持锁：否则两线程同时 touch 同一本书会互相覆盖。
    with _LOCK:
        mem = load(book_id)
        entry = next((p for p in mem.pages if p.get("page_id") == page_id), None)
        if entry is None:
            return False
        entry["last_seen"] = now
        mem.last_page_id = page_id
        mem.updated_at = now
        save(mem)
        _remember_as_last(book_id, now)
        return True


def context(mem: BookMemory, limit: int = BOOK_CONTEXT_PAGES,
            exclude_page_id: str = "") -> str:
    """生成给故事 Agent 的前文脉络；不足一页时返回空串。"""
    pages = [p for p in mem.pages
             if p.get("page_id") != exclude_page_id and p.get("summary")]
    pages.sort(key=lambda p: (p.get("last_seen") or 0, p.get("index") or 0),
               reverse=True)
    picked = pages[:max(1, limit)]
    picked.sort(key=lambda p: p.get("index") or 0)

    parts: list[str] = []
    if picked:
        head = f"本书《{mem.title}》前情：" if mem.title else "本书前情："
        lines = [f"{i + 1}. 第{p.get('index', '?')}页：{p['summary']}"
                 for i, p in enumerate(picked)]
        parts.append(head + "\n" + "\n".join(lines))
    if mem.characters:
        chars = "、".join(
            f"{c.get('name')}（{c.get('desc')}）" if c.get("desc")
            else str(c.get("name"))
            for c in mem.characters if c.get("name"))
        if chars:
            parts.append("本书固定角色：" + chars)
    if parts:
        parts.append("要求：" + str(mem.style_bible.get("note") or STYLE_NOTE)
                     + "；这一页要自然承接前文，不要重讲上一页已经解决的冲突。")
    return "\n".join(parts)


