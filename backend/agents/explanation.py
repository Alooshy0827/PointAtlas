"""Build a short children's narrative from the selected, attributed passage."""
from __future__ import annotations

import asyncio
from inspect import isawaitable
import re

from ..explore_timing import timed
from ..provenance import attach_source_md5
from .answer_focus import covers_focus, position_evidence
from .content_safety import is_explore_safe
from .companion_memory import MAX_PHOTO_CONTEXT
from .narration_audit import NarrationRejected, answers_followup, audit_narration_llm, specific_followup
from .object_detail import question_search_terms, safe_instrument_pair, unsafe_lookup_text
from .source_match import (
    _context_terms, _detail_terms, _domain, _match_anchors, _post_id, extract_zhihu_question_link, match_perspectives,
    match_source, plan_search, property_supported, search_steps,
)
from .zhida_narrator import (
    AlbumActionRejected,
    ZhidaInsufficient,
    ZhidaUnavailable,
    _safe_input,
    article_context,
    narrate,
    narrate_followup_qwen,
    narrate_third_party_fallback,
    narration_provider,
    photo_attribution,
    qwen_followup_available,
    safe_followup_context,
    third_party_fallback_available,
)
from .zhihu_search import search_posts, SearchUnavailable


def _observation(status, text, query=""):
    return {"status": status, "kind": "observation", "text": text, "query": query, "source": None, "narration": "none"}


_ASK_SOURCE = re.compile(
    r"出处|谁写的|谁说的|哪个帖|哪位答主|谁是作者|作者是(?:哪位|谁)|谁是答主|答主是谁|"
    r"出自哪|原文|哪篇|谁的回答|哪位作者|(?:你|你是)从哪[儿里]?(?:知道|看到|找到|查到)的?|"
    r"(?:刚才那段|这段|这句话|这个说法|这个故事|这些知识|你说的)(?:话|故事|知识)?(?:是)?从哪(?:儿|里)?来|"
    r"^(?:请问|请告诉我)?(?:来源|从哪(?:儿|里)?来|(?:这段话|这条知识|这些资料|你说的|这个回答|这个故事|这句话)?"
    r"的?(?:资料|信息)?来源(?:是|在|来自)?(?:哪里|哪儿|什么|哪)?)[啊呢呀吗？?。 ]*$"
)
_SOURCE_BUDGET = 12.0
_MAX_SOURCES = 3
# A slow provider must leave time for the next eligible source, verification,
# and a correctly labelled response before the outer point timeout.
_QWEN_ATTEMPT = 5.5
_ZHIDA_ATTEMPT = 5.0
_SUPPLEMENT_RESERVE = 10.0


async def _progress(callback, event, data):
    if callback is not None:
        pending = callback(event, data)
        if isawaitable(pending):
            await pending


async def _narrate_source(kind, source, label, query, question, previous_text, on_progress=None, *,
                          persona_style="balanced", emotion="", live_capture=False, object_name=""):
    # The model can supply only the spoken script. Citations always come from
    # the matched search hit, including when narration degrades to an excerpt.
    source = attach_source_md5(source)
    matched = {"author": source.get("author", ""), "title": source.get("title", ""), "kind": kind}
    if source.get("source_md5"):
        matched["source_md5"] = source["source_md5"]
    await _progress(on_progress, "matched", matched)
    provider = narration_provider()
    dynamic_guide = ""
    try:
        async with asyncio.timeout(_QWEN_ATTEMPT if provider == "qwen" else _ZHIDA_ATTEMPT):
            with timed("narration"):
                if provider == "qwen" and question and qwen_followup_available():
                    text, dynamic_guide = await narrate_followup_qwen(
                        kind=kind, source=source, label=label, question=question,
                        previous_text=previous_text, persona_style=persona_style, emotion=emotion,
                        live_capture=live_capture, return_guide=True, object_name=object_name,
                    )
                else:
                    # First tellings and perspectives share the same quote and
                    # attribution checks regardless of the selected text model.
                    text = await narrate(kind=kind, source=source, label=label, question=question,
                                         previous_text=previous_text, provider=provider)
        if not text or not is_explore_safe(text, age=7):
            raise ZhidaUnavailable("unsuitable_output")
        out = {"status": "matched", "kind": kind, "text": text, "source": source,
               "query": query, "narration": provider}
        if dynamic_guide:
            out["guide"] = dynamic_guide
        return out
    except (ZhidaUnavailable, TimeoutError) as exc:
        # A provider outage can leave a directly answering literal quote usable.
        # A rejected rewrite, or a merely related passage, cannot answer a follow-up.
        if specific_followup(question) and (
            (not isinstance(exc, TimeoutError) and
             exc.args not in {("provider_unavailable",), ("cli_unavailable",), ("timeout",),
                                 ("qwen_unavailable",), ("qwen_unconfigured",)})
            or not answers_followup(source["evidence"], question, label, require_signal=True)
        ):
            raise ZhidaInsufficient("evidence_insufficient") from exc
        credit = photo_attribution(source) or article_context(source) or f"知乎作者{source['author']}写道："
        evidence = source["evidence"]
        ending = "" if evidence.endswith(("。", "！", "？", ".", "!", "?")) else "。"
        text = f"{credit}“{evidence}”{ending}"
        return {"status": "matched", "kind": kind, "text": text, "source": source,
                "query": query, "narration": "excerpt"}


