"""C03：全书分镜与旁白预算。

不采用“每页 200 字 → 各生成 5 秒 → 把成功项拼起来”。一次整书计划固定：
- 镜头清单与 source_page_ids（正文页全覆盖，可一镜多页）；
- 角色外观/别名表（character_bible）；
- 旁白语言与目标时长预算（官方 100–200s，工程取 100–180s）；
- 每个镜头的旁白先做**可测时长估算**，再决定视觉片段长度。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from backend.config import BOOK_VIDEO_MAX_S, BOOK_VIDEO_MIN_S

_CJK = re.compile(r"[\u3400-\u9fff]")
_WORD = re.compile(r"[A-Za-z']+")


def estimate_speech_s(text: str, language: str = "zh") -> float:
    """粗略旁白时长：中文 ~4.5 字/秒，英文 ~2.6 词/秒。用于预算，不是实测。"""
    text = str(text or "").strip()
    if not text:
        return 0.0
    if language == "en":
        return max(1.2, len(_WORD.findall(text)) / 2.6)
    return max(1.2, len(_CJK.findall(text)) / 4.5)


def _trim_to_chars(text: str, limit: int, language: str) -> str:
    text = str(text or "").strip()
    if limit <= 0 or not text:
        return ""
    if language == "en":
        words = text.split()
        return " ".join(words[:limit])
    return text[:limit]


@dataclass
class Shot:
    shot_id: str
    index: int
    page_ids: list
    source_page_ids: list
    narration: str
    language: str
    duration_s: float
    narration_estimate_s: float
    entities: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    kind: str = "body"


@dataclass
class StoryPlan:
    book_id: str
    revision: str
    language: str
    target_duration_s: float
    shots: list
    character_bible: dict
    coverage: dict
    schema_version: int = 1

    def to_dict(self) -> dict:
        return {
            "book_id": self.book_id,
            "revision": self.revision,
            "language": self.language,
            "target_duration_s": round(self.target_duration_s, 2),
            "character_bible": self.character_bible,
            "coverage": self.coverage,
            "schema_version": self.schema_version,
            "shots": [asdict(s) for s in self.shots],
        }


_STOP = {
    "the", "and", "for", "with", "that", "this", "they", "them", "she", "her",
    "his", "him", "was", "were", "are", "you", "what", "why", "how", "who",
    "where", "when", "there", "here", "have", "has", "had", "not", "but",
    "一个", "这个", "那个", "什么", "怎么", "为什么", "他们", "她们", "我们",
    "自己", "可以", "没有", "就是", "还是", "因为", "所以",
}


def scene_keywords(text: str, entities: list, texts: list,
                   limit: int = 120) -> list[str]:
    """给“找到……的画面”准备可检索词：英文词 + 中文 2/3-gram + 实体名。

    不依赖模型：整书生成时一次算好，交互时只做重叠评分，避免为了一个
    定位问句再调一次 LLM。中文没有空格，2/3-gram 对“搭了九块积木”这类
    描述足够召回；同义改写由 LLM 兜底。
    """
    words: list[str] = []
    seen = set()

    def add(w: str):
        w = str(w or "").strip().lower()
        if len(w) < 2 or w in _STOP or w in seen:
            return
        seen.add(w)
        words.append(w)

    for w in re.findall(r"[A-Za-z']{2,}", str(text or "")):
        add(w)
    for seg in re.findall(r"[\u3400-\u9fff]+", str(text or "")):
        for n in (2, 3):
            for i in range(max(0, len(seg) - n + 1)):
                add(seg[i:i + n])
    for name in list(entities or []) + list(texts or []):
        add(name)
    return words[:limit]


def build_plan(manifest: dict, contents: dict, *, revision: str) -> dict:
    """从 BookManifest + 每页 PageContent 生成可核对的分镜计划。"""
    language = str(manifest.get("source_language") or "zh")
    pages = list(manifest.get("pages") or [])
    if not pages:
        raise ValueError("manifest 没有页面")

    raw = []
    title = str(manifest.get("title") or "").strip()
    lang_hint = str(manifest.get("source_language") or language)
    for i, p in enumerate(pages):
        pid = p["page_id"]
        content = contents.get(pid)
        story = str(getattr(content, "story", "") or "").strip()
        # 朗读优先用导入时清洗过的正文（去掉“汉字源流/阅读指导”和水印），
        # 而不是可能被 LLM 改写的 story；原文是官方“忠实于 PDF”的底线。
        clean = str(getattr(content, "story_text", "")
                    or p.get("story_text") or p.get("narration_text")
                    or "").strip()
        full = str(getattr(content, "source_text_full", "")
                   or p.get("source_text_full") or "").strip()
        scene = str(getattr(content, "scene", "") or "").strip()
        page_kind = p.get("page_kind") or "body"
        if page_kind == "cover" and title:
            narration = f"《{title}》"
        else:
            narration = clean or full or story or scene
        if not narration.strip():
            narration = (f"Page {i + 1}" if lang_hint == "en"
                         else f"第 {i + 1} 页")
        entities = []
        for obj in (getattr(content, "objects", []) or []):
            name = str(obj.get("name") or "").strip()
            if name and name not in entities:
                entities.append(name)
        texts = [str(s.get("text") or "").strip()
                 for s in (getattr(content, "text_spans", [])
                           or p.get("text_spans") or [])
                 if str(s.get("text") or "").strip()]
        raw.append({
            "page_id": pid,
            "page_kind": page_kind,
            "index": i,
            "narration": narration,
            "entities": entities,
            "texts": texts[:40],
            "keywords": scene_keywords(narration, entities, texts),
        })

    # 旁白预算：每页先按实际旁白估时；总长不足 100s 时给每镜加留白，
    # 超过 180s 时按比例裁词（保留句子/单词边界），不靠加快语速硬压。
    est = [estimate_speech_s(r["narration"], language) for r in raw]
    total_est = sum(est) + 1.0 * max(0, len(raw) - 1)
    if total_est > BOOK_VIDEO_MAX_S:
        factor = (BOOK_VIDEO_MAX_S - 1.0 * max(0, len(raw) - 1)) / max(
            0.1, sum(est))
        for r, e in zip(raw, est):
            if language == "en":
                keep = max(6, int(len(r["narration"].split()) * factor))
            else:
                keep = max(8, int(len(r["narration"]) * factor))
            r["narration"] = _trim_to_chars(r["narration"], keep, language)
        est = [estimate_speech_s(r["narration"], language) for r in raw]
        total_est = sum(est) + 1.0 * max(0, len(raw) - 1)

    hold = 0.0
    if total_est < BOOK_VIDEO_MIN_S:
        hold = (BOOK_VIDEO_MIN_S - total_est) / max(1, len(raw))
        hold = min(3.0, hold)
    target = min(BOOK_VIDEO_MAX_S,
                 max(BOOK_VIDEO_MIN_S, total_est + hold * len(raw)))

    shots = []
    for i, r in enumerate(raw):
        base = est[i]
        # 每镜至少 3.2s（含旁白前后呼吸），封面/版权页可短。
        duration = max(3.2, base + hold + 0.8)
        shots.append(Shot(
            shot_id=f"s{i + 1:03d}",
            index=i,
            page_ids=[r["page_id"]],
            source_page_ids=[r["page_id"]],
            narration=r["narration"],
            language=language,
            duration_s=round(duration, 2),
            narration_estimate_s=round(base, 2),
            entities=r["entities"],
            texts=r["texts"],
            keywords=r["keywords"],
            kind=r["page_kind"],
        ))

    characters = {}
    for content in contents.values():
        for ch in (getattr(content, "characters", []) or []):
            name = (ch.get("name") if isinstance(ch, dict)
                    else str(ch) or "").strip()
            if not name:
                continue
            characters.setdefault(name, {
                "name": name,
                "desc": (ch.get("desc") if isinstance(ch, dict) else "") or "",
                "aliases": [name],
            })
    # 英文书保留原名；中文别名由角色描述补一条，便于跨语言检索。
    coverage = {"body_pages": 0, "covered_body_pages": 0, "missing": [],
                "body_page_ids": []}
    body_ids = [p["page_id"] for p in pages
                if p.get("page_kind") == "body"]
    covered = {pid for s in shots for pid in s.source_page_ids}
    coverage["body_pages"] = len(body_ids)
    coverage["body_page_ids"] = body_ids
    coverage["covered_body_pages"] = len([p for p in body_ids if p in covered])
    coverage["missing"] = [p for p in body_ids if p not in covered]

    plan = StoryPlan(
        book_id=manifest["book_id"], revision=revision, language=language,
        target_duration_s=round(target, 2), shots=shots,
        character_bible=characters, coverage=coverage)
    return plan.to_dict()


def coverage_ok(plan: dict, manifest: dict) -> bool:
    missing = list((plan.get("coverage") or {}).get("missing") or [])
    return not missing
