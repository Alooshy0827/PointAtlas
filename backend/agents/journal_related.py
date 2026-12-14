"""探索手记延伸阅读：根据孩子记录的实物与追问，检索真实知乎科普延伸好帖。

红线：
- 只返回通过真实 search_posts() 检索到的 HTTPS 知乎原帖；
- 严格复用儿童安全闸与非科普过滤，绝不伪造答主、标题或链接；
- 自动排除与手记主原帖相同路径的重复帖子。
"""
from __future__ import annotations

from copy import deepcopy
import re
import time

from .content_safety import check_text, contains_private_disclosure
from .source_match import SCIENCE
from .treasure_map import (
    _ADULT_HOT_CUES,
    _EXPLANATION,
    _NON_SCIENCE,
    _clean,
    _eligible,
    _post_path,
)
from .zhihu_search import SearchUnavailable, search_posts

INPUT_HINT = "换一个适合小朋友继续阅读的自然或生活词试试吧。"

_CACHE_TTL = 30 * 60
_CACHE_LIMIT = 200
_cache: dict[tuple[str, str, str, int], tuple[float, list[dict]]] = {}


def reset_cache() -> None:
    _cache.clear()


def _normalize_query_text(text: str, max_len: int) -> str:
    cleaned = _clean(text)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned).strip()
    return cleaned[:max_len]


def _validate_safe_input(label: str, question: str) -> None:
    if not label:
        raise ValueError(INPUT_HINT)
    for value in (label, question):
        if not value:
            continue
        if (
            contains_private_disclosure(value)
            or check_text(value, stage="input", age=7).action != "pass"
            or _ADULT_HOT_CUES.search(value)
            or _NON_SCIENCE.search(value)
        ):
            raise ValueError(INPUT_HINT)


def _same_post(path_a: str, path_b: str) -> bool:
    if not path_a or not path_b:
        return False
    if path_a == path_b:
        return True
    if path_a.startswith(path_b + "/answer/") or path_b.startswith(path_a + "/answer/"):
        return True
    if "/answer/" in path_a and "/answer/" in path_b:
        return path_a.rsplit("/", 1)[1] == path_b.rsplit("/", 1)[1]
    return False


async def fetch_related_posts(
    label: str,
    exclude_url: str = "",
    question: str = "",
    limit: int = 3,
) -> list[dict]:
    """返回 0..limit 篇真实知乎延伸好帖（已排除 exclude_url 对应的主原帖）。"""
    clean_label = _normalize_query_text(label, 32)
    clean_question = _normalize_query_text(question, 80)
    _validate_safe_input(clean_label, clean_question)

    bounded_limit = max(1, min(int(limit) if isinstance(limit, int) else 3, 5))
    exclude_path = _post_path(exclude_url)
    cache_key = (clean_label, exclude_path, clean_question, bounded_limit)
    now = time.time()
    cached = _cache.get(cache_key)
    if cached and 0 <= now - cached[0] < _CACHE_TTL:
        return deepcopy(cached[1])

    query = f"{clean_label} {clean_question}" if clean_question else f"{clean_label} 科普 故事 原理"
    try:
        posts = await search_posts(query)
    except SearchUnavailable:
        return []

    terms = [clean_label]
    if len(clean_label) >= 3:
        terms.append(clean_label[:2])

    candidates: list[tuple[tuple, dict]] = []
    seen_paths: set[str] = set()
    for post in posts:
        if not isinstance(post, dict):
            continue
        url = post.get("Url") or post.get("url") or ""
        path = _post_path(url)
        if not path or _same_post(path, exclude_path) or path in seen_paths:
            continue
        title = _clean(post.get("Title") or post.get("title"))
        title = re.sub(r"\s*[-–—|｜]\s*知乎(?:专栏|回答)?$", "", title).strip()
        author = _clean(post.get("AuthorName") or post.get("author"))
        body = _clean(post.get("ContentText") or post.get("content") or post.get("excerpt"))
        if not _eligible(title, author, body):
            continue
        in_title = any(term in title for term in terms)
        in_body = [body.index(term) for term in terms if term in body]
        if not (in_title or in_body):
            continue
        explains = bool(SCIENCE.search(body))
        if not explains and not _EXPLANATION.search(title + " " + body):
            continue
        votes = post.get("VoteUpCount") or post.get("VoteupCount") or 0
        start = max(0, min(in_body) - 24) if in_body else 0
        excerpt = body[start:start + 90].strip()
        item = {
            "title": title,
            "author": author,
            "url": url,
            "excerpt": excerpt,
        }
        score = (in_title, explains, bool(in_body), votes if isinstance(votes, int) else 0)
        candidates.append((score, item))
        seen_paths.add(path)

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    result = [item for _, item in candidates[:bounded_limit]]

    if result:
        if len(_cache) >= _CACHE_LIMIT:
            _cache.clear()
        _cache[cache_key] = (now, deepcopy(result))
    return result
