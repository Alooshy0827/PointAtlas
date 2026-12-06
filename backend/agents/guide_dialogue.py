"""Child-friendly guiding prompts, follow-up suggestions, and kid-photo quality hints.

Never introduces factual claims outside the grounded Zhihu passage. Guiding prompts
only encourage observation, invite curiosity, or help a child take a clearer photo
when lighting, blur, or camera angle hides an unfamiliar object.
"""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageFilter, ImageStat


def photo_quality(image_path: str, x: float, y: float) -> str:
    """Detect obvious lighting or motion-blur issues in a child-taken photo."""
    path = Path(image_path)
    if not path.is_file():
        return "ok"
    try:
        with Image.open(path) as src:
            gray = src.convert("L")
            gray.thumbnail((512, 512))
            w, h = gray.size
            if w < 16 or h < 16:
                return "ok"
            # Check whole-frame and tapped-area brightness.
            whole_mean = ImageStat.Stat(gray).mean[0]
            px, py = round(min(1.0, max(0.0, x)) * (w - 1)), round(min(1.0, max(0.0, y)) * (h - 1))
            rad = max(12, min(w, h) // 5)
            crop = gray.crop((max(0, px - rad), max(0, py - rad), min(w, px + rad), min(h, py + rad)))
            crop_mean = ImageStat.Stat(crop).mean[0]
            if whole_mean < 42 or crop_mean < 34:
                return "dark"
            # Edge energy on interior of whole image and tapped crop (trim 2px border
            # to avoid Pillow FIND_EDGES boundary artifacts) catches motion blur / out-of-focus shots.
            def _interior_edge_std(img: Image.Image) -> float:
                edge = img.filter(ImageFilter.FIND_EDGES)
                ew, eh = edge.size
                if ew > 6 and eh > 6:
                    edge = edge.crop((2, 2, ew - 2, eh - 2))
                return ImageStat.Stat(edge).stddev[0]

            crop_edge = _interior_edge_std(crop)
            whole_edge = _interior_edge_std(gray)
            if whole_edge < 14 and crop_edge < 14:
                return "blurry"
            return "ok"
    except OSError:
        return "ok"


def _other_scene_hint(label: str, scene_terms: list[str] | tuple[str, ...]) -> str:
    """Pick one other plausible visible item from whole-frame understanding to invite observation."""
    skip = {"人物", "摄影师", "背景", "画面", "桌面", "地面", "木材", "物体", "物品", "静物", "照片", "图片", "特写"}
    for term in scene_terms or ():
        if term and term != label and term not in skip and term not in label and label not in term:
            return term
    return ""


def build_followups(mode: str, label: str, question: str = "", *,
                    narration: str = "", persona=None) -> list[str]:
    """Return tap-friendly curiosity follow-ups adapted to Liu Kanshan's nurtured persona."""
    style = getattr(persona, "content_style", "balanced") if persona is not None else "balanced"
    pace = getattr(persona, "prompt_pace", "gentle") if persona is not None else "gentle"
    q_style = getattr(persona, "question_style", "balanced") if persona is not None else "balanced"

    if narration == "attribution":
        pool = ["再多讲一点吧", "它有什么用？"]
    elif style == "science":
        pool = ["它有什么用？", "它为什么会这样？", "它是怎么做出来的？", "有人讲过它的故事吗？"]
    elif style == "story":
        pool = ["有人讲过它的故事吗？", "它以前是什么样的？", "再多讲一点吧", "它有什么用？"]
    elif q_style == "compare":
        pool = ["它有什么用？", "它和旁边有什么关系？", "它为什么长这样？", "有人讲过它的故事吗？"]
    elif mode == "story":
        pool = ["它有什么用？", "它为什么长这样？", "再多讲一点吧", "它以前是什么样的？"]
    else:
        pool = ["有人讲过它的故事吗？", "它有什么用？", "它为什么会这样？", "它以前是什么样的？"]

    asked = question.strip()
    out = [item for item in pool if not asked or item.rstrip("？?吗吧") not in asked]
    limit = 1 if pace == "quiet" else (3 if pace == "active" else (3 if persona is None else 2))
    return out[:limit]


def build_guidance(*, status: str, mode: str = "", label: str = "", question: str = "",
                   narration: str = "", scene_terms=(), photo_issue: str = "ok",
                   persona=None, emotion: str = "", photo_items=(), sub_detail: str = "",
                   live_capture: bool = False) -> str:
    """Build Liu Kanshan's warm, non-hallucinating, persona-adapted child-guiding prompt."""
    style = getattr(persona, "content_style", "balanced") if persona is not None else "balanced"
    pace = getattr(persona, "prompt_pace", "gentle") if persona is not None else "gentle"
    warm_emotion = emotion in {"happy", "surprised", "excited"}

    if status == "ok":
        if narration == "attribution":
            return "展开下方就能看到作者原文哦！你还想接着了解它的哪一面？"
        other = _other_scene_hint(label, scene_terms)
        empathy = "听出来你也觉得好神奇呀！" if (warm_emotion and style != "science") else ""

        if pace == "quiet":
            if sub_detail and not question.strip():
                return f"慢慢看这个{label}，刚才点在上面的{sub_detail}附近，想深挖的时候点下面就行。"
            if other:
                return f"慢慢看这个{label}，旁边还有{other}，有想问的随时点我。"
            return f"慢慢看这个{label}，想到什么问题随时按麦克风聊。"

        if sub_detail and not question.strip():
            if style == "science":
                return f"先从整个{label}聊起，你刚才点在上面的{sub_detail}附近，点下面可以直接看它的原理，或按麦克风追问。"
            if style == "story":
                return f"{empathy}先从整个{label}说起，刚才刚好点在上面的{sub_detail}附近，想接着看这部分，还是按麦克风聊聊？"
            return f"{empathy}先从整个{label}聊起，刚才刚好点在上面的{sub_detail}附近，点下面就能接着深挖，也可以按麦克风直接问。"

        prev_items = [item for item in (photo_items or ()) if item and item != label]
        prev_item = prev_items[-1] if prev_items else ""

        if question.strip():
            if style == "science":
                if other:
                    return f"这个问题问到关键上了！可以把{label}和旁边的{other}对比着看，还有什么好奇的按麦克风接着聊。"
                return f"问得很细！关于{label}的结构或原理，还有什么想拆解的，按麦克风接着问我。"
            if style == "story":
                return f"{empathy}这个问题挺有意思。关于{label}，还想接着挖更多细节，还是按麦克风说说你的想法？"
            if pace == "active" and other:
                return f"{empathy}问得挺敏锐！把{label}和旁边的{other}放一块看，想想它们怎么配合的？按麦克风聊聊。"
            return f"{empathy}问得很细心。关于{label}，还想继续了解哪一方面，直接按麦克风问就行。"

        if other:
            if style == "science":
                if pace == "active":
                    return f"旁边还有{other}，想想{label}和它有什么关联或区别？点过去看看，或者直接按麦克风聊。"
                return f"旁边还有{other}，想继续了解{label}的原理可以点下面，或者点过去对比着看。"
            if style == "story":
                return f"{empathy}旁边还有{other}，想继续看{label}的背后故事，还是点过去瞧瞧它？"
            if mode == "story":
                return f"旁边还有{other}，想接着了解{label}背后的门道，还是点过去看看？"
            return f"旁边还有{other}，想听听关于{label}的故事，还是点过去看看？有新想法直接按麦克风聊。"

        if prev_item:
            if style == "science":
                return f"刚看过{prev_item}，现在又点到{label}，猜猜它们在用途或结构上有什么联系？按麦克风聊聊。"
            if style == "story":
                return f"{empathy}刚看了{prev_item}，又发现{label}，想不想接着聊聊它们背后的故事？"
            return f"刚看了{prev_item}，又看到{label}，还有什么关于{label}的问题，直接按麦克风开口就行。"

        if style == "science":
            if pace == "active":
                if live_capture:
                    return f"可以换个角度看看眼前这个{label}的细节，想想它为什么设计成这样？按麦克风说说你的判断。"
                return f"仔细看画面里{label}的结构细节，想想它为什么设计成这样？点下面追问或按麦克风聊聊。"
            return f"可以接着留意{label}的细节特征，想知道背后的原理或设计，点下面或按麦克风问我。"
        if style == "story":
            return f"{empathy}关于{label}，还有什么想继续挖的，按麦克风跟我聊聊，或者再点图里别的地方。"
        if mode == "story":
            if live_capture:
                return f"再回头看看眼前这个{label}，有没有哪处细节让你好奇？点下面追问或按麦克风聊聊。"
            return f"再看看画面里的{label}，有没有哪处细节让你好奇？点下面追问或按麦克风聊聊。"
        if live_capture:
            return f"可以换个角度看看眼前这个{label}，有没有发现什么有意思的设计细节？按麦克风聊聊。"
        return f"仔细看画面里的{label}，有没有发现什么有意思的设计细节？点下面追问，或按麦克风直接聊。"

    if status == "unclear":
        if photo_issue == "dark":
            return "要不要挪到亮一点的地方，或者开盏灯，再重新拍一张给我看？"
        if photo_issue == "blurry":
            return "把手机双手端稳、离它稍近一点再拍一张试试，也可以先点下面「放大这里再指」呀！"
        return "不知道它叫什么也没关系～可以退半步把它的全身拍进来，或换个正一点的角度重拍；也可以点下面「放大这里再指」！"

    if status == "no_match":
        if label and sub_detail:
            return f"我认出这是{label}，知乎里这次还没翻到最合适讲给小朋友的内容；你刚才点在上面的{sub_detail}附近，可以直接点下面看看它哦～"
        if label:
            return f"我认出这里像{label}，不过知乎里这次还没翻到最适合讲给小朋友听的故事。可以换个角度拍拍它的全身、指指旁边，或换个叫法试试～"
        return "这里暂时还没找到最合适的知乎故事～要不要换个正一点的角度重拍一张，或者指指图里另一个让你好奇的地方？"

    if status == "unavailable":
        return "我刚才翻知乎的时候网络打了个盹儿，稍等一下点「再试一次」就好啦！"

    return ""
