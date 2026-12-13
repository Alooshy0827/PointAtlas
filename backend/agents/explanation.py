"""Build a short children's narrative from the selected, attributed passage."""
from __future__ import annotations

from inspect import isawaitable
import re

from ..explore_timing import timed
from .content_safety import check_text
from .object_detail import unsafe_lookup_text
from .source_match import extract_zhihu_question, match_perspectives, match_source, plan_search
from .zhida_narrator import (
    ZhidaInsufficient,
    ZhidaUnavailable,
    article_context,
    narrate,
    narrate_followup_qwen,
    photo_attribution,
    qwen_followup_available,
)
from .zhihu_search import search_posts, SearchUnavailable


def _observation(status, text, query=""):
    return {"status": status, "kind": "observation", "text": text, "query": query, "source": None, "narration": "none"}


_ASK_SOURCE = re.compile(r"出处|谁写的|谁说的|哪个帖|原文|哪篇|谁的回答|哪位作者|(?:刚才那段|这段|这句话|这个说法|这个故事|这些知识|你说的)(?:话|故事|知识)?(?:是)?从哪(?:儿|里)?来|^(?:来源|从哪(?:儿|里)?来)[啊呢呀吗？?。 ]*$")
_ASK_MORE = re.compile(r"再(?:说|讲)(?:一[点些]|一个)|继续|还有|然后呢|多(?:讲|说)?一点")


async def _progress(callback, event, data):
    if callback is not None:
        pending = callback(event, data)
        if isawaitable(pending):
            await pending


async def _narrate_source(kind, source, label, query, question, previous_text, on_progress=None, *,
                          persona_style="balanced", emotion="", live_capture=False):
    # The model can supply only the spoken script. Citations always come from
    # the matched search hit, including when narration degrades to an excerpt.
    await _progress(on_progress, "matched", {"author": source.get("author", ""),
                                             "title": source.get("title", ""), "kind": kind})
    if question and qwen_followup_available():
        try:
            with timed("narration"):
                text, dynamic_guide = await narrate_followup_qwen(
                    kind=kind, source=source, label=label, question=question,
                    previous_text=previous_text, persona_style=persona_style, emotion=emotion,
                    live_capture=live_capture, return_guide=True,
                )
            if text and check_text(text, age=7).action == "pass":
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
        if not text or check_text(text, age=7).action != "pass":
            raise ZhidaUnavailable("unsuitable_output")
        narration = "zhida"
    except ZhidaUnavailable:
        preface = "这次直答暂时没能回答你的追问。" if question else ""
        credit = photo_attribution(source) or article_context(source) or f"知乎作者{source['author']}写道："
        text = f"{preface}{credit}“{source['evidence']}”。"
        if check_text(text, age=7).action != "pass":
            return _observation("no_match", "这里还没有适合讲给你听的依据。", query)
        narration = "excerpt"
    return {"status": "matched", "kind": kind, "text": text, "source": source,
            "query": query, "narration": narration}


