"""Build a short children's narrative from the selected, attributed passage."""
from __future__ import annotations

from inspect import isawaitable
import re

from ..explore_timing import timed
from .content_safety import check_text
from .source_match import PERSONAL, match_source, plan_search
from .zhida_narrator import ZhidaInsufficient, ZhidaUnavailable, article_context, narrate, photo_attribution
from .zhihu_search import search_posts, SearchUnavailable


def _observation(status, text, query=""):
    return {"status": status, "kind": "observation", "text": text, "query": query, "source": None, "narration": "none"}


_ASK_SOURCE = re.compile(r"出处|谁写的|谁说的|哪个帖|原文|哪篇|谁的回答|哪位作者|(?:刚才那段|这段|这句话|这个说法|这个故事|这些知识|你说的)(?:话|故事|知识)?(?:是)?从哪(?:儿|里)?来|^(?:来源|从哪(?:儿|里)?来)[啊呢呀吗？?。 ]*$")
_ASK_MORE = re.compile(r"再(?:说|讲)(?:一[点些]|一个)|继续|还有|然后呢|多(?:讲|说)?一点")
_PRIVATE_DISCLOSURE = re.compile(r"我叫|我的名字|我住在|我家住|我是.{0,12}(?:年级|班的|同学)|(?:就读|上学|来自).{0,12}(?:学校|小学|中学|幼儿园)|我的(?:班级|学校|地址|电话|邮箱|姓名|微信)")


async def _progress(callback, event, data):
    if callback is not None:
        pending = callback(event, data)
        if isawaitable(pending):
            await pending


async def _narrate_source(kind, source, label, query, question, previous_text, on_progress=None):
    # The model can supply only the spoken script. Citations always come from
    # the matched search hit, including when narration degrades to an excerpt.
    await _progress(on_progress, "matched", {"author": source.get("author", ""),
                                             "title": source.get("title", ""), "kind": kind})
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


async def explain_detail(detail: dict, question: str = "", on_progress=None) -> dict:
    label = detail.get("label")
    if detail.get("private_text") or detail.get("status") != "recognized" or not label:
        return _observation("no_match", "先指一处你想了解的细节吧。")
    question = question.strip()
    if question and (check_text(question, stage="input").action != "pass" or
                     PERSONAL.search(question) or _PRIVATE_DISCLOSURE.search(question)):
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
    previous_kind = previous.get("kind")
    needs_more = question and _ASK_MORE.search(question)
    if (previous_source and question and not needs_more
            and (not focus or previous_kind == "story" or focus[0] != "经历")):
        try:
            return await _narrate_source(previous_kind, previous_source, label, previous.get("query", query),
                                         question, previous_text, on_progress)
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
    has_scene_context = bool(detail.get("scene_context") and not detail.get("object"))
    for attempt in range(2):
        use_scene = not (attempt and has_scene_context)
        if attempt and match is None:
            core, _, _ = plan_search(detail, question, include_extra=False, use_scene_context=use_scene)
            if focus:
                core = core.removesuffix(" 经历")
                intent = "第一次 亲身经历"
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
                                 refused=refused, use_scene_context=use_scene)
        if not match:
            if focus and focus[0] != "经历":
                break
            continue
        kind, source = match
        try:
            return await _narrate_source(kind, source, label, query, question, previous_text, on_progress)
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
                                     different_post=True, use_scene_context=use_scene)
    return _observation("no_match", "我找到的帖子还不足以解释你问的这一处。我们换个细节看看吧。", query)
