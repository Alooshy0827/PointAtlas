"""Zero-LLM working memory, cross-photo summary, and adaptive Liu Kanshan persona.

Design goals:
- Working memory tracks discoveries and continuous Q&A within the active photo.
- On photo switch, working memory is deterministically compressed (<1ms, 0 LLM calls)
  into a compact cross-photo summary stored in client localStorage & synced per session.
- Adaptive persona tracks the child's natural habits (rational science vs warm story,
  questioning frequency, favorite question angle) and also allows explicit tuning.
- Privacy first: personal disclosures are stripped and never stored in memory.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from .content_safety import check_text, contains_private_disclosure

MAX_PHOTO_TURNS = 8
MAX_LONG_TERM_MEMORIES = 6
MAX_ITEMS_PER_PHOTO = 5
MAX_QUESTIONS_PER_PHOTO = 3

_SCIENCE_Q = re.compile(r"为什么|原理|怎么(?:做|来|形成|工作|运作|运行|发声|发光|产生)|有什么用|作用|结构|构造|材料|成分|多大|多重|多高|多远|多久|科学|科普")
_STORY_Q = re.compile(r"故事|经历|以前|历史|谁写过|谁用过|好玩|有趣|像什么|感受|觉得|喜欢|心情|传说|记忆")
_COMPARE_Q = re.compile(r"区别|不同|一样|相比|对比|旁边|一起|配合|关系|哪个|还是")

_VALID_STYLE_OVERRIDES = {"auto", "science", "story", "balanced"}
_VALID_PACE_OVERRIDES = {"auto", "active", "gentle", "quiet"}
_WARM_EMOTIONS = {"happy", "surprised", "excited"}
_CALM_EMOTIONS = {"neutral", "sad", "fearful"}


def _clean_text(value: str, limit: int = 80) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", " ", value).strip()
    if not text or contains_private_disclosure(text):
        return ""
    if check_text(text, stage="input", age=7).action != "pass":
        return ""
    return text[:limit]


def _clean_list(values, length, text_limit):
    if not isinstance(values, list):
        return []
    return [clean for value in values[:length] if (clean := _clean_text(value, text_limit))]


def _clamp_int(value, low: int = 0, high: int = 999) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):
        return low


@dataclass
class PersonaProfile:
    """Gradually nurtured companion style for Liu Kanshan."""

    science_score: int = 0
    story_score: int = 0
    tap_turns: int = 0
    followup_turns: int = 0
    why_count: int = 0
    compare_count: int = 0
    story_q_count: int = 0
    total_photos: int = 0
    total_turns: int = 0
    override_style: str = "auto"  # auto | science | story | balanced
    override_pace: str = "auto"   # auto | active | gentle | quiet

    @property
    def content_style(self) -> str:
        if self.override_style in {"science", "story", "balanced"}:
            return self.override_style
        diff = self.science_score - self.story_score
        if diff >= 3:
            return "science"
        if diff <= -3:
            return "story"
        return "balanced"

    @property
    def prompt_pace(self) -> str:
        if self.override_pace in {"active", "gentle", "quiet"}:
            return self.override_pace
        if self.total_turns < 3:
            return "gentle"
        ratio = self.followup_turns / max(1, self.tap_turns)
        if ratio >= 0.85 or self.followup_turns >= 4 and ratio >= 0.65:
            return "active"
        if self.tap_turns >= 4 and ratio <= 0.25:
            return "quiet"
        return "gentle"

    @property
    def question_style(self) -> str:
        counts = {"why": self.why_count, "compare": self.compare_count, "story": self.story_q_count}
        best = max(counts, key=counts.get)
        return best if counts[best] >= 2 else "balanced"

    @property
    def science_ratio(self) -> int:
        total = self.science_score + self.story_score
        if total <= 0:
            return 50
        return round(self.science_score * 100 / total)

    @property
    def title(self) -> str:
        style = self.content_style
        pace = self.prompt_pace
        if self.total_turns < 2 and self.override_style == "auto" and self.override_pace == "auto":
            return "成长中的看山"
        if style == "science":
            return "小百科探索家" if pace == "active" else "冷静小百科" if pace == "quiet" else "理性小百科"
        if style == "story":
            return "暖心故事家" if pace == "active" else "温柔陪听狐" if pace == "quiet" else "暖心故事伴"
        if pace == "active":
            return "爱追问的搭子"
        if pace == "quiet":
            return "安静陪看伙伴"
        return "全能探索伙伴"

    @property
    def trait_note(self) -> str:
        style_desc = {
            "science": "更偏爱清晰理性的原理与用途讲解",
            "story": "更偏爱温暖有画面感的真实经历与共情互动",
            "balanced": "理性知识与温暖故事均衡搭配",
        }[self.content_style]
        pace_desc = {
            "active": "会多抛几个发散小问题陪你深挖",
            "quiet": "话不多，轻声陪你慢慢看图",
            "gentle": "会用轻松适中的节奏引导你观察",
        }[self.prompt_pace]
        return f"{style_desc}，{pace_desc}。"

    def observe(self, *, mode: str = "", question: str = "", emotion: str = "") -> None:
        self.total_turns = min(999, self.total_turns + 1)
        q = question.strip()
        if q:
            self.followup_turns = min(999, self.followup_turns + 1)
            if _SCIENCE_Q.search(q):
                self.science_score = min(999, self.science_score + 2)
                self.why_count = min(999, self.why_count + 1)
            if _STORY_Q.search(q):
                self.story_score = min(999, self.story_score + 2)
                self.story_q_count = min(999, self.story_q_count + 1)
            if _COMPARE_Q.search(q):
                self.compare_count = min(999, self.compare_count + 1)
                self.science_score = min(999, self.science_score + 1)
        else:
            self.tap_turns = min(999, self.tap_turns + 1)
            if mode == "science":
                self.science_score = min(999, self.science_score + 1)
            elif mode == "story":
                self.story_score = min(999, self.story_score + 1)
        if emotion in _WARM_EMOTIONS:
            self.story_score = min(999, self.story_score + 1)

    def apply_overrides(self, *, override_style: str | None = None, override_pace: str | None = None) -> None:
        if override_style in _VALID_STYLE_OVERRIDES:
            self.override_style = override_style
        if override_pace in _VALID_PACE_OVERRIDES:
            self.override_pace = override_pace

    def to_dict(self) -> dict:
        return {
            "science_score": self.science_score,
            "story_score": self.story_score,
            "tap_turns": self.tap_turns,
            "followup_turns": self.followup_turns,
            "why_count": self.why_count,
            "compare_count": self.compare_count,
            "story_q_count": self.story_q_count,
            "total_photos": self.total_photos,
            "total_turns": self.total_turns,
            "override_style": self.override_style,
            "override_pace": self.override_pace,
            "content_style": self.content_style,
            "prompt_pace": self.prompt_pace,
            "question_style": self.question_style,
            "science_ratio": self.science_ratio,
            "title": self.title,
            "trait_note": self.trait_note,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "PersonaProfile":
        if not isinstance(data, dict):
            return cls()
        style = data.get("override_style", "auto")
        pace = data.get("override_pace", "auto")
        return cls(
            science_score=_clamp_int(data.get("science_score", 0)),
            story_score=_clamp_int(data.get("story_score", 0)),
            tap_turns=_clamp_int(data.get("tap_turns", 0)),
            followup_turns=_clamp_int(data.get("followup_turns", 0)),
            why_count=_clamp_int(data.get("why_count", 0)),
            compare_count=_clamp_int(data.get("compare_count", 0)),
            story_q_count=_clamp_int(data.get("story_q_count", 0)),
            total_photos=_clamp_int(data.get("total_photos", 0)),
            total_turns=_clamp_int(data.get("total_turns", 0)),
            override_style=style if isinstance(style, str) and style in _VALID_STYLE_OVERRIDES else "auto",
            override_pace=pace if isinstance(pace, str) and pace in _VALID_PACE_OVERRIDES else "auto",
        )


@dataclass
class CompanionMemory:
    """Single-photo working memory + deterministic cross-photo long-term summaries."""

    photo_items: list[str] = field(default_factory=list)
    photo_scene: list[str] = field(default_factory=list)
    photo_turns: list[dict] = field(default_factory=list)
    long_term: list[dict] = field(default_factory=list)
    persona: PersonaProfile = field(default_factory=PersonaProfile)

    def record_turn(
        self,
        *,
        detail: str,
        question: str = "",
        text: str = "",
        guide: str = "",
        mode: str = "",
        scene_terms=(),
        emotion: str = "",
        observe: bool = True,
    ) -> None:
        clean_detail = _clean_text(detail, 24)
        clean_q = _clean_text(question, 80)
        clean_text = _clean_text(text, 160)
        clean_guide = _clean_text(guide, 90)
        if clean_detail and clean_detail not in self.photo_items:
            self.photo_items.append(clean_detail)
            self.photo_items = self.photo_items[-MAX_ITEMS_PER_PHOTO:]
        for term in scene_terms or ():
            clean_term = _clean_text(term, 16)
            if clean_term and clean_term not in self.photo_scene:
                self.photo_scene.append(clean_term)
        self.photo_scene = self.photo_scene[:6]
        if clean_detail or clean_q:
            self.photo_turns.append({
                "detail": clean_detail,
                "question": clean_q,
                "text": clean_text,
                "guide": clean_guide,
                "mode": mode if mode in {"story", "science", "observation"} else "observation",
                "emotion": emotion if emotion in (_WARM_EMOTIONS | _CALM_EMOTIONS) else "",
            })
            self.photo_turns = self.photo_turns[-MAX_PHOTO_TURNS:]
        if observe:
            self.persona.observe(mode=mode, question=clean_q, emotion=emotion)

    def archive_current_photo(self) -> dict | None:
        """Deterministically compress current photo's exploration into a long-term memory card."""
        if not self.photo_items and not self.photo_turns:
            self.clear_working_memory()
            return None
        items = list(self.photo_items[:MAX_ITEMS_PER_PHOTO])
        questions: list[str] = []
        for turn in self.photo_turns:
            q = turn.get("question", "")
            if q and q not in questions:
                questions.append(q)
        questions = questions[:MAX_QUESTIONS_PER_PHOTO]
        scene = ""
        for term in self.photo_scene:
            if term and term not in items:
                scene = term
                break

        if items:
            shown = "、".join(items[:3])
            more = f"等{len(items)}处细节" if len(items) > 3 else ""
            base = f"一起观察了{shown}{more}"
        elif scene:
            base = f"一起看了「{scene}」里的画面"
        else:
            base = "一起探索了一张新照片"

        if questions:
            last_q = questions[-1].rstrip("？?。！")
            summary = f"{base}，还聊到了「{last_q}」。"
        else:
            summary = f"{base}。"

        entry = {"scene": scene, "items": items, "questions": questions, "summary": summary}
        # Avoid duplicating identical summary on accidental re-upload of the exact same state.
        if not self.long_term or self.long_term[0].get("summary") != summary:
            self.long_term.insert(0, entry)
            self.long_term = self.long_term[:MAX_LONG_TERM_MEMORIES]
            self.persona.total_photos = min(999, self.persona.total_photos + 1)
        self.clear_working_memory()
        return entry

    def clear_working_memory(self) -> None:
        self.photo_items = []
        self.photo_scene = []
        self.photo_turns = []

    def reset(self) -> None:
        self.clear_working_memory()
        self.long_term = []
        self.persona = PersonaProfile()

    def build_photo_context(self, current_detail: str = "") -> str:
        """Build a rich multi-turn dialogue transcript (including Liu Kanshan's last question) for follow-up memory."""
        if not self.photo_turns:
            return ""
        recent = self.photo_turns[-4:]
        snippets: list[str] = []
        for idx, turn in enumerate(reversed(recent)):
            d = turn.get("detail", "")
            q = turn.get("question", "")
            t = turn.get("text", "")
            g = turn.get("guide", "")
            parts: list[str] = []
            if g and idx == 0:
                parts.append(f"我刚顺口反问：{g[:80]}")
            if q:
                parts.append(f"对方问({d or '这里'})：{q[:50]}")
            elif d:
                parts.append(f"点了{d}")
            if t:
                parts.append(f"我讲了：{t[:110]}")
            if parts:
                snippets.append("；".join(parts))
        other_items = [item for item in self.photo_items if item and item != current_detail]
        if other_items:
            snippets.append(f"同图还看过：{'、'.join(other_items[:4])}")
        return "\n".join(snippets)[:520]

    def welcome_for_new_photo(self, is_user_photo: bool = True) -> str:
        """Warm opening for a new photo that naturally connects to prior summarized memory."""
        if not self.long_term:
            if is_user_photo:
                return "拍得歪一点也没关系！点一下图片里让你好奇的地方，也可以直接点麦克风问我。"
            return ""
        last = self.long_term[0]
        items = last.get("items") or []
        style = self.persona.content_style
        pace = self.persona.prompt_pace
        if items:
            prev = "、".join(items[:2])
            if pace == "quiet":
                return f"记得刚才看过{prev}。这张新图里，指给我你想看的地方就好。"
            if style == "science":
                return f"上次我们一起研究了{prev}的原理！这张新照片里有什么构造或细节想接着拆解吗？点图或按麦克风都能问我。"
            if style == "story":
                return f"我还记得刚才一起看过{prev}的故事呢～来看看这张新图里又藏着什么好玩的小秘密吧！"
            return f"刚才我们一起探索了{prev}，真有意思！这张新照片里你最先注意到哪儿？点图或直接开口问我都行～"
        return f"我记着上次的发现呢～这张新图里你最想看哪里？点图或点麦克风告诉我吧。"

    def load_client_state(self, payload: dict | None) -> None:
        """Safely hydrate long-term summaries & nurtured persona from client localStorage."""
        if not isinstance(payload, dict):
            return
        if "persona" in payload:
            self.persona = PersonaProfile.from_dict(payload.get("persona"))
        raw_memories = payload.get("long_term")
        if isinstance(raw_memories, list):
            cleaned: list[dict] = []
            for item in raw_memories[:MAX_LONG_TERM_MEMORIES]:
                if not isinstance(item, dict):
                    continue
                summary = _clean_text(item.get("summary", ""), 120)
                if not summary:
                    continue
                scene = _clean_text(item.get("scene", ""), 16)
                items = _clean_list(item.get("items"), MAX_ITEMS_PER_PHOTO, 20)
                questions = _clean_list(item.get("questions"), MAX_QUESTIONS_PER_PHOTO, 60)
                cleaned.append({"scene": scene, "items": items, "questions": questions, "summary": summary})
            self.long_term = cleaned

    def to_public_dict(self) -> dict:
        return {
            "photo_items": list(self.photo_items),
            "photo_turns": len(self.photo_turns),
            "long_term": list(self.long_term),
            "persona": self.persona.to_dict(),
        }
