"""本地儿童知识库：古诗、童谣、百科常识、绘本正文。

与 book_kb 分工：
  book_kb        「这是哪本书、作者是谁、适合几岁」
  knowledge_kb   「背首诗、唱个童谣、为什么天空是蓝的」

全部本地检索，命中就直接回答，不走 VLM/LLM。数据由
`tools/fetch_knowledge_kb.py` 生成到 `data/kb/`：
  poems.jsonl    古诗/蒙学/诗经/楚辞/宋词
  rhymes.jsonl   传统童谣
  facts.jsonl    儿童百科常识
  stories.jsonl  用户自备绘本正文索引
"""
from __future__ import annotations

import json
import random
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from backend.config import DATA_DIR, ASSET_DATA_DIR

KB_DIR = ASSET_DATA_DIR / "kb"
FILES = {
    "poem": KB_DIR / "poems.jsonl",
    "rhyme": KB_DIR / "rhymes.jsonl",
    "fact": KB_DIR / "facts.jsonl",
    "story": KB_DIR / "stories.jsonl",
}


def _str_list(value) -> list[str]:
    """text/tags 应为数组；手改成字符串/数字时按空处理，不逐字符拆开。"""
    if not isinstance(value, (list, tuple)):
        return []
    return [str(x) for x in value]

_RHYME_Q = re.compile(r"童谣|儿歌|唱一首|唱个|唱支|哄睡|摇篮曲")
_POEM_Q = re.compile(r"古诗|背诗|念诗|背一首|念一首|诗句|唐诗|宋词|诗经|"
                     r"什么诗|哪首诗|谁写的诗|写过.{0,6}诗")
_FACT_Q = re.compile(r"为什么|为啥|是什么|什么是|怎么会|怎么形成|有什么用|"
                     r"注意什么|要注意|怎么办")

_T2S: dict[str, str] | None = None


def _t2s_table() -> dict[str, str]:
    """加载 OpenCC 繁简单字表（可选；缺失时退化为原文）。"""
    global _T2S
    if _T2S is not None:
        return _T2S
    table: dict[str, str] = {}
    path = KB_DIR / "raw" / "t2s.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            src, dst = parts[0].strip(), parts[1].strip().split(" ")[0]
            if len(src) == 1 and dst:
                table[src] = dst
    _T2S = table
    return table


def _to_simplified(s: str) -> str:
    table = _t2s_table()
    return "".join(table.get(c, c) for c in (s or "")) if table else (s or "")


def _norm(s: str) -> str:
    s = _to_simplified(unicodedata.normalize("NFKC", s or ""))
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s)
    return s.lower()


@dataclass
class Item:
    id: str
    kind: str
    title: str = ""
    author: str = ""
    text: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    age_band: str = ""
    question: str = ""
    source: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def body(self) -> str:
        return "".join(self.text)

    def speak_text(self) -> str:
        if self.kind == "fact":
            return f"{_to_simplified(self.question)}{_to_simplified(self.body)}"
        head = f"《{_to_simplified(self.title)}》"
        if self.author:
            head += f"，{_to_simplified(self.author)}"
        body = _to_simplified(self.body)
        return f"{head}。{body}" if self.kind == "poem" else f"{head}：{body}"

    def brief(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title or self.question,
            "author": self.author,
            "age_band": self.age_band,
            "text": self.text[:6],
            "tags": self.tags[:6],
        }


