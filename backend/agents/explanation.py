"""Build a short children's narrative from the selected, attributed passage."""
from __future__ import annotations

import asyncio
from inspect import isawaitable
import re

from ..explore_timing import timed
from ..provenance import attach_source_md5
from .content_safety import is_explore_safe
from .narration_audit import NarrationRejected, answers_followup, audit_narration_llm, specific_followup
from .object_detail import question_search_terms, safe_instrument_pair, unsafe_lookup_text
from .source_match import (
    _context_terms, _detail_terms, _domain, _match_anchors, _post_id, extract_zhihu_question_link, match_perspectives,
    match_source, plan_search, search_steps,
)
from .zhida_narrator import (
    ZhidaInsufficient,
    ZhidaUnavailable,
    _safe_input,
    article_context,
    narrate,
    narrate_followup_qwen,
    narrate_third_party_fallback,
    photo_attribution,
    qwen_followup_available,
    safe_followup_context,
    third_party_fallback_available,
)
from .zhihu_search import search_posts, SearchUnavailable


def _observation(status, text, query=""):
    return {"status": status, "kind": "observation", "text": text, "query": query, "source": None, "narration": "none"}


_ASK_SOURCE = re.compile(r"出处|谁写的|谁说的|哪个帖|哪位答主|谁是作者|来源是|出自哪|原文|哪篇|谁的回答|哪位作者|(?:刚才那段|这段|这句话|这个说法|这个故事|这些知识|你说的)(?:话|故事|知识)?(?:是)?从哪(?:儿|里)?来|^(?:来源|从哪(?:儿|里)?来)[啊呢呀吗？?。 ]*$")
_SOURCE_BUDGET = 12.0
_MAX_SOURCES = 3


async def _progress(callback, event, data):
    if callback is not None:
        pending = callback(event, data)
        if isawaitable(pending):
            await pending


async def _narrate_source(kind, source, label, query, question, previous_text, on_progress=None, *,
                          persona_style="balanced", emotion="", live_capture=False):
    # The model can supply only the spoken script. Citations always come from
    # the matched search hit, including when narration degrades to an excerpt.
    source = attach_source_md5(source)
    matched = {"author": source.get("author", ""), "title": source.get("title", ""), "kind": kind}
    if source.get("source_md5"):
        matched["source_md5"] = source["source_md5"]
    await _progress(on_progress, "matched", matched)
    if question and qwen_followup_available():
        try:
            with timed("narration"):
                text, dynamic_guide = await narrate_followup_qwen(
                    kind=kind, source=source, label=label, question=question,
                    previous_text=previous_text, persona_style=persona_style, emotion=emotion,
                    live_capture=live_capture, return_guide=True,
                )
            if text and is_explore_safe(text, age=7):
                out = {"status": "matched", "kind": kind, "text": text, "source": source,
                       "query": query, "narration": "qwen"}
                if dynamic_guide:
                    out["guide"] = dynamic_guide
                return out
        except ZhidaUnavailable:
            # Seamless fallback to Zhida official narrator if Qwen text is unavailable.
            pass
    try:
        with timed("narration"):
            text = await narrate(kind=kind, source=source, label=label, question=question,
                                 previous_text=previous_text)
        if not text or not is_explore_safe(text, age=7):
            raise ZhidaUnavailable("unsuitable_output")
        narration = "zhida"
    except ZhidaUnavailable as exc:
        # A provider outage can leave a directly answering literal quote usable.
        # A rejected rewrite, or a merely related passage, cannot answer a follow-up.
        if specific_followup(question) and (
            exc.args not in {("provider_unavailable",), ("cli_unavailable",)}
            or not answers_followup(source["evidence"], question, label, require_signal=True)
        ):
            raise ZhidaInsufficient("evidence_insufficient") from exc
        credit = photo_attribution(source) or article_context(source) or f"知乎作者{source['author']}写道："
        evidence = source["evidence"]
        ending = "" if evidence.endswith(("。", "！", "？", ".", "!", "?")) else "。"
        text = f"{credit}“{evidence}”{ending}"
        narration = "excerpt"
    return {"status": "matched", "kind": kind, "text": text, "source": source,
            "query": query, "narration": narration}


