"""页面多 Agent 协同：Vision → Text(OCR) → Memory → Story → Safety → Continuity。

每个 Agent 只负责一件事，之间只传 dict；BookMemory 是共享黑板：
- VisionAgent   ：看整页，产出结构化 JSON；
- TextAgent     ：VLM 没取到文字时用 OCR 补（纯图页不跑，省 0.6 s）；
- MemoryAgent   ：确定这本书、召回前文、最后写入阅读轨迹；
- StoryAgent    ：带着前文写这一页；
- SafetyAgent   ：规则 + LLM 复核，不安全就重写/兜底；
- ContinuityAgent：只修人名/关系/场景跳变，不重写全文。

pipeline 会记录每一步的 agent / action / 耗时，随 /api/page 返回，
前端和现场演示都能直接看到“谁做了什么”，而不是一个黑盒函数。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field

from backend.config import CHILD_AGE, CONTINUITY_ENABLED, GUIDE_V2
from backend.agents import (book_kb, book_memory, characters as char_extract,
                            content_safety, continuity, vlm_story)


@dataclass
class Step:
    agent: str
    action: str
    ms: float = 0.0
    note: str = ""


@dataclass
class PageResult:
    text: str = ""
    scene: str = ""
    characters: list = field(default_factory=list)
    objects: list = field(default_factory=list)
    action: str = ""
    emotion: str = ""
    story: str = ""
    parent_tip: str = ""        # 给家长的伴读小贴士（搭故事 LLM 产出，过安全规则）
    open_question: str = ""     # 读后开放小问题（讲述结束后轻声问一句，非游戏化）
    safety: dict = field(default_factory=dict)
    blocked: bool = False
    degraded: bool = False
    book_id: str = ""
    book_title: str = ""
    page_index: int = 0
    prev_page_id: str = ""
    summary: str = ""
    book_context: str = ""
    kb_hits: list = field(default_factory=list)
    continuity: dict = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)
    # C02：全文与坐标独立于短上下文 text，不因 prompt 需要而截断。
    source_text_full: str = ""
    text_spans: list = field(default_factory=list)

    def trace(self) -> list[dict]:
        return [asdict(s) for s in self.steps]


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000.0, 1)


def _text_anchors(rows: list[dict], image_path: str) -> list[dict]:
    """VLM 没标出插画物体时（纯文字页/计算机书），用 OCR 行框兜底做指读锚点。

    bbox 归一化到 0~1，与 VLM objects 同坐标系；kind="text" 让指物朗读直接读
    这一行（而不是"这是X。desc"）。复用已跑过的 OCR 行，零额外识别开销。
    """
    from PIL import Image
    try:
        with Image.open(image_path) as im:
            w, h = im.size
    except Exception:
        return []
    if not w or not h:
        return []
    anchors: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        text = str(r.get("text") or "").strip()
        box = r.get("box")
        if not text or not box or len(box) < 4 or text in seen:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1 = min(xs) / w, max(xs) / w
        y0, y1 = min(ys) / h, max(ys) / h
        bw, bh = x1 - x0, y1 - y0
        if bw <= 0 or bh <= 0:
            continue
        seen.add(text)
        anchors.append({"name": text, "desc": text, "kind": "text",
                        "bbox": [round(x0, 4), round(y0, 4),
                                 round(bw, 4), round(bh, 4)]})
    return anchors


def _text_spans(rows: list[dict], image_path: str) -> list[dict]:
    """OCR 行框 → 归一化 text_spans（全文坐标，供最终视频文字检索）。"""
    from PIL import Image
    try:
        with Image.open(image_path) as im:
            w, h = im.size
    except Exception:
        return []
    if not w or not h:
        return []
    out = []
    for r in rows:
        txt = str(r.get("text") or "").strip()
        box = r.get("box")
        if not txt or not box or len(box) < 4:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1 = min(xs) / w, max(xs) / w
        y0, y1 = min(ys) / h, max(ys) / h
        out.append({"text": txt,
                    "bbox": [round(x0, 5), round(y0, 5),
                             round(x1 - x0, 5), round(y1 - y0, 5)],
                    "source": "ocr"})
    return out


def _dedupe_vlm_objects(objects: list[dict]) -> list[dict]:
    """合并 VLM 重复锚点：同一 name+desc 被模型重复列多次时只保留一份。

    现场实测（2026-11-16，英文书第 2 页）：VLM 把同一个"故事书 / 孩子们"
    沿 x 轴复制 4 份，几乎铺满整页；投影端四分之一页兜底再放大一次，结果
    "点哪里都是同一个东西"。重复框通常围绕真实主体铺开，保留离页面中心
    最近的一份，既去掉重复又不丢掉真锚点。
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    order: list[tuple[str, str]] = []
    for obj in objects or []:
        if not isinstance(obj, dict):
            continue
        name = str(obj.get("name") or "").strip()
        if not name:
            continue
        key = (name.lower(), str(obj.get("desc") or "").strip())
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(obj)

    def _center_dist(o: dict) -> float:
        b = o.get("bbox") or []
        if len(b) != 4:
            return 9.9
        return abs((float(b[0]) + float(b[2]) / 2) - 0.5) + \
            abs((float(b[1]) + float(b[3]) / 2) - 0.5)

    out: list[dict] = []
    for key in order:
        items = groups[key]
        if len(items) > 1:
            print(f"[anchor] 合并重复锚点：{key[0]} ×{len(items)} → 保留 1 个")
        out.append(min(items, key=_center_dist))
    return out


