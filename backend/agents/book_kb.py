"""本地儿童书目知识库（离线检索优先，减少 VLM/LLM 调用）。

数据由 `tools/fetch_book_kb.py` 抓取，落盘为 `data/book_kb/books.jsonl`。
设计原则：
- 只存书目元数据（书名/作者/适读年龄/主题/简介），不含正文；
- 全部本地检索，毫秒级，离线可用；
- 命中即可直接回答"作者是谁 / 讲了什么 / 有没有类似的书"，不必走云端模型。

对外接口：
    kb = get_kb()
    kb.search("好饿的毛毛虫")
    kb.match_text(page_text)                 # 页面文字里出现的书名
    kb.context_for_prompt(page_text)         # 给故事生成补背景
    kb.answer_meta(question, page_text)      # 能答就答，答不了返回 None
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from backend.config import DATA_DIR, ASSET_DATA_DIR

KB_DIR = ASSET_DATA_DIR / "book_kb"
BOOKS_PATH = KB_DIR / "books.jsonl"
META_PATH = KB_DIR / "meta.json"


def _norm(s: str) -> str:
    """标题归一化：全半角、去标点、去括号副标题、转小写。"""
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"[（(\[\{].*?[）)\]\}]", "", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s)
    return s.lower()


def _age_range(band: str) -> tuple[int, int] | None:
    m = re.search(r"(\d{1,2})\s*-\s*(\d{1,2})", band or "")
    if not m:
        return None
    lo, hi = int(m.group(1)), int(m.group(2))
    return (lo, hi) if lo <= hi else (hi, lo)


def _age_overlaps(band: str, age: int | None) -> bool:
    if age is None:
        return True
    r = _age_range(band)
    return True if r is None else r[0] <= age <= r[1]


@dataclass
class Book:
    id: str
    source: str
    title: str
    authors: list[str] = field(default_factory=list)
    isbn: list[str] = field(default_factory=list)
    year: int | None = None
    language: str = ""
    subjects: list[str] = field(default_factory=list)
    age_band: str = ""
    grade: str = ""
    summary: str = ""
    url: str = ""
    license: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def norm(self) -> str:
        return _norm(self.title)

    def brief(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "title": self.title,
            "authors": self.authors,
            "age_band": self.age_band,
            "grade": self.grade,
            "subjects": self.subjects[:6],
            "summary": self.summary[:200],
            "url": self.url,
        }


class BookKB:
    def __init__(self, path: Path = BOOKS_PATH):
        self.path = path
        self._books: list[Book] = []
        self._by_norm: dict[str, list[Book]] = {}
        # (归一化标题, 字符集, 书) —— 预计算，避免每次检索重复归一化 3 万条
        self._index: list[tuple[str, frozenset[str], Book]] = []
        self._loaded = False
        self._lock = threading.Lock()
        self.meta: dict = {}

    # ---------------------------------------------------------------- load
    @property
    def loaded(self) -> bool:
        return self._loaded

    def load(self) -> "BookKB":
        with self._lock:
            if self._loaded:
                return self
            if not self.path.exists():
                self._loaded = True
                return self
            with self.path.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    # 合法 JSON 但不是对象（手改成数组/数字）时 .items() 会抛，
                    # 一行坏数据不该让整库加载中断、后续检索全空。
                    if not isinstance(d, dict):
                        continue
                    b = Book(**{k: v for k, v in d.items() if k in Book.__dataclass_fields__})
                    if not b.title:
                        continue
                    self._books.append(b)
                    nt = b.norm
                    self._by_norm.setdefault(nt, []).append(b)
                    self._index.append((
                        nt,
                        frozenset(nt),
                        b,
                        tuple(n for n in (_norm(a) for a in b.authors) if n),
                        tuple(n for n in (_norm(s) for s in b.subjects) if n),
                    ))
            if META_PATH.exists():
                try:
                    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
                    self.meta = meta if isinstance(meta, dict) else {}
                except Exception:
                    self.meta = {}
            # 全部成功后才标记已加载：中途异常下次还能重试，而不是永远半库。
            self._loaded = True
            return self

    def __len__(self) -> int:
        return len(self._books)

    # ---------------------------------------------------------------- search
    def _score(self, t: str, tchars: frozenset[str], authors: tuple[str, ...],
               subjects: tuple[str, ...], q: str, qchars: frozenset[str]) -> float:
        if not t:
            return 0.0
        if t == q:
            return 100.0
        if t.startswith(q) or q.startswith(t):
            return 82.0
        if q in t:
            return 68.0
        if t in q and len(t) >= 2:
            return 64.0
        for na in authors:
            if q == na or q in na:
                return 50.0
        for ns in subjects:
            if q in ns:
                return 30.0
        # 先做便宜的字符覆盖率预筛，再算编辑距离，避免 3 万条全量 SequenceMatcher
        if qchars and len(qchars & tchars) / len(qchars) < 0.6:
            return 0.0
        ratio = SequenceMatcher(None, q, t).ratio()
        return 55.0 * ratio if ratio >= 0.62 else 0.0

    def search(self, query: str, limit: int = 8, age: int | None = None,
               language: str | None = None, min_score: float = 30.0) -> list[dict]:
        """模糊检索：书名 > 作者 > 主题；同名书只保留得分最高的一条。"""
        self.load()
        q = _norm(query)
        if not q:
            return []
        qchars = frozenset(q)
        scored: list[tuple[float, Book]] = []
        for t, tchars, b, authors, subjects in self._index:
            if language and b.language and b.language != language:
                continue
            if not _age_overlaps(b.age_band, age):
                continue
            s = self._score(t, tchars, authors, subjects, q, qchars)
            if s >= min_score:
                scored.append((s, b))
        scored.sort(key=lambda x: (-x[0], x[1].title))
        out: list[dict] = []
        seen: set[str] = set()
        for s, b in scored:
            key = b.norm
            if key in seen:
                continue
            seen.add(key)
            item = b.brief()
            item["score"] = round(s, 1)
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def get(self, book_id: str) -> dict | None:
        self.load()
        for b in self._books:
            if b.id == book_id:
                return b.brief()
        return None

    def match_text(self, text: str, limit: int = 3, min_len: int = 2) -> list[dict]:
        """找出页面文字里真实出现的书名（用于翻页即命中，省一次 VLM 语义补全）。"""
        self.load()
        norm_text = _norm(text)
        if len(norm_text) < min_len:
            return []
        hits: list[tuple[int, str, Book]] = []
        for t, _chars, b, _a, _s in self._index:
            if len(t) < min_len or len(t) > 24:
                continue
            if t in norm_text:
                hits.append((len(t), t, b))
        hits.sort(key=lambda x: -x[0])  # 长标题更具体，优先
        out: list[dict] = []
        seen: set[str] = set()
        claimed: list[tuple[int, int]] = []
        for _, t, b in hits:
            if b.norm in seen:
                continue
            start = norm_text.find(t)
            if start < 0:
                continue
            end = start + len(t)
            # 已被更长的书名覆盖（如"毛毛"落在"好饿的毛毛虫"里）就丢掉
            if any(s <= start and end <= e for s, e in claimed):
                continue
            seen.add(b.norm)
            claimed.append((start, end))
            out.append(b.brief())
            if len(out) >= limit:
                break
        return out

    def context_for_prompt(self, page_text: str, limit: int = 2) -> str:
        """给故事生成/问答补充书目背景；无命中返回空串。"""
        hits = self.match_text(page_text, limit=limit)
        if not hits:
            return ""
        parts = []
        for h in hits:
            bits = [f"《{h['title']}》"]
            if h["authors"]:
                bits.append("作者：" + "、".join(h["authors"][:3]))
            if h["age_band"]:
                bits.append(f"适读年龄：{h['age_band']} 岁")
            if h["subjects"]:
                bits.append("主题：" + "、".join(h["subjects"][:4]))
            if h["summary"]:
                bits.append("简介：" + h["summary"][:120])
            parts.append("；".join(bits))
        return "本地书库参考：\n" + "\n".join(parts)

    # ---------------------------------------------------------------- QA
    _AUTHOR_Q = re.compile(r"作者是谁|谁写的|谁创作的|作者是|写书的人|是谁写")
    _SUMMARY_Q = re.compile(r"讲了什么|讲的是什么|说的什么|说的是什么|讲的啥|主要内容|这本书讲")
    _AGE_Q = re.compile(r"适合几岁|多大|几岁看|适读|年龄")
    _SERIES_Q = re.compile(r"类似|还有没有|还有别的|推荐.*书|同系列")

    def answer_meta(self, question: str, page_text: str = "") -> dict | None:
        """能靠本地书库直接答的元问题就返回 {"text","source","books"}，否则 None。"""
        self.load()
        q = (question or "").strip()
        if not q:
            return None
        book = self._locate(q, page_text)
        if book is None:
            return None

        if self._AUTHOR_Q.search(q):
            if not book.authors:
                return None
            return {
                "text": f"《{book.title}》的作者是{'、'.join(book.authors[:3])}。",
                "source": "kb",
                "books": [book.brief()],
            }
        if self._AGE_Q.search(q):
            if not book.age_band:
                return None
            return {
                "text": f"《{book.title}》一般适合 {book.age_band} 岁的小朋友读。",
                "source": "kb",
                "books": [book.brief()],
            }
        if self._SUMMARY_Q.search(q):
            if not book.summary:
                return None
            return {
                "text": f"《{book.title}》讲的是：{book.summary[:160]}",
                "source": "kb",
                "books": [book.brief()],
            }
        if self._SERIES_Q.search(q):
            related = self._related(book, limit=3)
            if not related:
                return None
            names = "、".join(f"《{r['title']}》" for r in related)
            return {
                "text": f"和《{book.title}》有点像的还有：{names}。",
                "source": "kb",
                "books": related,
            }
        return None

    def _locate(self, question: str, page_text: str) -> Book | None:
        """确认"这本书"到底是哪本；证据不够就返回 None，交给 LLM 按页回答。

        页面正文里随便出现一个短书名（"兔子""团圆"）不能当成当前书：
        旧实现 min_len=2，孩子问"这本书讲了什么"时会被抢答成另一本书的
        简介（现场复现：回答内容和这一页完全无关）。规则：
          - 标题 ≥4 字，正文里出现即可；
          - 标题 <4 字，必须带书名号《》出现才算数；
          - 问题里直接念出书名时，标题必须原样出现在问题里（模糊检索不算）。
        """
        hits = self.match_text(page_text, limit=3) if page_text else []
        for h in hits:
            title = str(h.get("title") or "")
            if len(_norm(title)) >= 4 or f"《{title}》" in page_text:
                return self._by_id(h["id"])
        # 问题里直接念出书名
        best = self.search(question, limit=1, min_score=60.0)
        if best:
            book = self._by_id(best[0]["id"])
            if book is not None and _norm(book.title) in _norm(question):
                return book
        return None

    def _by_id(self, book_id: str) -> Book | None:
        for b in self._books:
            if b.id == book_id:
                return b
        return None

    def _related(self, book: Book, limit: int = 3) -> list[dict]:
        tags = {_norm(s) for s in book.subjects if len(_norm(s)) >= 2}
        if not tags:
            return []
        scored: list[tuple[int, Book]] = []
        for b in self._books:
            if b.id == book.id:
                continue
            if book.age_band and b.age_band and b.age_band != book.age_band:
                continue
            overlap = len(tags & {_norm(s) for s in b.subjects})
            if overlap:
                scored.append((overlap, b))
        scored.sort(key=lambda x: (-x[0], len(x[1].title)))
        return [b.brief() for _, b in scored[:limit]]

    # ---------------------------------------------------------------- stats
    def stats(self) -> dict:
        self.load()
        by_source: dict[str, int] = {}
        by_age: dict[str, int] = {}
        for b in self._books:
            by_source[b.source] = by_source.get(b.source, 0) + 1
            key = b.age_band or "未标注"
            by_age[key] = by_age.get(key, 0) + 1
        return {
            "enabled": bool(self._books),
            "total": len(self._books),
            "path": str(self.path),
            "by_source": by_source,
            "by_age_band": by_age,
            "generated_at": (self.meta or {}).get("generated_at", ""),
        }


_KB: BookKB | None = None
_KB_LOCK = threading.Lock()


def get_kb() -> BookKB:
    """进程内单例；首次调用触发加载，缺失文件时返回空库不抛异常。"""
    global _KB
    if _KB is None:
        with _KB_LOCK:
            if _KB is None:
                _KB = BookKB().load()
    return _KB
