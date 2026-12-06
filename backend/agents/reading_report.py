"""阅读报告：把本地阅读轨迹汇总成家长可读的 MD + JSON。

数据来源（全部是已经落盘的本地文件，零 GPU / 零网络 / 零 LLM）：
  - BookMemory（每本书的阅读轨迹）：读了哪些书、哪些页、首末阅读时间；
  - dialogue（会话历史）：孩子问了什么、问答次数；
  - vocab（生词本）：识字卡上点读过哪些字、各练了几次。

为什么以 BookMemory 为页数主源：翻回旧页时页面缓存命中，对话历史不记新轮，
但 BookMemory.touch 仍更新阅读时间——它才是"这本书读到哪"的完整轨迹。

统计口径有上限（见 render_markdown 的"统计口径"段），报告如实标注，不夸大。
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from backend.config import DATA_DIR
from backend.agents import book_memory, dialogue, vocab

REPORTS_DIR = DATA_DIR / "reports"
QA_SAMPLE_LIMIT = 10
TIP_SAMPLE_LIMIT = 12
REVIEW_PAGE_LIMIT = 12
REVIEW_CHAR_LIMIT = 20
# 回看判定：last_seen 比 first_seen 晚超过此秒数才算"翻回去重读过"，
# 过滤同一瞬间的重复写入与浮点噪声。
REVISIT_EPS_S = 1.0


def _ts_str(ts: float | None) -> str:
    if not ts:
        return "—"
    try:
        return f"{datetime.fromtimestamp(float(ts)):%Y-%m-%d %H:%M:%S}"
    except Exception:
        return "—"


def _read_books(since: float | None) -> list[dict]:
    """枚举每本书的轨迹，按窗口过滤页；损坏文件跳过，不影响其余。"""
    books: list[dict] = []
    mem_dir = book_memory.MEMORY_DIR
    if not mem_dir.exists():
        return books
    for path in sorted(mem_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        pages = [p for p in (data.get("pages") or []) if isinstance(p, dict)]
        if since is not None:
            pages = [p for p in pages if float(p.get("last_seen") or 0) >= since]
        if not pages:
            continue
        pages.sort(key=lambda p: int(p.get("index") or 0))
        chars = [str(c.get("name")) for c in (data.get("characters") or [])
                 if isinstance(c, dict) and c.get("name")]
        firsts = [float(p.get("first_seen") or 0) for p in pages if p.get("first_seen")]
        lasts = [float(p.get("last_seen") or 0) for p in pages if p.get("last_seen")]
        books.append({
            "book_id": str(data.get("book_id") or path.stem),
            "title": str(data.get("title") or ""),
            "page_count": len(pages),
            "characters": chars,
            "first_seen": min(firsts) if firsts else 0.0,
            "last_seen": max(lasts) if lasts else 0.0,
            "pages": [{
                "index": int(p.get("index") or 0),
                "page_id": str(p.get("page_id") or ""),
                "summary": str(p.get("summary") or ""),
                "first_seen": float(p.get("first_seen") or 0),
                "last_seen": float(p.get("last_seen") or 0),
            } for p in pages],
        })
    books.sort(key=lambda b: b["last_seen"], reverse=True)
    return books


def _build_review(books: list[dict], words: list[dict]) -> dict:
    """回顾与查漏补缺：纯本地聚合，给家长温和的共读建议，不做任何游戏化打分。

    - 生字按点读次数分"只点过一次"与"反复练过"两档；
    - 页按 first_seen/last_seen 跨度分"只读过一遍"与"翻回去重读过"；
    - 建议是给家长的引导话术，不给孩子设关卡/积分/排名。
    """
    def _char(w: dict) -> dict:
        return {"char": str(w.get("char") or ""),
                "pinyin": str(w.get("pinyin") or ""),
                "count": int(w.get("count") or 0)}

    weak = [_char(w) for w in words if int(w.get("count") or 0) <= 1]
    solid = [_char(w) for w in words if int(w.get("count") or 0) >= 3]
    weak.sort(key=lambda c: (c["count"], c["char"]))
    solid.sort(key=lambda c: (-c["count"], c["char"]))

    once_pages: list[dict] = []
    revisit_pages: list[dict] = []
    for b in books:
        title = b.get("title") or b.get("book_id") or ""
        for p in b.get("pages") or []:
            item = {"book": title, "index": int(p.get("index") or 0),
                    "page_id": str(p.get("page_id") or ""),
                    "summary": str(p.get("summary") or "")}
            first = float(p.get("first_seen") or 0)
            last = float(p.get("last_seen") or 0)
            if last > first + REVISIT_EPS_S:
                revisit_pages.append(item)
            else:
                once_pages.append(item)
    total_once = len(once_pages)
    once_pages = once_pages[:REVIEW_PAGE_LIMIT]
    revisit_pages = revisit_pages[:REVIEW_PAGE_LIMIT]

    suggestions: list[str] = []
    if weak:
        chars = "、".join(c["char"] for c in weak[:8])
        suggestions.append(f"这些字只点读过一次，下次共读时可以再陪孩子认一认：{chars}。")
    if once_pages:
        suggestions.append(
            f"有 {total_once} 页只读过一遍，睡前挑一页再翻回去，孩子会记得更牢。")
    if solid:
        chars = "、".join(c["char"] for c in solid[:8])
        suggestions.append(f"这几个字孩子反复点读，已经比较熟了：{chars}。")
    if not suggestions:
        suggestions.append("阅读轨迹还很短，继续陪伴就好，不用急着复习。")

    return {
        "weak_chars": weak[:REVIEW_CHAR_LIMIT],
        "solid_chars": solid[:REVIEW_CHAR_LIMIT],
        "once_pages": once_pages,
        "revisit_pages": revisit_pages,
        "suggestions": suggestions,
    }


def build_report(session_id: str = "default", since: float | None = None,
                 now: float | None = None) -> dict:
    now = time.time() if now is None else now
    books = _read_books(since)

    turns = dialogue.recent(session_id, 1000)
    if since is not None:
        turns = [t for t in turns if float(t.get("ts") or 0) >= since]
    qa_turns = [t for t in turns if t.get("kind") == "qa" and t.get("query")]
    page_turns = [t for t in turns if t.get("kind") == "page"]
    qa_samples = [{
        "query": str(t.get("query") or ""),
        "answer": str(t.get("answer") or ""),
        "ts": float(t.get("ts") or 0),
    } for t in qa_turns[-QA_SAMPLE_LIMIT:]]

    # 伴读小贴士：搭故事 LLM 产出、随翻页轮落盘；按文案去重，保留最近若干条。
    tips: list[dict] = []
    seen_tip: set[str] = set()
    for t in page_turns:
        tip = str(t.get("parent_tip") or "").strip()
        if tip and tip not in seen_tip:
            seen_tip.add(tip)
            tips.append({"tip": tip, "page_id": str(t.get("page_id") or ""),
                         "ts": float(t.get("ts") or 0)})
    tips = tips[-TIP_SAMPLE_LIMIT:]

    words = vocab.words()
    if since is not None:
        words = [w for w in words if float(w.get("last_seen") or 0) >= since]

    review = _build_review(books, words)

    total_pages = sum(b["page_count"] for b in books)
    firsts = [b["first_seen"] for b in books if b["first_seen"]]
    lasts = [b["last_seen"] for b in books if b["last_seen"]]
    span_s = (max(lasts) - min(firsts)) if firsts and lasts else 0.0
    span_s = max(0.0, span_s)

    return {
        "generated_at": now,
        "generated_at_str": _ts_str(now),
        "session_id": session_id,
        "window": {"since": since, "since_str": _ts_str(since)} if since else None,
        "totals": {
            "books": len(books),
            "pages": total_pages,
            "qa": len(qa_turns),
            "page_turns": len(page_turns),
            "words": len(words),
            "duration_s": round(span_s, 1),
            "duration_min": round(span_s / 60.0, 1),
        },
        "books": books,
        "qa_samples": qa_samples,
        "tips": tips,
        "vocab": [{
            "char": w.get("char"), "pinyin": w.get("pinyin") or "",
            "count": int(w.get("count") or 0),
            "last_seen": float(w.get("last_seen") or 0),
        } for w in words],
        "review": review,
    }


def render_markdown(report: dict) -> str:
    t = report["totals"]
    lines: list[str] = []
    lines.append("# PointAtlas 阅读报告")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_at_str']}")
    lines.append(f"- 会话：`{report['session_id']}`")
    if report.get("window"):
        lines.append(f"- 统计窗口：{report['window']['since_str']} 之后")
    lines.append("")
    lines.append("## 概览")
    lines.append("")
    lines.append(f"- 读过 **{t['books']}** 本书，共 **{t['pages']}** 页")
    lines.append(f"- 孩子提问 **{t['qa']}** 次")
    lines.append(f"- 识字卡点读 **{t['words']}** 个汉字")
    lines.append(f"- 阅读时长约 **{t['duration_min']}** 分钟（首末页时间跨度估算）")
    lines.append("")

    lines.append("## 读过的书与页")
    lines.append("")
    if not report["books"]:
        lines.append("_本次窗口内没有阅读轨迹。_")
        lines.append("")
    for b in report["books"]:
        title = b["title"] or b["book_id"]
        lines.append(f"### 《{title}》 · {b['page_count']} 页")
        if b["characters"]:
            lines.append(f"- 角色：{'、'.join(b['characters'])}")
        lines.append(f"- 阅读时间：{_ts_str(b['first_seen'])} → {_ts_str(b['last_seen'])}")
        lines.append("")
        lines.append("| 页序 | 摘要 | 最近阅读 |")
        lines.append("|---|---|---|")
        for p in b["pages"]:
            summary = (p["summary"] or "—").replace("|", "／").replace("\n", " ")
            lines.append(f"| {p['index']} | {summary} | {_ts_str(p['last_seen'])} |")
        lines.append("")

    lines.append("## 孩子的提问")
    lines.append("")
    if not report["qa_samples"]:
        lines.append("_本次窗口内没有问答记录。_")
        lines.append("")
    else:
        for i, q in enumerate(report["qa_samples"], 1):
            ans = (q["answer"] or "—").replace("\n", " ")
            lines.append(f"{i}. **问：** {q['query']}")
            lines.append(f"   **答：** {ans}")
        lines.append("")

    lines.append("## 伴读小贴士")
    lines.append("")
    if not report.get("tips"):
        lines.append("_本次窗口内没有伴读小贴士。_")
        lines.append("")
    else:
        lines.append("给家长的共读引导（按最近阅读顺序，AI 生成，仅供参考）：")
        lines.append("")
        for i, tip in enumerate(report["tips"], 1):
            text = tip["tip"].replace("\n", " ")
            lines.append(f"{i}. {text}")
        lines.append("")

    lines.append("## 生词本")
    lines.append("")
    if not report["vocab"]:
        lines.append("_还没有点读过的汉字。_")
        lines.append("")
    else:
        lines.append("| 汉字 | 拼音 | 点读次数 |")
        lines.append("|---|---|---|")
        for w in report["vocab"]:
            lines.append(f"| {w['char']} | {w['pinyin'] or '—'} | {w['count']} |")
        lines.append("")

    lines.append("## 回顾与查漏补缺")
    lines.append("")
    review = report.get("review") or {}

    def _page_table(items: list[dict]):
        lines.append("| 书 | 页序 | 摘要 |")
        lines.append("|---|---|---|")
        for p in items:
            summary = (p.get("summary") or "—").replace("|", "／").replace("\n", " ")
            book = (p.get("book") or "—").replace("|", "／")
            lines.append(f"| {book} | {p.get('index', 0)} | {summary} |")
        lines.append("")

    weak = review.get("weak_chars") or []
    solid = review.get("solid_chars") or []
    once = review.get("once_pages") or []
    revisit = review.get("revisit_pages") or []
    if not (weak or solid or once or revisit):
        lines.append("_本次窗口内还没有可回顾的轨迹。_")
        lines.append("")
    if weak:
        lines.append("**只点读过一次的字**（下次共读可再陪孩子认一认）：")
        lines.append("")
        lines.append("| 汉字 | 拼音 | 点读次数 |")
        lines.append("|---|---|---|")
        for c in weak:
            lines.append(f"| {c['char']} | {c['pinyin'] or '—'} | {c['count']} |")
        lines.append("")
    if solid:
        chars = "、".join(f"{c['char']}（{c['count']}次）" for c in solid)
        lines.append(f"**反复练过的字**：{chars}")
        lines.append("")
    if once:
        lines.append("**只读过一遍的页**（睡前可挑一页再翻回去）：")
        lines.append("")
        _page_table(once)
    if revisit:
        lines.append("**翻回去重读过的页**：")
        lines.append("")
        _page_table(revisit)
    if review.get("suggestions"):
        lines.append("**给家长的建议**（仅供参考，不给孩子设关卡或积分）：")
        lines.append("")
        for i, s in enumerate(review["suggestions"], 1):
            lines.append(f"{i}. {s}")
        lines.append("")

    lines.append("## 统计口径与局限")
    lines.append("")
    lines.append("- 页数来自每本书的阅读轨迹（BookMemory），最多保留最近 "
                 f"{book_memory.BOOK_MEMORY_MAX_PAGES} 页；翻回旧页只更新阅读时间，不重复计页。")
    lines.append(f"- 问答次数来自会话历史，最多保留最近 {dialogue.MAX_TURNS} 轮；"
                 "超出后早期问答不再计入。")
    lines.append("- 阅读时长为轨迹首末页时间跨度的估算，含中途停顿，非纯朗读时长。")
    lines.append("- 生词本收录识字卡上点读过的汉字，按字去重并累计点读次数。")
    lines.append("- 回顾分档：点读 ≤1 次记为「只点过一次」、≥3 次记为「反复练过」；"
                 "页的最近阅读比首次晚超过 "
                 f"{REVISIT_EPS_S:.0f} 秒记为「翻回去重读过」，否则记为「只读过一遍」。"
                 f"弱字/熟字各最多列 {REVIEW_CHAR_LIMIT} 个，只读/重读页各最多列 "
                 f"{REVIEW_PAGE_LIMIT} 页；仅为共读参考，不含任何评分或排名。")
    lines.append("- 伴读小贴士随翻页记录，最多保留最近 "
                 f"{TIP_SAMPLE_LIMIT} 条（去重后）；翻回旧页命中缓存时不重复记录。")
    lines.append("")
    lines.append("> 本报告由本地阅读轨迹自动汇总；其中故事摘要与伴读小贴士为 AI 生成，仅供亲子阅读辅助。")
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict, out_dir: str | Path | None = None) -> dict:
    out = Path(out_dir) if out_dir else REPORTS_DIR
    out.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.fromtimestamp(report['generated_at']):%Y%m%d_%H%M%S}"
    json_path = out / f"reading_report_{stamp}.json"
    md_path = out / f"reading_report_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return {"json": str(json_path), "md": str(md_path)}


def generate(session_id: str = "default", since: float | None = None,
             out_dir: str | Path | None = None) -> dict:
    report = build_report(session_id=session_id, since=since)
    paths = write_report(report, out_dir)
    return {"report": report, **paths}