async def _audited_source(kind, source, label, query, question, previous_text, on_progress=None, *,
                          prior_question="", persona_style="balanced", emotion="", live_capture=False):
    out = await _narrate_source(kind, source, label, query, question, previous_text, on_progress,
                                persona_style=persona_style, emotion=emotion, live_capture=live_capture)
    decision = await audit_narration_llm(
        text=out["text"], guide=out.get("guide", ""), label=label, question=question,
        prior_question=prior_question, mode=kind, narration=out["narration"],
        live_capture=live_capture, source=source,
    )
    if not decision.passed:
        raise ZhidaInsufficient("audit_rejected")
    if not decision.guide_ok:
        out.update(guide="", guide_ok=False)
    return out


def _matching_levels(steps):
    seen = set()
    for candidate in steps:
        anchors = _match_anchors(candidate.anchors)
        context = _context_terms(candidate.detail, anchors, candidate.scene)
        key = (tuple(anchors), tuple(context), candidate.parent)
        if key not in seen:
            seen.add(key)
            yield candidate


def _attach_perspectives(out, items, candidate, kind, source):
    perspectives = match_perspectives(items, candidate.detail, candidate.anchors, kind, source,
                                      limit=3, use_scene_context=candidate.scene)
    if perspectives:
        out["perspectives"] = perspectives
    accepted = {p["url"] for p in perspectives}
    title, question_url = extract_zhihu_question_link([i for i in items if i.get("Url") in accepted], source)
    if title:
        out["zhihu_question"] = title
        out["zhihu_question_url"] = question_url


def _fallback_safe(detail, question, context, photo_context):
    if detail.get("domain") and not _domain(detail):
        return False
    for field in ("label", "object", "scene_context", "sub_detail"):
        value = detail.get(field)
        if value and (not _detail_terms(detail, field) or not _safe_input(value)):
            return False
    if not safe_instrument_pair(detail["label"], detail.get("sub_detail")):
        return False
    return all(not unsafe_lookup_text(t) and _safe_input(t) for t in (question, context, photo_context) if t)


