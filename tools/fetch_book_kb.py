"""抓取并汇总儿童阅读书目知识库（离线可检索）。

数据来源：
  moe          教育部《中小学生阅读指导目录（2020 年版）》PDF（本地解析）
  openlibrary  Open Library 搜索 API（绘本 / 儿童文学 / 童话 / 中文童书等主题）
  gutenberg    Project Gutenberg 全量目录 CSV（筛选 Children / Young Adult）
  ia           Internet Archive childrenslibrary 馆藏
  bookdash     Book Dash 开放版权绘本（WordPress REST）
  douban       豆瓣读书标签页（绘本 / 童书 / 儿童文学 / 童话 / 科普绘本）

输出：
  data/book_kb/books.jsonl   统一 schema，一行一条
  data/book_kb/meta.json     来源统计、抓取时间、字段说明
  data/book_kb/raw/          原始产物（Gutenberg CSV 等）

用法：
  python -m tools.fetch_book_kb                  # 全部来源
  python -m tools.fetch_book_kb --sources moe openlibrary
  python -m tools.fetch_book_kb --quick          # 每源少量样本，验证链路
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import requests

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
OUT_DIR = ROOT / "data" / "book_kb"
RAW_DIR = OUT_DIR / "raw"

UA = "PointAtlas-KB/0.1 (+offline children book knowledge base; contact: local)"
TIMEOUT = 40

SOURCE_LABELS = {
    "moe": "教育部《中小学生阅读指导目录（2020年版）》",
    "openlibrary": "Open Library",
    "gutenberg": "Project Gutenberg",
    "ia": "Internet Archive Children's Library",
    "bookdash": "Book Dash",
    "douban": "豆瓣读书",
}


@dataclass
class Book:
    """统一书目记录。空字段不落盘，控制体积。"""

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
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v not in ("", None, [], {})}


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})


def log(msg: str) -> None:
    print(msg, flush=True)


def fetch_json(url: str, params: dict | None = None, retries: int = 3) -> Any:
    last: Exception | None = None
    for i in range(retries):
        try:
            r = _SESSION.get(url, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001 - 网络异常统一重试
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET {url} 失败: {last}")


def fetch_text(url: str, params: dict | None = None, retries: int = 3, encoding: str | None = None) -> str:
    last: Exception | None = None
    for i in range(retries):
        try:
            r = _SESSION.get(url, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            if encoding:
                r.encoding = encoding
            elif not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding or "utf-8"
            return r.text
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET {url} 失败: {last}")


def norm_title(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"[（(].*?[）)]", "", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s)
    return s.lower()


def parse_year(v: Any) -> int | None:
    if isinstance(v, int):
        return v if 1000 < v < 2100 else None
    m = re.search(r"(1[5-9]\d{2}|20\d{2})", str(v or ""))
    return int(m.group(1)) if m else None


AGE_RULES = [
    (re.compile(r"picture book|picture books|绘本|图画书|board book|toddler", re.I), "3-6"),
    (re.compile(r"juvenile|children|儿童|少儿|童话|fairy tale|早期阅读|亲子", re.I), "6-9"),
    (re.compile(r"young adult|teen|青少年|少年", re.I), "9-12"),
]


def infer_age(text: str) -> str:
    for pat, band in AGE_RULES:
        if pat.search(text or ""):
            return band
    return ""


# --------------------------------------------------------------------------- #
# 来源 1：教育部阅读指导目录
# --------------------------------------------------------------------------- #

_MOE_ROW = re.compile(
    r"^\s*\|?\s*(\d{1,3})\s*[|｜]\s*(小学[1-6]-[1-6]|小学|初中|高中)\s*[|｜]\s*([^|｜]*?)\s*[|｜]\s*([^|｜]*?)\s*[|｜]\s*([^|｜]*?)\s*\|?\s*$"
)
_MOE_PDF_ROW = re.compile(
    r"^(\d{1,3})\s+(小学[1-6]-[1-6]|初中|高中)\s+(人文社科|文学|自然科学|艺术)\s*(.*)$"
)
_MOE_AUTHOR_MARK = re.compile(
    r"(著|编著|编|绘|译|图|文|画|等|主编|编订|供稿|改编|绘画|原著|译注|评注|编注|选注|校注|注译|选译|编写|编译)$"
)
# 学段 -> (年级, 年龄带)
_MOE_BAND = {
    "小学1-2": ("小学1-2年级", "6-7"),
    "小学3-4": ("小学3-4年级", "8-9"),
    "小学5-6": ("小学5-6年级", "10-11"),
    "小学": ("小学", "6-11"),
    "初中": ("初中", "12-14"),
    "高中": ("高中", "15-17"),
}


def _moe_book(stage: str, no: int, title: str, author: str, category: str) -> Book:
    grade, band = _MOE_BAND.get(stage, (stage, ""))
    return Book(
        id=f"moe:{stage}:{no}",
        source="moe",
        title=title.strip(),
        authors=[author.strip()] if author and author.strip() not in ("", "-", "——") else [],
        language="zh",
        grade=grade,
        age_band=band,
        subjects=[category] if category else [],
        url="http://www.moe.gov.cn/",
        license="public-domain-document",
        extra={"rank": no, "stage": stage},
    )


def _parse_moe_markdown(text: str) -> list[Book]:
    """解析 WebFetch 转换出的 markdown 表格（书名/作者分列，最可靠）。"""
    books: list[Book] = []
    for line in text.splitlines():
        m = _MOE_ROW.match(line.strip())
        if not m:
            continue
        no, stage, category, title, author = m.groups()
        if not title.strip() or title.strip() in {"书名", "图书名称"}:
            continue
        books.append(_moe_book(stage, int(no), title, author, category))
    return books


def _split_title_author(rest: str) -> tuple[str, str]:
    """把 PDF 行尾的「书名 作者」拆开：取最后一次可判定作者的切分点。"""
    toks = rest.split()
    if not toks:
        return "", ""
    cut = 0
    for i in range(1, len(toks)):
        suffix = " ".join(toks[i:])
        if _MOE_AUTHOR_MARK.search(suffix) and not re.match(r"^\d", suffix) and len(suffix) <= 70:
            cut = i
    if cut == 0:
        return rest, ""
    title = toks[:cut]
    # 书名末尾是纯数字时，把下一个单字量词（年/卷/册/集/首/部/本）还回书名
    if title and title[-1].isdigit() and cut < len(toks) and len(toks[cut]) <= 2:
        title.append(toks[cut])
        cut += 1
    return " ".join(title), " ".join(toks[cut:])


def _parse_moe_pdf(path: Path) -> list[Book]:
    try:
        from pypdf import PdfReader
    except ImportError:
        log("  ! 缺少 pypdf，跳过 PDF 解析")
        return []
    reader = PdfReader(str(path))
    books: list[Book] = []
    for page in reader.pages:
        try:
            txt = page.extract_text() or ""
        except Exception:  # noqa: BLE001
            continue
        for line in txt.splitlines():
            m = _MOE_PDF_ROW.match(line.strip())
            if not m:
                continue
            no, stage, category, rest = m.group(1), m.group(2), m.group(3), m.group(4).strip()
            title, author = _split_title_author(rest)
            if not title:
                continue
            books.append(_moe_book(stage, int(no), title, author, category))
    return books


def source_moe(quick: bool = False) -> list[Book]:
    """Markdown 优先（书名/作者分列准确），PDF 补齐缺失学段。"""
    merged: dict[tuple[str, int], Book] = {}
    md = CACHE / "moe_reading_2020.md"
    if md.exists():
        for b in _parse_moe_markdown(md.read_text(encoding="utf-8")):
            merged[(b.extra.get("stage", ""), b.extra["rank"])] = b
        log(f"  Markdown 解析 {len(merged)} 条")
    pdf = CACHE / "moe_reading_2020.pdf"
    if pdf.exists():
        added = 0
        for b in _parse_moe_pdf(pdf):
            key = (b.extra.get("stage", ""), b.extra["rank"])
            if key not in merged:
                merged[key] = b
                added += 1
        log(f"  PDF 补齐 {added} 条（合计 {len(merged)}）")
    return list(merged.values())


# --------------------------------------------------------------------------- #
# 来源 2：Open Library
# --------------------------------------------------------------------------- #

OL_QUERIES = [
    'subject:"picture books"',
    'subject:"picture books for children"',
    'subject:"juvenile fiction"',
    'subject:"children\'s stories"',
    'subject:"fairy tales"',
    'subject:"nursery rhymes"',
    'subject:"children\'s poetry"',
    'subject:"alphabet books"',
    'subject:"counting"',
    'subject:"children\'s stories, chinese"',
    'subject:"chinese language"',
    'subject:"juvenile literature"',
    'subject:"early childhood education"',
    'subject:"board books"',
    'subject:"animals juvenile fiction"',
    'subject:"friendship juvenile fiction"',
    'subject:"bedtime"',
    'title:绘本',
    'title:童话',
    'title:儿童',
]


def source_openlibrary(quick: bool = False) -> list[Book]:
    books: list[Book] = []
    fields = "key,title,author_name,first_publish_year,isbn,subject,language,cover_i,edition_count,publisher"
    queries = OL_QUERIES[:3] if quick else OL_QUERIES
    pages = 1 if quick else 8
    limit = 20 if quick else 100
    for qi, q in enumerate(queries, 1):
        for page in range(1, pages + 1):
            try:
                data = fetch_json(
                    "https://openlibrary.org/search.json",
                    {"q": q, "limit": limit, "page": page, "fields": fields},
                )
            except Exception as e:  # noqa: BLE001
                log(f"  ! 查询失败 {q} p{page}: {str(e)[:80]}")
                break
            docs = data.get("docs") or []
            if not docs:
                break
            for d in docs:
                key = d.get("key") or ""
                title = (d.get("title") or "").strip()
                if not title or not key:
                    continue
                subjects = [s for s in (d.get("subject") or [])][:12]
                langs = d.get("language") or []
                books.append(
                    Book(
                        id=f"openlibrary:{key.rsplit('/', 1)[-1]}",
                        source="openlibrary",
                        title=title,
                        authors=(d.get("author_name") or [])[:4],
                        isbn=[str(x) for x in (d.get("isbn") or [])[:4]],
                        year=parse_year(d.get("first_publish_year")),
                        language=langs[0] if langs else "",
                        subjects=subjects,
                        age_band=infer_age(" ".join(subjects) + " " + q),
                        url=f"https://openlibrary.org{key}",
                        license="openlibrary-metadata",
                        extra={"cover_i": d.get("cover_i"), "editions": d.get("edition_count")},
                    )
                )
            log(f"  [{qi}/{len(queries)}] {q} p{page} +{len(docs)}")
            time.sleep(0.4)
    return books


# --------------------------------------------------------------------------- #
# 来源 3：Project Gutenberg 目录 CSV
# --------------------------------------------------------------------------- #

GUTENBERG_CSV = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv"
_GUT_CHILD = re.compile(r"children|juvenile|young adult|fairy|nursery|picture book|folklore", re.I)


def source_gutenberg(quick: bool = False) -> list[Book]:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    local = RAW_DIR / "pg_catalog.csv"
    if not local.exists() or local.stat().st_size < 1_000_000:
        log("  下载 pg_catalog.csv ...")
        last: Exception | None = None
        for i in range(3):
            try:
                with _SESSION.get(GUTENBERG_CSV, timeout=180, stream=True) as r:
                    r.raise_for_status()
                    tmp = local.with_suffix(".part")
                    with tmp.open("wb") as f:
                        for chunk in r.iter_content(1 << 16):
                            f.write(chunk)
                    tmp.replace(local)
                break
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(3 * (i + 1))
        else:
            log(f"  ! 下载失败: {last}")
            return []
    log(f"  CSV 大小 {local.stat().st_size / 1e6:.1f} MB")

    books: list[Book] = []
    with local.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("Type") or "").strip() not in ("Text",):
                continue
            shelves = row.get("Bookshelves") or ""
            subjects = row.get("Subjects") or ""
            blob = f"{shelves} {subjects}"
            if not _GUT_CHILD.search(blob):
                continue
            title = (row.get("Title") or "").strip()
            if not title:
                continue
            books.append(
                Book(
                    id=f"gutenberg:{row.get('Text#')}",
                    source="gutenberg",
                    title=title,
                    authors=[a.strip() for a in (row.get("Authors") or "").split(";") if a.strip()][:4],
                    year=parse_year(row.get("Issued")),
                    language=(row.get("Language") or "").split(";")[0],
                    subjects=[s.strip() for s in re.split(r";", subjects) if s.strip()][:10],
                    age_band=infer_age(blob),
                    url=f"https://www.gutenberg.org/ebooks/{row.get('Text#')}",
                    license="public-domain",
                    extra={"bookshelves": shelves[:120]},
                )
            )
            if quick and len(books) >= 300:
                break
    return books


# --------------------------------------------------------------------------- #
# 来源 4：Internet Archive
# --------------------------------------------------------------------------- #

IA_QUERY = '(collection:(iacl) OR subject:("children\'s literature") OR subject:("picture books")) AND mediatype:(texts)'


def source_ia(quick: bool = False) -> list[Book]:
    books: list[Book] = []
    rows = 100 if quick else 1000
    pages = 1 if quick else 12
    for page in range(1, pages + 1):
        params = {
            "q": IA_QUERY,
            "fl[]": ["identifier", "title", "creator", "date", "year", "subject", "language", "downloads"],
            "rows": rows,
            "page": page,
            "output": "json",
            "sort[]": "downloads desc",
        }
        try:
            data = fetch_json("https://archive.org/advancedsearch.php", params)
        except Exception as e:  # noqa: BLE001
            log(f"  ! 第 {page} 页失败: {str(e)[:80]}")
            break
        docs = (((data.get("response") or {}).get("docs")) or [])
        if not docs:
            break
        for d in docs:
            ident = d.get("identifier") or ""
            title = (d.get("title") or "").strip()
            if not ident or not title:
                continue
            creator = d.get("creator")
            creators = creator if isinstance(creator, list) else ([creator] if creator else [])
            subjects = d.get("subject")
            subs = subjects if isinstance(subjects, list) else ([subjects] if subjects else [])
            lang = d.get("language")
            langs = lang if isinstance(lang, list) else ([lang] if lang else [])
            books.append(
                Book(
                    id=f"ia:{ident}",
                    source="ia",
                    title=title,
                    authors=[str(c) for c in creators][:4],
                    year=parse_year(d.get("year") or d.get("date")),
                    language=str(langs[0]) if langs else "",
                    subjects=[str(s) for s in subs][:10],
                    age_band=infer_age(" ".join(str(s) for s in subs) + " children"),
                    url=f"https://archive.org/details/{ident}",
                    license="see-item",
                    extra={"downloads": d.get("downloads")},
                )
            )
        log(f"  IA p{page} +{len(docs)}")
        time.sleep(0.6)
    return books


# --------------------------------------------------------------------------- #
# 来源 5：Book Dash
# --------------------------------------------------------------------------- #

def source_bookdash(quick: bool = False) -> list[Book]:
    books: list[Book] = []
    per_page = 20 if quick else 100
    max_pages = 1 if quick else 10
    for page in range(1, max_pages + 1):
        try:
            data = fetch_json(
                "https://bookdash.org/wp-json/wp/v2/posts",
                {"per_page": per_page, "page": page, "_fields": "id,date,link,title,excerpt"},
            )
        except Exception as e:  # noqa: BLE001
            log(f"  ! 第 {page} 页失败: {str(e)[:80]}")
            break
        if not isinstance(data, list) or not data:
            break
        for d in data:
            title = re.sub(r"<[^>]+>", "", ((d.get("title") or {}).get("rendered") or "")).strip()
            if not title:
                continue
            excerpt = re.sub(r"<[^>]+>", "", ((d.get("excerpt") or {}).get("rendered") or ""))
            books.append(
                Book(
                    id=f"bookdash:{d.get('id')}",
                    source="bookdash",
                    title=title,
                    language="en",
                    age_band="3-6",
                    summary=excerpt.strip()[:300],
                    url=d.get("link") or "",
                    year=parse_year(d.get("date")),
                    subjects=["picture book", "open license"],
                    license="cc-by",
                )
            )
        log(f"  bookdash p{page} +{len(data)}")
        time.sleep(0.5)
    return books


# --------------------------------------------------------------------------- #
# 来源 6：豆瓣读书标签
# --------------------------------------------------------------------------- #

DOUBAN_TAGS = ["绘本", "童书", "儿童文学", "图画书", "童话", "科普绘本", "亲子阅读"]
_DB_ITEM = re.compile(r'<div class="pl2">.*?</div>', re.S)


def source_douban(quick: bool = False) -> list[Book]:
    """只取标题/作者/评分等目录信息，不下载正文，低频率访问。"""
    books: list[Book] = []
    tags = DOUBAN_TAGS[:2] if quick else DOUBAN_TAGS
    pages = 1 if quick else 10  # 豆瓣每页 20 条
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        log("  ! 缺少 beautifulsoup4，跳过")
        return []
    for tag in tags:
        for page in range(pages):
            start = page * 20
            try:
                html = fetch_text(
                    "https://book.douban.com/tag/" + requests.utils.quote(tag),
                    {"start": start, "type": "T"},
                    retries=2,
                    encoding="utf-8",
                )
            except Exception as e:  # noqa: BLE001
                log(f"  ! {tag} p{page} 失败: {str(e)[:60]}")
                break
            if "检测到有异常请求" in html or "sec.douban.com" in html:
                log(f"  ! {tag} 触发反爬，停止该标签")
                break
            soup = BeautifulSoup(html, "html.parser")
            items = soup.select("li.subject-item")
            if not items:
                break
            for it in items:
                a = it.select_one("div.info h2 a") or it.select_one("div.pl2 a")
                if not a:
                    continue
                title = a.get("title") or a.get_text(strip=True)
                title = re.split(r"[:：]", title)[0].strip() if ":" in title else title.strip()
                pub = it.select_one("div.pub")
                pub_text = pub.get_text(" ", strip=True) if pub else ""
                author = re.split(r"\s*/\s*", pub_text)[0].strip() if pub_text else ""
                year = parse_year(pub_text)
                rating_el = it.select_one("span.rating_nums")
                abstract_el = it.select_one("div.info p") or it.select_one("p.abstract")
                url = a.get("href") or ""
                bid = re.search(r"/subject/(\d+)", url)
                if not title:
                    continue
                books.append(
                    Book(
                        id=f"douban:{bid.group(1) if bid else norm_title(title)[:20]}",
                        source="douban",
                        title=title,
                        authors=[author] if author else [],
                        year=year,
                        language="zh",
                        subjects=[tag],
                        age_band=infer_age(tag + " " + title),
                        summary=(abstract_el.get_text(" ", strip=True)[:300] if abstract_el else ""),
                        url=url,
                        license="metadata-only",
                        extra={"rating": rating_el.get_text(strip=True) if rating_el else ""},
                    )
                )
            log(f"  douban {tag} p{page + 1} +{len(items)}（累计 {len(books)}）")
            time.sleep(2.5)  # 礼貌间隔，避免触发反爬
    return books


# --------------------------------------------------------------------------- #
# 汇总
# --------------------------------------------------------------------------- #

SOURCES = {
    "moe": source_moe,
    "openlibrary": source_openlibrary,
    "gutenberg": source_gutenberg,
    "ia": source_ia,
    "bookdash": source_bookdash,
    "douban": source_douban,
}


def dedupe(books: Iterable[Book]) -> list[Book]:
    seen: set[str] = set()
    out: list[Book] = []
    for b in books:
        key = norm_title(b.title)
        if not key:
            continue
        authors = "|".join(norm_title(a) for a in b.authors[:1])
        sig = f"{key}|{authors}" if authors else f"{key}|{b.source}"
        if sig in seen:
            continue
        seen.add(sig)
        out.append(b)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="抓取儿童阅读书目知识库")
    ap.add_argument("--sources", nargs="*", default=list(SOURCES), choices=list(SOURCES))
    ap.add_argument("--quick", action="store_true", help="每源小样本，验证链路")
    args = ap.parse_args(argv)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    all_books: list[Book] = []
    stats: dict[str, Any] = {}
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")

    for name in args.sources:
        log(f"[{name}] {SOURCE_LABELS.get(name, name)} ...")
        t0 = time.time()
        try:
            got = SOURCES[name](quick=args.quick)
        except Exception as e:  # noqa: BLE001 - 单源失败不阻塞整体
            log(f"  ! 来源异常: {type(e).__name__}: {str(e)[:160]}")
            got = []
        got = dedupe(got)
        log(f"  => {len(got)} 条，{time.time() - t0:.1f}s")
        stats[name] = {"count": len(got), "label": SOURCE_LABELS.get(name, name)}
        all_books.extend(got)

    merged = dedupe(all_books)
    books_path = OUT_DIR / "books.jsonl"

    # 只跑部分来源时，保留上次已抓到的其他来源，避免整库被覆盖
    if set(args.sources) != set(SOURCES) and books_path.exists():
        kept = 0
        carried: dict[str, int] = {}
        with books_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("source") in args.sources:
                    continue
                b = Book(**{k: v for k, v in d.items() if k in Book.__dataclass_fields__})
                if b.title:
                    all_books.append(b)
                    kept += 1
                    carried[b.source] = carried.get(b.source, 0) + 1
        merged = dedupe(all_books)
        for name, cnt in carried.items():
            stats.setdefault(name, {"count": cnt, "label": SOURCE_LABELS.get(name, name), "carried": True})
        log(f"  保留其他来源 {kept} 条")

    with books_path.open("w", encoding="utf-8") as f:
        for b in merged:
            f.write(json.dumps(b.to_dict(), ensure_ascii=False) + "\n")

    by_age: dict[str, int] = {}
    by_lang: dict[str, int] = {}
    for b in merged:
        by_age[b.age_band or "未标注"] = by_age.get(b.age_band or "未标注", 0) + 1
        by_lang[b.language or "未标注"] = by_lang.get(b.language or "未标注", 0) + 1

    meta = {
        "generated_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total": len(merged),
        "sources": stats,
        "by_age_band": dict(sorted(by_age.items(), key=lambda kv: -kv[1])),
        "by_language": dict(sorted(by_lang.items(), key=lambda kv: -kv[1])[:20]),
        "schema": [
            "id", "source", "title", "authors", "isbn", "year", "language",
            "subjects", "age_band", "grade", "summary", "url", "license", "extra",
        ],
        "notes": "仅收录书目元数据，不含正文；用于本地检索以减少 VLM/LLM 调用。",
    }
    (OUT_DIR / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    log("")
    log(f"总计 {len(merged)} 条 -> {books_path}")
    for name, st in stats.items():
        log(f"  {name:<12} {st['count']:>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