class PagePipeline:
    """一次翻页的完整多 Agent 协同。"""

    async def run(self, corrected_path: str, page_id: str,
                  book_id: str = "") -> PageResult:
        steps: list[Step] = []

        # 0. OCR 与 VLM 互不依赖（OCR 只用于大框文字过滤/正文/文字锚点），
        # 并行跑；旧实现先等 OCR 再跑视觉，每页白等约 1.3 s。
        ocr_rows: list[dict] = []
        ocr_note = "OCR 未安装"
        ocr_ms = 0.0
        ocr_task: asyncio.Task | None = None
        try:
            from backend.agents import ocr_text
            if ocr_text.available():
                def _ocr_job():
                    t = time.perf_counter()
                    rows = ocr_text.lines(corrected_path)
                    return rows, _ms(t)
                ocr_task = asyncio.create_task(asyncio.to_thread(_ocr_job))
            else:
                ocr_note = "OCR 未安装"
        except Exception as exc:
            ocr_note = f"OCR 失败：{str(exc)[:40]}"

        # 1. VisionAgent：整页理解（不等 OCR；先传空行，避免过滤阶段再跑一次 OCR）
        t0 = time.perf_counter()
        try:
            vlm = await vlm_story.vlm_understand_page(
                corrected_path, ocr_rows=[])
            note = f"{len(vlm.get('objects') or [])} 个物体"
        except Exception as exc:
            # 赛场断网 / Ollama 没起 / 没配 Key：不能让整页识别直接 500。
            # 保底档案继续走 OCR、安全层与后台 TTS，现场仍是「静态书页 + 配音」。
            vlm = {"text": "", "scene": "这一页画面暂时没能看清",
                   "characters": [], "objects": [], "action": "",
                   "emotion": "", "degraded": True}
            note = f"VisionAgent 降级：{type(exc).__name__} {str(exc)[:60]}"
        steps.append(Step("VisionAgent", "理解整页", _ms(t0), note))

        # OCR 结果收口：通常视觉还在跑时就已经算完；拿到后补一次物体过滤
        # （大框压在大段文字上的会被丢掉）。
        if ocr_task is not None:
            try:
                ocr_rows, ocr_ms = await ocr_task
                from backend.agents import watermark
                before = len(ocr_rows)
                ocr_rows = watermark.filter_rows(ocr_rows)
                dropped = before - len(ocr_rows)
                ocr_note = f"OCR {len(ocr_rows)} 行（与视觉并行"
                if dropped:
                    ocr_note += f"；过滤水印 {dropped} 行"
                ocr_note += "）"
                if vlm.get("objects"):
                    vlm["objects"] = vlm_story._filter_objects(
                        vlm["objects"], corrected_path, ocr_rows)
            except Exception as exc:
                ocr_note = f"OCR 失败：{str(exc)[:40]}"

        from backend.agents import watermark
        text = watermark.clean_text(str(vlm.get("text") or ""))
        scene = watermark.clean_text(str(vlm.get("scene") or ""))
        vlm["text"] = text
        vlm["scene"] = scene

        # 1.5 角色清理 + 兜底（真机实测暴露的两个缺口）
        #   a) VLM 会把物品写进 characters。实测同页返回
        #      [小满, 花花, 积木城堡]，投影端于是把整座城堡点亮成"角色"，
        #      分角色配音也把它当人。先按"名字含物体词且无生命线索"剔除。
        #   b) VLM 也常在 objects 里认出人物、却把 characters 留成空数组
        #      （实测 objects 有「小满/穿红色衣服的小女孩」，characters 为 []），
        #      这时用生命线索打分从 objects 反推。
        raw_chars = list(vlm.get("characters") or [])
        clean = char_extract.sanitize(raw_chars)
        if len(clean) < len(raw_chars):
            kept = {str(c.get("name") or "") for c in clean}
            dropped = [str(c.get("name") or c) if isinstance(c, dict) else str(c)
                       for c in raw_chars]
            dropped = [n for n in dropped if n and n not in kept]
            if dropped:
                print(f"[Vision] 剔除误判为角色的物品：{'、'.join(dropped)}")
        if not clean:
            clean = char_extract.from_objects(
                vlm.get("objects") or [], text=text)
            if clean:
                print(f"[Vision] 从 objects 补出 {len(clean)} 个角色："
                      f"{'、'.join(c['name'] for c in clean)}")
        vlm["characters"] = clean

        # 2. TextAgent：复用第 0 步 OCR，不再重复识别
        note = ocr_note
        source_text_full = text
        text_spans: list[dict] = []
        if ocr_rows:
            # 全文与坐标：不截断（旧版 6 行/200 字规则会把正文丢掉）。
            ocr_full = "\n".join(
                str(r.get("text") or "").strip()
                for r in ocr_rows if r.get("text")).strip()
            text_spans = _text_spans(ocr_rows, str(corrected_path))
            if ocr_full:
                source_text_full = ocr_full
            ocr_value = "".join(
                str(r.get("text") or "") for r in ocr_rows[:6]).strip()[:200]
            if ocr_value and len(ocr_value) > len(text.strip()) + 4:
                text = ocr_value
                note = f"OCR 取正文 {len(ocr_value)} 字（全文 {len(ocr_full)} 字）"
            elif ocr_value and ocr_value not in text:
                text = f"{text} {ocr_value}".strip()[:200]
                note = f"OCR 补 {len(ocr_value)} 字"
            elif ocr_value:
                note = "OCR 与 VLM 一致"
        # OCR 合并/取正文可能把水印重新带回来；最终正文与全文各清一次。
        text = watermark.clean_text(text)
        source_text_full = watermark.clean_text(source_text_full)
        text_spans = [s for s in text_spans
                      if not watermark.is_watermark(str(s.get("text") or ""))]
        steps.append(Step("TextAgent", "OCR 补正文", ocr_ms, note))

        # 3. MemoryAgent：这本书读到哪了 + 前文脉络
        t0 = time.perf_counter()
        mem = book_memory.resolve(text, page_id, requested=book_id)
        prev_page_id = mem.last_page_id
        book_context = book_memory.context(mem, exclude_page_id=page_id)
        steps.append(Step("MemoryAgent", "召回本书前文", _ms(t0),
                          f"{len(mem.pages)} 页 / {len(mem.characters)} 个固定角色"))

        # 4. 本地书目补背景（不额外调模型）
        kb_ctx = ""
        kb_hits: list[dict] = []
        # 只有"确定是这本书"（book_id 明确来自书库）时才注入书目背景。
        # live 会话不做自动书名匹配：OCR 里的普通单词就可能命中一本无关书
        # （现场英文漫画命中《Boys》），把不相干的作者/简介写进故事提示词。
        if str(getattr(mem, "book_id", "")).startswith("kb:"):
            try:
                kb_ctx = book_kb.get_kb().context_for_prompt(text)
                if kb_ctx:
                    kb_hits = book_kb.get_kb().match_text(text, limit=2)
            except Exception as exc:
                print(f"[Memory] 书目匹配失败：{exc}")

        page_info = {
            "scene": scene,
            "characters": vlm.get("characters") or [],
            "objects": vlm.get("objects") or [],
            "action": vlm.get("action") or "",
            "emotion": vlm.get("emotion") or "",
            "text": text,
        }
        if kb_ctx:
            page_info["本地书库"] = kb_ctx

        # 5. 绘本原文安全：硬红线直接拦，不再让故事 Agent 改编
        book_check = content_safety.check_text(
            f"{text}\n{scene}", stage="book", age=CHILD_AGE)
        if not book_check.safe:
            story = content_safety.safe_fallback("story")
            extras = {"parent_tip": "", "open_question": ""}
            review = {"safe": False, "source": "rules",
                      "reason": book_check.reason,
                      "suggestion": book_check.suggestion,
                      "categories": book_check.categories}
            cont = {"ok": False, "issues": ["原文被安全审查拦截"],
                    "changed": False, "skipped": True}
            steps.append(Step("SafetyAgent", "拦截绘本原文", 0.0,
                              book_check.reason))
            print(f"[Safety] 书页内容被拦截：{book_check.reason}")
        else:
            story, review, extras = await self._safe_story(
                page_info, book_context, steps)
            cont = await self._continuity(
                story, book_context, page_info, steps)
            if cont.get("changed"):
                story = vlm_story.limit_story(
                    str(cont.get("revised") or story))
                review["continuity_revised"] = True

        # 6. MemoryAgent：写入阅读轨迹（被拦截的页不把兜底故事传给下一页）
        t0 = time.perf_counter()
        # 被拦截的页不把原文/故事写进共享记忆，避免下一页的前文
        # 又把不安全内容带回提示词里。
        entry = book_memory.remember(
            mem, page_id,
            text=text if book_check.safe else "",
            story=story if book_check.safe else "",
            characters=vlm.get("characters") or [])
        steps.append(Step("MemoryAgent", "写入阅读轨迹", _ms(t0),
                          f"第 {entry.get('index')} 页"))

        safety = {"book": book_check.to_dict(), "story": review}
        if kb_hits:
            safety["kb"] = kb_hits
        # V2：VLM 物体与 OCR 文字行共同构成触控锚点。漫画分格页即使只识别到
        # 少量物体，其余分格的文字仍可指读；OCR 只在完全没有物体时承担兜底。
        # 合并只进指物锚点列表，不进故事提示词（page_info 仍用 VLM）。
        vlm_objects = _dedupe_vlm_objects(list(vlm.get("objects") or []))
        anchor_objects = list(vlm_objects)
        if GUIDE_V2 and ocr_rows:
            text_anchors = _text_anchors(ocr_rows, str(corrected_path))
            if text_anchors:
                anchor_objects.extend(text_anchors)
                if vlm_objects:
                    steps.append(Step(
                        "TextAgent", "OCR+VLM 锚点合并", 0.0,
                        f"{len(vlm_objects)} 个物体 + {len(text_anchors)} 行文字"))
                else:
                    steps.append(Step("TextAgent", "OCR 文字锚点兜底", 0.0,
                                      f"{len(text_anchors)} 行可指读"))
        return PageResult(
            text=text, scene=scene,
            characters=vlm.get("characters") or [],
            objects=anchor_objects,
            action=vlm.get("action") or "",
            emotion=vlm.get("emotion") or "",
            story=story, safety=safety,
            parent_tip=extras["parent_tip"],
            open_question=extras["open_question"],
            blocked=not book_check.safe,
            degraded=bool(vlm.get("degraded")),
            book_id=mem.book_id, book_title=mem.title,
            page_index=int(entry.get("index") or 0),
            prev_page_id=prev_page_id,
            summary=str(entry.get("summary") or ""),
            book_context=book_context,
            kb_hits=kb_hits, continuity=cont, steps=steps,
            source_text_full=source_text_full, text_spans=text_spans,
        )

    async def _safe_story(self, page_info: dict, book_context: str,
                          steps: list[Step]) -> tuple[str, dict, dict]:
        """StoryAgent + SafetyAgent：写 → 审 → 不安全重写 → 兜底。

        返回 (故事, 审查结论, 搭车字段)。搭车字段（家长小贴士/读后小问题）
        各自过一遍输出安全规则；重写或兜底时一律清空，绝不带出不安全内容。
        """
        empty = {"parent_tip": "", "open_question": ""}
        t0 = time.perf_counter()
        try:
            bundle = await vlm_story.generate_story(
                page_info, book_context=book_context)
            story = bundle["story"]
            extras = {"parent_tip": bundle.get("parent_tip", ""),
                      "open_question": bundle.get("open_question", "")}
        except Exception as exc:
            print(f"[Safety] 故事生成失败：{exc}")
            steps.append(Step("StoryAgent", "写这一页", _ms(t0), f"失败：{exc}"))
            return content_safety.safe_fallback("story"), {
                "safe": False, "source": "error", "reason": str(exc)}, empty

        t_story = _ms(t0)
        t1 = time.perf_counter()
        review = await vlm_story.safety_review(story, age=CHILD_AGE)
        rewritten = False
        if not review.get("safe", False):
            try:
                bundle = await vlm_story.generate_story(
                    page_info, book_context=book_context, strict=True)
                story = bundle["story"]
                rewritten = True
                extras = empty            # 上一版不安全，搭车字段一并丢弃
                review = await vlm_story.safety_review(story, age=CHILD_AGE)
            except Exception as exc:
                print(f"[Safety] 安全重写失败：{exc}")

        if not review.get("safe", False):
            review["fallback"] = True
            print(f"[Safety] 重写仍不安全：{review.get('reason', '')}")
            story = content_safety.safe_fallback("story")
            extras = empty

        extras = self._sanitize_extras(extras)
        story_note = f"{len(story)} 字" + ("（安全重写）" if rewritten else "")
        steps.append(Step("StoryAgent", "写这一页", t_story, story_note))
        steps.append(Step("SafetyAgent", "故事审查", _ms(t1),
                          "安全" if review.get("safe") else "已兜底"))
        return story, review, extras

    @staticmethod
    def _sanitize_extras(extras: dict) -> dict:
        """小贴士/小问题各自过输出安全规则：不安全就丢，安全则脱敏后保留。"""
        out = {}
        for key in ("parent_tip", "open_question"):
            text = str(extras.get(key) or "").strip()
            if not text:
                out[key] = ""
                continue
            check = content_safety.check_text(text, stage="output", age=CHILD_AGE)
            out[key] = content_safety.redact(text) if check.safe else ""
        return out

    async def _continuity(self, story: str, book_context: str,
                          page_info: dict, steps: list[Step]) -> dict:
        """只在前文存在时运行；修订稿仍过规则层，避免绕过安全。"""
        if not CONTINUITY_ENABLED or not book_context.strip():
            return {"ok": True, "issues": [], "changed": False, "skipped": True}

        t0 = time.perf_counter()
        try:
            cont = await continuity.review(story, book_context, page_info)
            note = "前文无冲突"
        except Exception as exc:
            # 模型服务掉线时保留原文，别让页间连贯检查把整页识别带崩
            print(f"[Continuity] 检查不可用：{exc}")
            cont = {"ok": False, "issues": [], "changed": False,
                    "degraded": True}
            note = "检查不可用，保留原文"
        if cont.get("changed"):
            check = content_safety.check_text(
                cont["revised"], stage="output", age=CHILD_AGE)
            if check.safe:
                note = "已修订：" + "；".join(cont.get("issues") or [])[:60]
                # 调用方用返回的 revised 覆盖 story
            else:
                cont = dict(cont, changed=False, revised=story,
                            issues=(cont.get("issues") or []) + ["修订稿命中安全规则"])
                note = "修订稿命中安全规则，保留原故事"
        elif cont.get("degraded"):
            note = "检查不可用，保留原文"
        steps.append(Step("ContinuityAgent", "检查前文连贯", _ms(t0), note))
        return cont
