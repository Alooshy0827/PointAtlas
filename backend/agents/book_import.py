"""C02：整本 PDF 导入——固定页序、逐页图、原文全文与坐标。

设计要点
--------
- 页身份不依赖 dHash：`page_id = sha256(book 输入摘要 + PDF 页序 + 渲染配置
  + 页图摘要)[:16]`。同一张空白页、近似版式、跨书相同插图不会互相覆盖；
  相机 dHash 仍用于拍照重复页的辅助匹配，但不是 PDF 页主键。
- 正文全文 `source_text_full` 与短上下文 `text` 分开：导入不截断，故事/问答
  的 prompt 仍只用摘要，避免旧版 40 字/6 行/200 字规则把原文丢掉。
- PDF 文字层优先；纯图页/文字层缺失时可调用 OCR 补全文（可关）。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from pathlib import Path

from backend.config import (BOOK_IMPORT_OCR_ALL, BOOK_PDF_DPI,
                            BOOK_SCHEMA_VERSION)
from backend import book_store

RENDER_SIG = f"pymupdf-dpi{BOOK_PDF_DPI}-rgb"
_COVER_WORDS = ("版权", "copyright", "isbn", "出版", "出版社")
_CJK = re.compile(r"[\u3400-\u9fff]")
# 官方 PDF 每页带同一句中文水印；它不是正文，不能计入语言判定/全文覆盖。
# OCR 会把水印切成“勿外”“仅供第”“智伴”等碎片，因此既按整行也按子串清理。
_WATERMARK_MARKERS = (
    "仅供第二届北京市大学生", "仅供第", "纸书智伴", "纸书", "智伴",
    "赛题参赛使用", "赛题", "请勿外传", "勿外传", "勿外",
    "第二届北京市大学生", "二届北京市大", "北京市大", "届北京市",
    "人工智能”创新大赛", "人工智能\"创新大赛", "人工智能+",
    "创新大赛",
)
_WATERMARK_RE = re.compile("|".join(re.escape(m) for m in _WATERMARK_MARKERS))
# 正文之后的教学/编排栏目：朗读与问答都不该把它们当故事读。
_SECTION_MARKERS = (
    "汉字源流", "阅读指导", "写给家长", "亲子阅读", "阅读建议",
    "学习单", "课后活动", "导读", "教师用书",
    "reading guide", "notes for parents", "activity",
)
_PAGE_NO_RE = re.compile(r"^(?:第\s*)?\d{1,3}\s*页?$|^p(?:age)?\s*\d{1,3}$", re.I)


def _meaningful_len(text: str) -> int:
    """可读字符数（汉字/字母/数字）；标点、水印碎片不算正文。"""
    return len(re.findall(r"[0-9A-Za-z\u3400-\u9fff]", str(text or "")))


def _clean_text(text: str) -> str:
    lines = []
    for raw in str(text or "").splitlines():
        line = _WATERMARK_RE.sub("", raw).strip()
        if not line:
            continue
        # 纯水印碎片（如只剩“勿外”“仅供第”）直接丢。
        if any(m in line for m in _WATERMARK_MARKERS):
            continue
        if _PAGE_NO_RE.match(line):
            continue
        # 纯标点/OCR 噪声（”，，、“”）不是正文。
        if _meaningful_len(line) == 0:
            continue
        # 2 字以内且中英混排的短行基本是 OCR 把水印/图标读成了字。
        if len(line) <= 2 and re.search(r"[A-Za-z]", line) and _CJK.search(line):
            continue
        lines.append(line)
    return "\n".join(lines)


def _story_text(text: str) -> str:
    """截掉“汉字源流/阅读指导”等教学栏目，返回可朗读的正文。"""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    kept = []
    for line in lines:
        low = line.lower()
        if any(m.lower() in low for m in _SECTION_MARKERS):
            break
        kept.append(line)
    story = "\n".join(kept).strip()
    # 极短页（封面/版权/单字页）保留清理后的全文，避免误裁成空页；
    # 但如果全文本身只是 OCR 噪声，就返回空，交给场景/书名兜底。
    if len(story) >= 8 or _meaningful_len(story) >= 4:
        return story
    return story if _meaningful_len(story) >= 2 else ""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stable_page_id(book_id: str, page_no: int, image_sha: str) -> str:
    raw = f"{book_id}|{page_no}|{RENDER_SIG}|{image_sha}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def detect_language(text: str) -> str:
    text = text or ""
    if not text.strip():
        return "zh"
    cjk = len(_CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "zh" if cjk >= latin * 0.3 else "en"


def _page_text(page) -> tuple[str, list[dict]]:
    """完整文字层 + 归一化坐标（text_spans，供视频文字检索）。"""
    lines: list[str] = []
    spans: list[dict] = []
    width = float(page.rect.width) or 1.0
    height = float(page.rect.height) or 1.0
    try:
        data = page.get_text("dict")
    except Exception:
        return "", []
    aux = False
    aux_y = None
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            chunks = []
            line_spans = []
            line_y = 1.0
            for span in line.get("spans", []):
                txt = str(span.get("text") or "")
                if not txt:
                    continue
                chunks.append(txt)
                x0, y0, x1, y1 = span.get("bbox") or (0, 0, 0, 0)
                line_y = min(line_y, y0)
                line_spans.append({
                    "text": txt.strip(),
                    "bbox": [round(x0 / width, 5), round(y0 / height, 5),
                             round((x1 - x0) / width, 5),
                             round((y1 - y0) / height, 5)],
                })
            line_text = "".join(chunks).strip()
            if any(m in line_text for m in _SECTION_MARKERS):
                aux = True
                if aux_y is None:
                    aux_y = line_y
            if line_text:
                lines.append(line_text)
            for s in line_spans:
                if aux:
                    s["aux"] = True
                spans.append(s)
    # 词级框：文字检索/高亮需要“指定字/单词”的紧框，行框会把整行都框住。
    # 中文 PDF 的 words 往往仍是整行，英文 PDF 则是单词；两者都保留，检索时
    # 优先选面积更小的命中框。落在“阅读指导/汉字源流”区域的词同样标 aux。
    try:
        words = page.get_text("words") or []
        for item in words[:800]:
            if len(item) < 5:
                continue
            x0, y0, x1, y1 = item[:4]
            word = str(item[4] or "").strip()
            if not word:
                continue
            s = {
                "text": word,
                "bbox": [round(x0 / width, 5), round(y0 / height, 5),
                         round((x1 - x0) / width, 5),
                         round((y1 - y0) / height, 5)],
                "source": "pdf_word",
            }
            if aux_y is not None and y0 >= aux_y - 1:
                s["aux"] = True
            spans.append(s)
    except Exception:
        pass
    # 同一文字/框可能同时出现在行与词里，去重但保留更紧的词框。
    uniq = {}
    for s in spans:
        key = (s.get("text"), tuple(s.get("bbox") or []))
        uniq[key] = s
    return "\n".join(lines), list(uniq.values())


def _click_targets(page) -> list[dict]:
    """PDF 自带的链接/注释框 → 可点击目标。

    官方说明 PDF 含可点击元素标注；不同制作工具可能用 Link、Text/Highlight
    注释或只把标注画进图里。这里把能读到的标准标注全部保留，读不到时由
    VLM objects/OCR 文字框兜底，不假装存在。
    """
    width = float(page.rect.width) or 1.0
    height = float(page.rect.height) or 1.0
    out = []
    for annot in page.annots() or []:
        try:
            rect = annot.rect
            info = annot.info or {}
            label = str(info.get("content") or info.get("title") or "").strip()
            if not label:
                label = str(getattr(annot, "type", ("", ""))[1] or "annotation")
            out.append({
                "label": label,
                "bbox": [round(rect.x0 / width, 5), round(rect.y0 / height, 5),
                         round((rect.x1 - rect.x0) / width, 5),
                         round((rect.y1 - rect.y0) / height, 5)],
                "kind": "annotation",
            })
        except Exception:
            continue
    for link in page.get_links() or []:
        try:
            rect = link.get("from")
            if rect is None:
                continue
            label = str(link.get("uri") or link.get("file")
                        or link.get("page") or "link")
            out.append({
                "label": label,
                "bbox": [round(rect.x0 / width, 5), round(rect.y0 / height, 5),
                         round((rect.x1 - rect.x0) / width, 5),
                         round((rect.y1 - rect.y0) / height, 5)],
                "kind": "link",
            })
        except Exception:
            continue
    return out


def _page_label(text: str, page_no: int) -> str:
    for line in reversed(str(text or "").splitlines()):
        line = line.strip()
        if _PAGE_NO_RE.match(line):
            return line
    return str(page_no)


def _classify(page_no: int, text: str) -> str:
    low = (text or "").lower()
    if page_no == 0:
        return "cover"
    if any(w in low for w in _COVER_WORDS) and len(text.strip()) < 200:
        return "copyright"
    if not text.strip():
        return "wordless"
    return "body"


def import_pdf(pdf_path: str | Path, *, book_id: str | None = None,
               language: str = "auto", title: str = "",
               ocr_fallback: bool | None = None) -> dict:
    """把一份 PDF 导入为 BookManifest；失败抛异常，不创建假成功的书。"""
    pdf = Path(pdf_path)
    if not pdf.is_file():
        raise FileNotFoundError(f"PDF 不存在：{pdf}")
    try:
        import pymupdf
    except ImportError as exc:                     # pragma: no cover
        raise RuntimeError(
            "缺少 PDF 渲染依赖 pymupdf；请安装 pymupdf 后重试") from exc

    input_sha = _sha256_file(pdf)
    bid = book_id or hashlib.sha256(input_sha.encode()).hexdigest()[:12]
    root = book_store.book_dir(bid)
    pages_dir = root / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    # 原始输入不可变：复制一份进书目录，后续只读。
    source_copy = root / f"source{pdf.suffix.lower()}"
    if not source_copy.exists() or _sha256_file(source_copy) != input_sha:
        shutil.copy2(pdf, source_copy)

    if ocr_fallback is None:
        ocr_fallback = os.getenv("BOOK_IMPORT_OCR", "1") not in (
            "0", "false", "off", "no")

    with pymupdf.open(str(source_copy)) as doc:
        if doc.page_count <= 0:
            raise ValueError("PDF 没有可渲染页面")
        raw_pages = []
        for i in range(doc.page_count):
            page = doc[i]
            pix = page.get_pixmap(dpi=BOOK_PDF_DPI, colorspace=pymupdf.csRGB,
                                  alpha=False)
            data = pix.tobytes("png")
            image_sha = _sha256_bytes(data)
            page_id = stable_page_id(bid, i + 1, image_sha)
            image_path = pages_dir / f"{i + 1:03d}_{page_id}.png"
            if not image_path.exists():
                image_path.write_bytes(data)
            text_full, spans = _page_text(page)
            text_full = _clean_text(text_full)
            spans = [s for s in spans if _clean_text(s.get("text", ""))]
            text_source = "pdf" if _meaningful_len(text_full) else "none"
            # 英文官方 PDF 只有图片 + 中文水印；中文 PDF 的插图对白（如
            # “我又不是故意的”）也不在文字层。默认每页 OCR 一次，与文字层
            # 合并；只有文字层已经够用时才按 OCR_ALL=0 退回“缺字才 OCR”。
            need_ocr = (ocr_fallback
                        and (BOOK_IMPORT_OCR_ALL
                             or _meaningful_len(_story_text(text_full)) < 12))
            ocr_story = ""
            if need_ocr:
                try:
                    from backend.agents import ocr_enhance, ocr_text
                    if ocr_text.available():
                        rows = ocr_enhance.lines(str(image_path))
                        ocr_text_full = _clean_text("\n".join(
                            str(r.get("text") or "").strip()
                            for r in rows if r.get("text")))
                        ocr_story = _ocr_story(rows)
                        ocr_spans = _ocr_spans(rows, pix.width, pix.height)
                        pdf_meaning = _meaningful_len(text_full)
                        if (pdf_meaning < 12
                                and _meaningful_len(ocr_text_full) > pdf_meaning):
                            text_full = ocr_text_full
                            text_source = "ocr"
                            spans = ocr_spans
                        elif _meaningful_len(ocr_text_full) >= 4:
                            merged = _merge_text(text_full, ocr_text_full)
                            if _meaningful_len(merged) > pdf_meaning + 1:
                                text_full = merged
                                text_source = ("pdf+ocr" if pdf_meaning
                                               else "ocr")
                                spans = _dedupe_spans(spans + ocr_spans)
                except Exception as exc:
                    print(f"[BookImport] 第 {i + 1} 页 OCR 补全文失败：{exc}")
            story_text = _story_text(text_full)
            # 文字层的故事正文可能停在“汉字源流”前，而 OCR 补出的插图对白
            # 在合并文本里排在后面；单独把 OCR 正文并回 story_text。
            if ocr_story and _meaningful_len(ocr_story) >= 2:
                story_text = _merge_text(story_text, ocr_story)
            if _meaningful_len(story_text) < 2:
                story_text = ""
            kind = _classify(i, story_text)
            raw_pages.append({
                "page_id": page_id,
                "pdf_page_number": i + 1,
                "printed_page_label": _page_label(text_full, i + 1),
                "page_kind": kind,
                "image_path": str(image_path),
                "image_sha256": image_sha,
                "width": pix.width,
                "height": pix.height,
                "source_text_full": text_full,
                "story_text": story_text,
                "narration_text": story_text or "",
                "text_spans": spans,
                "click_targets": _click_targets(page),
                "text_source": text_source,
                "text_word_count": len(re.findall(r"\w+", story_text)),
            })
        full_text = "\n".join(p["source_text_full"] for p in raw_pages)
        stem = pdf.stem.lower()
        hint = ""
        if "英文" in stem or "english" in stem:
            hint = "en"
        elif "中文" in stem or "chinese" in stem:
            hint = "zh"
        lang = language if language in ("zh", "en") else detect_language(full_text)
        # 英文书的文字层常常只有中文水印；正文靠 OCR。全文太少时用书名提示，
        # 避免把英文书误判成中文（官方英文 PDF 实测文字层为空/水印）。
        if len(re.findall(r"[A-Za-z]", full_text)) < 20 and hint:
            lang = hint

    if not title:
        title = pdf.stem
    body_pages = [p for p in raw_pages if p["page_kind"] == "body"]
    manifest = {
        "schema_version": BOOK_SCHEMA_VERSION,
        "book_id": bid,
        "title": title,
        "source_language": lang,
        "input_sha256": input_sha,
        "source_pdf": str(source_copy),
        "render_sig": RENDER_SIG,
        "page_count": len(raw_pages),
        "body_page_count": len(body_pages),
        "pages": raw_pages,
        "created": time.time(),
    }
    book_store.save_manifest(manifest)
    # 旁路索引：JSON 仍是主链路，DB 失败不影响导入。
    try:
        from backend import book_db
        if book_db.available():
            book_db.upsert_manifest(manifest)
    except Exception as exc:                         # noqa: BLE001
        print(f"[BookImport] 数据库索引跳过：{exc}")
    print(f"[BookImport] {bid} 《{title}》{len(raw_pages)} 页（正文 "
          f"{len(body_pages)}），语言 {lang}")
    return manifest


def _ocr_story(rows: list[dict]) -> str:
    """OCR 行里的正文（到教学栏目为止），用于补文字层漏掉的插图对白。"""
    lines = []
    for r in rows:
        text = _clean_text(str(r.get("text") or "")).strip()
        if not text:
            continue
        if any(m in text for m in _SECTION_MARKERS):
            break
        lines.append(text)
    return "\n".join(lines)


def _ocr_spans(rows: list[dict], width: int, height: int) -> list[dict]:
    """OCR 行框 → 归一化 spans；教学栏目后的行标 aux，供检索过滤。"""
    out = []
    aux = False
    for r in rows:
        text = _clean_text(str(r.get("text") or "")).strip()
        box = r.get("box")
        if not text or not box:
            continue
        if any(m in text for m in _SECTION_MARKERS):
            aux = True
        out.append({
            "text": text,
            "bbox": _norm_box(box, width, height),
            "source": "ocr",
            **({"aux": True} if aux else {}),
        })
    return out


def _merge_text(base: str, extra: str) -> str:
    """把 OCR 新增行并到文字层后面；已出现的行不重复。"""
    seen = {re.sub(r"\s+", "", ln).lower()
            for ln in str(base or "").splitlines() if ln.strip()}
    out = [ln for ln in str(base or "").splitlines() if ln.strip()]
    for ln in str(extra or "").splitlines():
        key = re.sub(r"\s+", "", ln).lower()
        if key and key not in seen:
            seen.add(key)
            out.append(ln.strip())
    return "\n".join(out)


def _dedupe_spans(spans: list[dict]) -> list[dict]:
    uniq = {}
    for s in spans:
        key = (_clean_text(str(s.get("text") or "")),
               tuple(s.get("bbox") or []))
        if key[0] and key[1]:
            uniq[key] = s
    return list(uniq.values())


def _norm_box(box, w: int, h: int) -> list[float]:
    try:
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
    except Exception:
        return [0.0, 0.0, 0.0, 0.0]
    x0, x1 = min(xs) / max(1, w), max(xs) / max(1, w)
    y0, y1 = min(ys) / max(1, h), max(ys) / max(1, h)
    return [round(x0, 5), round(y0, 5), round(x1 - x0, 5), round(y1 - y0, 5)]


def coverage(manifest: dict) -> dict:
    """正文页覆盖检查：返回缺失页/总页数，供任务与成片验收。"""
    body = [p for p in manifest.get("pages", [])
            if p.get("page_kind") == "body"]
    return {"body_pages": len(body),
            "all_pages": len(manifest.get("pages", [])),
            "body_page_ids": [p["page_id"] for p in body]}