async def explain_detail(detail: dict, question: str = "", on_progress=None, *,
                         preferred_kind: str = "", photo_context: str = "") -> dict:
    preferred_kind = preferred_kind or detail.get("preferred_kind", "")
    photo_context = photo_context or detail.get("photo_context", "")
    label = detail.get("label")
    if detail.get("private_text") or detail.get("status") != "recognized" or not label:
        return _observation("no_match", "先指一处你想了解的细节吧。")
    question = question.strip()
    if question and (unsafe_lookup_text(question) or not is_explore_safe(question, stage="input")):
        return _observation("no_match", "我们只聊眼前这个物品吧。你想了解它的哪一处？")

    previous = detail.get("previous_explanation") or {}
    previous_source = previous.get("source") or {}
    if question and _ASK_SOURCE.search(question):
        if previous.get("narration") == "third_party_ai" and not previous_source:
            return {"status": "fallback", "kind": "companion", "source": None,
                    "query": previous.get("query", ""), "narration": "third_party_ai",
                    "source_inquiry": True,
                    "text": "刚才那段是看山小百科的第三方 AI 补充。我没找到能引用的知乎原文。"
                            "你可以点「去知乎发问」，邀请知乎答主来写！"}
        if previous_source:
            previous_source = attach_source_md5(previous_source)
            if previous_source is not previous.get("source"):
                previous = {**previous, "source": previous_source}
            author = previous_source["author"]
            return {**previous, "narration": "attribution",
                    "text": f"这一段来自知乎作者{author}。你可以打开下方的原文，找到这句话的出处。"}
        return _observation("no_match", "刚才还没有找到能解释这里的帖子。")

    first = plan_search(detail, question)
    query, _, focus = first
    steps = search_steps(detail, question, first)
    if not steps:
        return _observation("no_match", "只凭这个细节，我还找不到合适的帖子。你可以指指旁边。")

    previous_text = previous.get("text", "")
    if question and photo_context:
        if previous_text and photo_context not in previous_text:
            previous_text = f"{photo_context}\n上轮完整答复：{previous_text[:220]}"
        elif not previous_text:
            previous_text = photo_context[:520]
    previous_kind = previous.get("kind")
    specific = specific_followup(question)
    q_terms = question_search_terms(question, exclude=[label], limit=3) if specific else []
    prior_question = detail.get("prior_question", "") if question else ""
    if not safe_followup_context(prior_question):
        prior_question = ""
    persona_style = detail.get("persona_style", preferred_kind or "balanced")
    emotion = detail.get("emotion", "")
    live_capture = bool(detail.get("live_capture", False))
    old_passage = previous_source.get("evidence", "") if question else ""
    refused = None
    audit_rejected = False
    tried_urls = set()
    tried_passages = set()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _SOURCE_BUDGET

    def exhausted():
        return len(tried_passages) >= _MAX_SOURCES or loop.time() >= deadline

    async def attempt(kind, source, subject, search_query):
        # Count reused evidence and both narrators as one post. The deadline also
        # bounds in-flight requests, including the optional semantic check.
        url = source.get("url") or ""
        tried_passages.add((url, source["evidence"]))
        async with asyncio.timeout_at(deadline):
            return await _audited_source(
                kind, source, subject, search_query, question, previous_text, on_progress,
                prior_question=prior_question, persona_style=persona_style, emotion=emotion,
                live_capture=live_capture,
            )

    def reject(source, reason):
        nonlocal refused, audit_rejected
        refused = source
        audit_rejected |= reason == ("audit_rejected",)
        if source.get("url") and (specific or audit_rejected):
            tried_urls.add(tuple(_post_id(source["url"])))

    def insufficient():
        return _observation("no_match", "这段原文还不足以回答这个问题。你可以换个问法，或指另一处。", query)

    prev_covers_q = not q_terms or any(t.casefold() in old_passage.casefold() for t in q_terms)
    if (previous_source and specific and prev_covers_q
            and (not focus or previous_kind == "story" or focus[0] != "经历")):
        try:
            out = await attempt(previous_kind, previous_source, label, previous.get("query", query))
            for field in ("zhihu_question", "zhihu_question_url", "perspectives", "active_perspective_id"):
                if previous.get(field):
                    out[field] = previous[field]
            return out
        except ZhidaInsufficient as refusal:
            if refusal.args and refusal.args not in {("evidence_insufficient",), ("audit_rejected",)}:
                return insufficient()
            reject(previous_source, refusal.args)
        except TimeoutError:
            reject(previous_source, ("evidence_insufficient",))

    for step in steps:
        if exhausted():
            break
        query = step.query
        if refused and not question and not step.parent and query.endswith(" 科普 特点"):
            query = query.removesuffix(" 科普 特点") + " 原理 科普"
        await _progress(on_progress, "searching", {"query": query})
        try:
            with timed("search"):
                async with asyncio.timeout_at(deadline):
                    items = await search_posts(query)
        except (SearchUnavailable, TimeoutError) as exc:
            if isinstance(exc, SearchUnavailable) and exc.auth:
                return {**_observation("unavailable", "知乎搜索暂时无法使用。", query),
                        "search_access_unavailable": True}
            return _observation("unavailable", "我暂时连不上知乎。过一会儿可以再试一次。", query)
        if not items:
            continue

        # Exact detail outranks relaxed detail, then a clearly labelled parent.
        same_batch_refusal = False
        batch_attempts = 0
        for candidate in _matching_levels(steps):
            while not exhausted() and batch_attempts < 2:
                pool = [it for it in items if not tried_urls
                        or tuple(_post_id(it.get("Url") or "")) not in tried_urls]
                if not pool:
                    break
                match = match_source(pool, candidate.detail, candidate.anchors, focus, old_passage,
                                     refused=refused, different_post=same_batch_refusal,
                                     use_scene_context=candidate.scene, preferred_kind=preferred_kind,
                                     question_terms=q_terms)
                if not match:
                    break
                kind, source = match
                if (source["url"], source["evidence"]) in tried_passages:
                    break
                try:
                    out = await attempt(kind, source, candidate.parent or label, query)
                except TimeoutError:
                    if not specific and not audit_rejected:
                        return insufficient()
                    break
                except ZhidaInsufficient as refusal:
                    # Privacy, attribution, photo scope and unknown refusals stay terminal.
                    legacy = not refusal.args and kind == "science" and not question
                    if not legacy and refusal.args not in {("evidence_insufficient",), ("audit_rejected",)}:
                        return insufficient()
                    if refused and not (specific or audit_rejected or refusal.args == ("audit_rejected",)):
                        return insufficient()
                    reject(source, refusal.args)
                    same_batch_refusal = True
                    batch_attempts += 1
                    if legacy:
                        break
                    continue
                if candidate.parent:
                    out["text"] = (f"知乎里专门讲{label}的内容不多，不过关于它所在的{candidate.parent}，"
                                   + out["text"])
                # A rejected candidate must not reappear as an alternate author.
                _attach_perspectives(out, pool, candidate, kind, source)
                return out

    # Never pass a Zhihu telling or photo memory to the third-party provider.
    context = previous.get("text", "") if question and previous.get("narration") == "third_party_ai" else ""
    allow_fallback = (not previous_source and not refused) or specific or audit_rejected
    if (allow_fallback and _fallback_safe(detail, question, context, photo_context)
            and third_party_fallback_available()):
        await _progress(on_progress, "fallback", {"detail": label})
        hint = ""
        for attempt_index in range(2):
            try:
                with timed("narration"):
                    fb = await narrate_third_party_fallback(
                        label=label, object_name=detail.get("object") or "", domain=_domain(detail),
                        scene_context=detail.get("scene_context") or "", sub_detail=detail.get("sub_detail") or "",
                        question=question, previous_text=context, prior_question=prior_question, audit_hint=hint,
                        persona_style=persona_style, emotion=emotion, live_capture=live_capture,
                    )
                return {"status": "fallback", "kind": "companion", "text": fb["text"],
                        "guide": fb.get("guide", ""), "followups": fb.get("followups", []),
                        "query": query, "source": None, "narration": "third_party_ai"}
            except NarrationRejected as refusal:
                hint = refusal.decision.hint
                if attempt_index or not hint or not safe_followup_context(hint):
                    break
            except Exception:
                # Provider failures and unsafe input are terminal. Cancellation propagates.
                break
    return _observation("no_match", "我找到的帖子还不足以解释你问的这一处。我们换个细节看看吧。", query)


async def explain_perspective(perspective: dict, label: str, *, query: str = "",
                              persona_style: str = "balanced", live_capture: bool = False) -> dict:
    """Narrate a specific server-validated Zhihu perspective card on demand."""
    if not isinstance(perspective, dict) or not perspective.get("evidence") or not perspective.get("author"):
        return _observation("no_match", "这位答主的观点暂时没有可读依据。", query)
    source = {
        "title": perspective.get("title", ""),
        "author": perspective.get("author", ""),
        "url": perspective.get("url", ""),
        "evidence": perspective.get("evidence", ""),
    }
    source = attach_source_md5(source)
    kind = "story" if perspective.get("kind") == "story" else "science"
    try:
        return await _audited_source(kind, source, label or "这个细节", query, "", "",
                                     persona_style=persona_style, live_capture=live_capture)
    except Exception:
        # Never re-serve the same excerpt after an audit or attribution refusal.
        return _observation("no_match", "这段原文暂时不适合直接讲述。", query)
