"""Stable MD5 provenance fingerprints for matched Zhihu sources.

The digest is a reproducible provenance checksum, not a secret signature.  It
is computed from a canonical JSON object containing only the normalized Zhihu
source URL, title, and author, so clients and logs can verify that they refer
to the same source record.  Missing or non-Zhihu URLs return an empty string;
the backend never fabricates a verification code for an untraceable source.

Canonicalization maps answer URLs to ``https://www.zhihu.com/answer/<id>`` and
article URLs to ``https://zhuanlan.zhihu.com/p/<id>``, dropping tracking query
strings and fragments.  Title and author use NFKC, whitespace collapsing and
case folding; the trailing `` - 知乎`` title suffix is removed.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

_ZHIHU_HOSTS = frozenset({"zhihu.com", "www.zhihu.com", "zhuanlan.zhihu.com"})
_ZHIHU_TITLE_SUFFIX = re.compile(r"\s*[-–—|｜]\s*知乎(?:专栏|回答)?\s*$")
_ANSWER_PATH = re.compile(r"^/question/[0-9]+/answer/([0-9]+)$")
_BARE_ANSWER_PATH = re.compile(r"^/answer/([0-9]+)$")
_ARTICLE_PATH = re.compile(r"^/p/([0-9]+)$")
_WHITESPACE = re.compile(r"\s+")


def _normalize_text(value: object) -> str:
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _normalize_title(value: object) -> str:
    title = _normalize_text(value)
    return _ZHIHU_TITLE_SUFFIX.sub("", title).strip().casefold()


def _normalize_author(value: object) -> str:
    return _normalize_text(value).casefold()


def normalize_source_url(url: object) -> str:
    """Return a canonical HTTPS Zhihu post URL, or "" when it is not traceable."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return ""
    if (parsed.scheme.lower() != "https" or parsed.username is not None
            or parsed.password is not None):
        return ""
    host = (parsed.hostname or "").lower()
    if host not in _ZHIHU_HOSTS or port not in (None, 443):
        return ""
    path = re.sub(r"/{2,}", "/", parsed.path or "").rstrip("/")
    answer = _ANSWER_PATH.fullmatch(path)
    if answer:
        return f"https://www.zhihu.com/answer/{answer.group(1)}"
    bare = _BARE_ANSWER_PATH.fullmatch(path)
    if bare:
        return f"https://www.zhihu.com/answer/{bare.group(1)}"
    article = _ARTICLE_PATH.fullmatch(path)
    if article:
        return f"https://zhuanlan.zhihu.com/p/{article.group(1)}"
    return ""


def canonical_source(source: dict | None) -> dict | None:
    """Return the canonical fields used by :func:`source_md5`."""
    if not isinstance(source, dict):
        return None
    url = normalize_source_url(source.get("url") or source.get("Url") or "")
    if not url:
        return None
    return {
        "author": _normalize_author(source.get("author") or source.get("AuthorName") or ""),
        "title": _normalize_title(source.get("title") or source.get("Title") or ""),
        "url": url,
    }


def source_md5(source: dict | None) -> str:
    """Return a 32-char lowercase MD5 for a traceable Zhihu source, else ""."""
    payload = canonical_source(source)
    if payload is None:
        return ""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.md5(canonical.encode("utf-8"), usedforsecurity=False).hexdigest()


def attach_source_md5(source: dict | None) -> dict | None:
    """Return a copy of ``source`` carrying the freshly computed ``source_md5``.

    Existing digests are never trusted: valid sources are recomputed, and a
    missing/invalid URL cannot retain a caller-supplied verification code.
    """
    if not isinstance(source, dict):
        return source
    digest = source_md5(source)
    if not digest:
        if "source_md5" not in source:
            return source
        return {key: value for key, value in source.items() if key != "source_md5"}
    if source.get("source_md5") == digest:
        return source
    return {**source, "source_md5": digest}