async def explain_detail(detail: dict, question: str = "", on_progress=None, *,
                         preferred_kind: str = "", photo_context: str = "") -> dict:
    preferred_kind = preferred_kind or detail.get("preferred_kind", "")
    photo_context = photo_context or detail.get("photo_context", "")
    label = detail.get("label")
    if detail.get("private_text") or detail.get("status") != "recognized" or not label:
        return _observation("no_match", "先指一处你想了解的细节吧。")
    question = question.strip()
    if question and (unsafe_lookup_text(question) or check_text(question, stage="input").action != "pass"):
        return _observation("no_match", "我们只聊眼前这个物品吧。你想了解它的哪一处？")

    previous = detail.get("previous_explanation") or {}
    previous_source = previous.get("source") or {}
    if question and _ASK_SOURCE.search(question):
        if previous_source:
            author = previous_source["author"]
            return {**previous, "narration": "attribution",
                    "text": f"这一段来自知乎作者{author}。你可以打开下方的原文，找到这句话的出处。"}
        return _observation("no_match", "刚才还没有找到能解释这里的帖子。")

    query, anchors, focus = plan_search(detail, question)
    if not query:
        return _observation("no_match", "只凭这个细节，我还找不到合适的帖子。你可以指指旁边。")

    previous_text = previous.get("text", "")
    if question and photo_context:
        if previous_text and photo_context not in previous_text:
            previous_text = f"{photo_context}\n上轮完整答复：{previous_text[:220]}"
        elif not previous_text:
            previous_text = photo_context[:520]
    previous_kind = previous.get("kind")
    needs_more = question and _ASK_MORE.search(question)
    persona_style = detail.get("persona_style", preferred_kind or "balanced")
    emotion = detail.get("emotion", "")
    live_capture = bool(detail.get("live_capture", False))
    if (previous_source and question and not needs_more
            and (not focus or previous_kind == "story" or focus[0] != "经历")):
        try:
            out = await _narrate_source(previous_kind, previous_source, label, previous.get("query", query),
                                        question, previous_text, on_progress,
                                        persona_style=persona_style, emotion=emotion,
                                        live_capture=live_capture)
            if previous.get("zhihu_question"):
                out["zhihu_question"] = previous["zhihu_question"]
            if previous.get("perspectives"):
                out["perspectives"] = previous["perspectives"]
            return out
        except ZhidaInsufficient as refusal:
            # Reference resolution can reuse the same article. When that excerpt
            # cannot answer the question, search for a different piece of evidence.
            if refusal.args and refusal.args != ("evidence_insufficient",):
                return _observation("no_match", "这段原文还不足以回答这个问题。你可以换个问法，或指另一处。", query)
    old_passage = previous_source.get("evidence", "") if question else ""
    # A second narration may reuse the first search batch. Each pass can call
    # Zhida at most once, irrespective of how many qualifying posts it contains.
    match = None
    refused = None
    use_scene = True
    for attempt in range(2):
        if attempt and match is None:
            use_scene = False
            core, anchors, focus = plan_search(detail, question, include_extra=False, use_scene_context=False)
            if not core or (focus and focus[0] != "经历" and core == query):
                break
            if focus and focus[0] == "经历":
                core = core.removesuffix(" 经历")
                intent = "第一次 亲身经历"
            elif focus:
                intent = ""
            else:
                intent = "原理 科普" if old_passage and not question else "科普 特点"
            query = " ".join(dict.fromkeys((core + " " + intent).split()))
        if match is None:
            await _progress(on_progress, "searching", {"query": query})
            try:
                with timed("search"):
                    items = await search_posts(query)
            except SearchUnavailable:
                return _observation("unavailable", "我暂时连不上知乎。过一会儿可以再试一次。", query)
            match = match_source(items, detail, anchors, focus, old_passage,
                                 refused=refused, use_scene_context=use_scene,
                                 preferred_kind=preferred_kind)
        if not match:
            continue
        kind, source = match
        try:
            out = await _narrate_source(kind, source, label, query, question, previous_text, on_progress,
                                        persona_style=persona_style, emotion=emotion,
                                        live_capture=live_capture)
            if out.get("status") == "matched":
                persps = match_perspectives(items, detail, anchors, kind, source,
                                            limit=3, use_scene_context=use_scene)
                if persps:
                    out["perspectives"] = persps
                # Never borrow a question from a rejected, off-topic search hit.
                accepted = {p["url"] for p in persps}
                zq = extract_zhihu_question([i for i in items if i.get("Url") in accepted], source)
                if zq:
                    out["zhihu_question"] = zq
            return out
        except ZhidaInsufficient as refusal:
            # The narrator also uses this exception for privacy and attribution
            # failures. An unspecified refusal can only retry a factual passage.
            insufficient = refusal.args == ("evidence_insufficient",) or (not refusal.args and kind == "science")
            if question or attempt or not insufficient:
                return _observation("no_match", "这段原文还不足以回答这个问题。你可以换个问法，或指另一处。", query)
            old_passage = source["evidence"]
            match = None
            if refusal.args == ("evidence_insufficient",):
                refused = source
                match = match_source(items, detail, anchors, focus, refused=source,
                                     different_post=True, use_scene_context=use_scene,
                                     preferred_kind=preferred_kind)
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
    kind = "story" if perspective.get("kind") == "story" else "science"
    try:
        return await _narrate_source(kind, source, label or "这个细节", query, "", "",
                                     persona_style=persona_style, live_capture=live_capture)
    except Exception:
        # 直答服务抽风（超时、额度、返回不合法）也别让整个切换失败：退回原文摘句，至少讲得出来。
        # （CancelledError 是 BaseException，不会被这里吞掉。）
        pass
    credit = photo_attribution(source) or article_context(source) or f"知乎作者{source['author']}写道："
    text = f"{credit}“{source['evidence']}”。"
    if check_text(text, age=7).action != "pass":
        return _observation("no_match", "这段原文暂时不适合直接讲述。", query)
    return {"status": "matched", "kind": kind, "text": text, "source": source,
            "query": query, "narration": "excerpt"}