async def _audited_source(kind, source, label, query, question, previous_text, on_progress=None, *,
                          prior_question="", persona_style="balanced", emotion="", live_capture=False, object_name=""):
    out = await _narrate_source(kind, source, label, query, question, previous_text, on_progress,
                                persona_style=persona_style, emotion=emotion, live_capture=live_capture,
                                object_name=object_name)
    decision = await audit_narration_llm(
        text=out["text"], guide=out.get("guide", ""), label=label, question=question,
        prior_question=prior_question, mode=kind, narration=out["narration"],
        live_capture=live_capture, source=source, object_name=object_name,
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
        if previous.get("narration") == "visual_observation":
            return {"status": "observed", "kind": "observation", "narration": "visual_observation",
                    "source": None, "source_inquiry": True, "text": "刚才是我根据这张照片做的观察，没有引用知乎文章。"}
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

    if previous.get("source_subject") and previous["source_subject"] != label:
        # The child may ask who wrote it (handled above). Do not recycle
        # background reading about the owner as evidence about the part.
        previous = previous_source = {}
    prior_question = detail.get("prior_question", "") if question else ""
    if not safe_followup_context(prior_question):
        prior_question = ""
    # "Go on" refers to the last substantive question, even if a source
    # inquiry intervened. Only public lookup terms are extracted from it.
    continuation = (question and not specific_followup(question)
                    and prior_question and "故事" not in question and "别的" not in question)
    topic = prior_question if continuation else question
    first = plan_search(detail, topic)
    query, _, focus = first
    steps = search_steps(detail, topic, first)
    if not steps:
        return _observation("no_match", "只凭这个细节，我还找不到合适的帖子。你可以指指旁边。")

    previous_text = previous.get("text", "")
    if question and photo_context and _safe_input(photo_context):
        # The memory already summarizes the last turn. Do not repeat the answer
        # at the expense of older relevant turns, or treat it as new evidence.
        previous_text = photo_context[:MAX_PHOTO_CONTEXT]
    previous_kind = previous.get("kind")
    specific = specific_followup(question)
    q_terms = question_search_terms(topic, exclude=[label], limit=3) if specific or continuation else []
    persona_style = detail.get("persona_style", preferred_kind or "balanced")
    emotion = detail.get("emotion", "")
    live_capture = bool(detail.get("live_capture", False))
    old_passage = previous_source.get("evidence", "") if question else ""
    refused = None
    audit_rejected = False
    tried_urls = set()
    tried_passages = set()
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + _SOURCE_BUDGET
    point_deadline = detail.get("deadline")
    supplement = third_party_fallback_available()
    if point_deadline is not None:
        # Never allow a slow image or a queue wait to eat the entire reply
        # budget. Still try the public source first, even on a short budget.
        remaining = max(0., point_deadline - started - .4)
        reserve = min(_SUPPLEMENT_RESERVE, remaining * (.50 if question else .40)) if supplement else 0
        deadline = min(deadline, started + remaining - reserve)

    def exhausted():
        # Do not start a further rewrite with too little time for its audit.
        margin = 3.5 if tried_passages and point_deadline is not None else 0
        return len(tried_passages) >= _MAX_SOURCES or loop.time() + margin >= deadline

    async def attempt(kind, source, subject, search_query):
        # Count reused evidence and its retelling as one post. The deadline also
        # bounds in-flight requests, including the optional semantic check.
        url = source.get("url") or ""
        tried_passages.add((url, source["evidence"]))
        if kind == "science" and (positions := position_evidence(question, source["evidence"])):
            # Review, pronounce and display exactly the same contiguous extract.
            source = {**source, "evidence": positions}
        async with asyncio.timeout_at(deadline):
            return await _audited_source(
                kind, source, subject, search_query, question, previous_text, on_progress,
                prior_question=prior_question, persona_style=persona_style, emotion=emotion,
                live_capture=live_capture, object_name=detail.get("object", ""),
            )

    def reject(source, reason):
        nonlocal refused, audit_rejected
        refused = source
        audit_rejected |= reason == ("audit_rejected",)
        if source.get("url") and (specific or audit_rejected):
            tried_urls.add(tuple(_post_id(source["url"])))

    def insufficient():
        return _observation("no_match", "这段原文还不足以回答这个问题。你可以换个问法，或指另一处。", query)

    # A neutral question about the object can have a direct answer in a
    # different, already vetted perspective of the same selection. Keep the
    # selected author for references to the current telling or its author.
    if (previous_source and specific and covers_focus(old_passage, question, label) is False
            and not re.search(r"作者|答主|他说|她说|刚才|这篇|这段|上面|文中|原文|观点|说法|它们", question)):
        for view in previous.get("perspectives") or ():
            if (not isinstance(view, dict) or view.get("kind") != "science"
                    or not view.get("id") or view.get("url") == previous_source.get("url")
                    or not view.get("author") or not view.get("evidence")):
                continue
            passage = view["evidence"]
            if (covers_focus(passage, question, label) is not True
                    or not property_supported(passage, q_terms, focus)):
                continue
            candidate_source = _perspective_source(view)
            if candidate_source.get("source_md5"):
                previous_source, previous_kind, old_passage = candidate_source, view["kind"], passage
                previous = {**previous, "active_perspective_id": view["id"]}
                break

    prev_covers_q = (not q_terms or any(t.casefold() in old_passage.casefold() for t in q_terms)
                     or answers_followup(old_passage, question, label, require_signal=True))
    if (previous_source and specific and prev_covers_q
            and covers_focus(old_passage, question, label) is not False
            and property_supported(old_passage, q_terms, focus)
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

    searched = set()
    for step in steps:
        if exhausted():
            break
        query = step.query
        if refused and not question and not step.parent and query.endswith(" 科普 特点"):
            query = query.removesuffix(" 科普 特点") + " 原理 科普"
        if query in searched:
            continue
        searched.add(query)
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
            if candidate.parent and detail.get("allow_owner_context") and not step.parent:
                continue  # Give both searches for the requested part priority.
            while not exhausted() and batch_attempts < 2:
                pool = [it for it in items if not tried_urls
                        or tuple(_post_id(it.get("Url") or "")) not in tried_urls]
                if not pool:
                    break
                match = match_source(pool, candidate.detail, candidate.anchors, focus, old_passage,
                                     refused=refused, different_post=same_batch_refusal,
                                     use_scene_context=candidate.scene, preferred_kind=preferred_kind,
                                     question_terms=q_terms, question=question)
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
                    out["source_subject"] = candidate.parent
                    out["text"] = (f"没找到专门讲{label}的资料。关于它所在的{candidate.parent}，"
                                   + out["text"])
                # A rejected candidate must not reappear as an alternate author.
                _attach_perspectives(out, pool, candidate, kind, source)
                return out

    # Never pass a Zhihu telling or photo memory to the third-party provider.
    context = previous.get("text", "") if question and previous.get("narration") == "third_party_ai" else ""
    allow_fallback = (not previous_source and not refused) or specific or audit_rejected
    if (allow_fallback and supplement and _fallback_safe(detail, question, context, photo_context)):
        await _progress(on_progress, "fallback", {"detail": label})
        hint = ""
        for attempt_index in range(2):
            if attempt_index and point_deadline and point_deadline - loop.time() < 2:
                break
            try:
                async with asyncio.timeout_at(point_deadline - .3 if point_deadline else None):
                    with timed("narration"):
                        fb = await narrate_third_party_fallback(
                            label=label, object_name=detail.get("object") or "", domain=_domain(detail),
                            scene_context=detail.get("scene_context") or "",
                            sub_detail="" if detail.get("point_target") == "object" else detail.get("sub_detail") or "",
                            question=question, previous_text=context, prior_question=prior_question, audit_hint=hint,
                            persona_style=persona_style, emotion=emotion, live_capture=live_capture,
                        )
                return {"status": "fallback", "kind": "companion", "text": fb["text"],
                        "guide": fb.get("guide", ""), "followups": fb.get("followups", []),
                        "query": query, "source": None, "narration": "third_party_ai"}
            except AlbumActionRejected:
                hint = "只客观说明构造、功能或原理，不要提及用身体接触物品的动作。"
            except NarrationRejected as refusal:
                hint = refusal.decision.hint
                if attempt_index or not hint or not safe_followup_context(hint):
                    break
            except TimeoutError:
                # Distinguish the outer request deadline from an ordinary
                # unavailable optional gateway after a completed search.
                if point_deadline and loop.time() >= point_deadline - .3:
                    return _observation("unavailable", "这次讲解等得有点久，可以点重试接着问。", query)
                break
            except Exception:
                # Provider failures and unsafe input are terminal. Cancellation propagates.
                break
    return _observation("no_match", "我找到的帖子还不足以解释你问的这一处。我们换个细节看看吧。", query)


def _perspective_source(perspective):
    return attach_source_md5({key: perspective.get(key, "") for key in ("title", "author", "url", "evidence")})


async def explain_perspective(perspective: dict, label: str, *, query: str = "",
                              persona_style: str = "balanced", live_capture: bool = False) -> dict:
    """Narrate a specific server-validated Zhihu perspective card on demand."""
    if not isinstance(perspective, dict) or not perspective.get("evidence") or not perspective.get("author"):
        return _observation("no_match", "这位答主的观点暂时没有可读依据。", query)
    source = _perspective_source(perspective)
    kind = "story" if perspective.get("kind") == "story" else "science"
    try:
        return await _audited_source(kind, source, label or "这个细节", query, "", "",
                                     persona_style=persona_style, live_capture=live_capture)
    except Exception:
        # Never re-serve the same excerpt after an audit or attribution refusal.
        return _observation("no_match", "这段原文暂时不适合直接讲述。", query)