class KnowledgeKB:
    def __init__(self, root: Path = KB_DIR):
        self.root = root
        self._files = {k: root / p.name for k, p in FILES.items()}
        self._items: dict[str, list[Item]] = {k: [] for k in FILES}
        self._loaded = False
        self._lock = threading.Lock()

    def load(self) -> "KnowledgeKB":
        with self._lock:
            if self._loaded:
                return self
            for kind, path in self._files.items():
                if not path.exists():
                    continue
                with path.open(encoding="utf-8") as f:
                    for line in f:
                        try:
                            d = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        # 合法 JSON 但不是对象时 .get() 会抛；一行坏数据
                        # 不该让整库加载中断、后续问答永远少一类内容。
                        if not isinstance(d, dict):
                            continue
                        try:
                            self._items[kind].append(Item(
                                id=str(d.get("id", "")),
                                kind=kind,
                                title=str(d.get("title", "")),
                                author=str(d.get("author", "")),
                                text=_str_list(d.get("text")),
                                tags=_str_list(d.get("tags")),
                                age_band=str(d.get("age_band", "")),
                                question=str(d.get("question", "")),
                                source=str(d.get("source", "")),
                                extra={"pages": d.get("pages")} if d.get("pages") else {},
                            ))
                        except (TypeError, ValueError):
                            continue
            # 全部成功后才标记已加载：中途异常下次还能重试，而不是永远半库。
            self._loaded = True
            return self

    def __len__(self) -> int:
        return sum(len(v) for v in self._items.values())

    def stats(self) -> dict:
        self.load()
        return {
            "enabled": bool(len(self)),
            "total": len(self),
            "by_kind": {k: len(v) for k, v in self._items.items()},
            "path": str(self.root),
        }

    # ---------------------------------------------------------------- 检索
    def _score(self, item: Item, q: str) -> float:
        if not q:
            return 0.0
        title = _norm(item.title or item.question)
        if not title:
            return 0.0
        if title == q:
            return 100.0
        if q in title:
            return 80.0
        if title in q and len(title) >= 2:
            return 75.0
        if q in _norm(item.author):
            return 60.0
        if any(q in _norm(t) for t in item.tags):
            return 45.0
        # 正文命中：只对短查询做，长句容易误命中
        if len(q) <= 8 and q in _norm(item.body):
            return 40.0
        ratio = SequenceMatcher(None, q, title).ratio()
        return 40.0 * ratio if ratio >= 0.62 else 0.0

    def search(self, query: str, kind: str | None = None,
               limit: int = 5) -> list[dict]:
        self.load()
        q = _norm(query)
        kinds = [kind] if kind in self._items else list(self._items)
        scored: list[tuple[float, Item]] = []
        for k in kinds:
            for item in self._items[k]:
                s = self._score(item, q)
                if s >= 30:
                    scored.append((s, item))
        scored.sort(key=lambda x: -x[0])
        out = []
        seen: set[str] = set()
        for s, item in scored:
            key = _norm(item.title or item.question)
            if key in seen:
                continue
            seen.add(key)
            d = item.brief()
            d["score"] = round(s, 1)
            out.append(d)
            if len(out) >= limit:
                break
        return out

    # ---------------------------------------------------------------- 问答
    def answer(self, question: str) -> dict | None:
        """能本地答就返回 {"text","kind","item"}，否则 None。"""
        self.load()
        q = _norm(question)
        if not q:
            return None

        # 1) 明确点名某首童谣/古诗（标题出现在问题里）
        for kind in ("rhyme", "poem"):
            hit = self._match_title(q, kind)
            if hit:
                return {"text": hit.speak_text(), "kind": kind,
                        "item": hit.brief(), "source": "kb"}

        # 2) 童谣：优先按标签/主题找，找不到给一首短的
        if _RHYME_Q.search(question):
            item = self._by_tag(q, "rhyme") or self._pick_rhyme()
            if item:
                return {"text": item.speak_text(), "kind": "rhyme",
                        "item": item.brief(), "source": "kb"}

        # 3) 古诗：优先按作者，再按主题标签，最后给一首短的
        if _POEM_Q.search(question):
            item = (self._by_author(q, "poem")
                    or self._by_tag(q, "poem")
                    or self._pick_poem())
            if item:
                return {"text": item.speak_text(), "kind": "poem",
                        "item": item.brief(), "source": "kb"}

        # 4) 百科：问句与内置问题/标签匹配
        if _FACT_Q.search(question):
            item = self._match_fact(q)
            if item:
                return {"text": item.speak_text(), "kind": "fact",
                        "item": item.brief(), "source": "kb"}

        # 5) 用户自备绘本正文：问"这一页讲了什么"时按书名/页匹配
        story = self._match_story(q)
        if story:
            return {"text": story, "kind": "story", "item": {},
                    "source": "kb"}
        return None

    def _match_title(self, q: str, kind: str) -> Item | None:
        best = None
        for item in self._items[kind]:
            t = _norm(item.title)
            if len(t) >= 2 and t in q:
                if best is None or len(t) > len(_norm(best.title)):
                    best = item
        return best

    def _by_tag(self, q: str, kind: str) -> Item | None:
        best: tuple[int, Item] | None = None
        for item in self._items[kind]:
            score = sum(1 for t in item.tags if _norm(t) and _norm(t) in q)
            if score and (best is None or score > best[0]):
                best = (score, item)
        return best[1] if best else None

    def _by_author(self, q: str, kind: str) -> Item | None:
        """问题里直接出现作者名（如“李白写过什么诗”）。"""
        best: Item | None = None
        for item in self._items[kind]:
            name = _norm(item.author)
            if len(name) < 2 or name not in q:
                continue
            # 同一作者取最短的一首，孩子更容易跟读
            if best is None or len(item.body) < len(best.body):
                best = item
        return best

    def _pick_rhyme(self) -> Item | None:
        pool = [x for x in self._items["rhyme"] if len(x.body) <= 60]
        return random.choice(pool) if pool else None

    def _pick_poem(self) -> Item | None:
        # 优先选孩子跟读得动的短诗，且避开词牌/长调
        pool = [x for x in self._items["poem"]
                if x.age_band in ("6-9", "9-12")
                and 8 <= len(x.body) <= 80
                and x.title not in ("宋词", "全唐诗")]
        return random.choice(pool) if pool else None

    def _match_fact(self, q: str) -> Item | None:
        best: tuple[float, Item] | None = None
        for item in self._items["fact"]:
            fq = _norm(item.question)
            # 去掉"为什么/是什么"这类问句壳，比较剩余关键词
            core = re.sub(r"为什么|为啥|是什么|什么是|怎么|怎样|会|的|呀|呢|吗", "", q)
            if core and (core in fq or fq in q):
                score = len(core) / max(len(fq), 1)
            else:
                score = SequenceMatcher(None, q, fq).ratio()
            if score >= 0.55 and (best is None or score > best[0]):
                best = (score, item)
        return best[1] if best else None

    def _match_story(self, q: str) -> str:
        for item in self._items["story"]:
            title = _norm(item.title)
            if len(title) >= 2 and title in q:
                pages = (item.extra.get("pages") or [])
                if pages:
                    return f"《{item.title}》第{pages[0].get('page', 1)}页：" \
                           f"{pages[0].get('text', '')[:160]}"
        return ""


_KB: KnowledgeKB | None = None
_LOCK = threading.Lock()


def get_kb() -> KnowledgeKB:
    global _KB
    if _KB is None:
        with _LOCK:
            if _KB is None:
                _KB = KnowledgeKB().load()
    return _KB
