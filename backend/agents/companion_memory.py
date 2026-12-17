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
import unicodedata

from .content_safety import check_text, contains_private_disclosure

MAX_PHOTO_TURNS = 16
MAX_PHOTO_CONTEXT = 1200
_RECENT_TURNS = 8
_MIN_LINE = 56  # room for a 24-character label, both speakers and short excerpts
_TURN_KINDS = {"visual_observation": "画面观察", "third_party_ai": "AI补充", "attribution": "出处说明"}
MAX_LONG_TERM_MEMORIES = 6
MAX_ITEMS_PER_PHOTO = 5
MAX_QUESTIONS_PER_PHOTO = 3
MAX_TREASURES = 12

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


def _clean_list(values, length, text_limit, screen=_clean_text):
    if not isinstance(values, list):
        return []
    return [clean for value in values[:length] if (clean := screen(value, text_limit))]


def _clamp_int(value, low: int = 0, high: int = 999) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):
        return low


_DOMAINS = {
    "city-engineering": ("工程机关", "science", "井盖 盲道 导盲砖 道钉 路钉 反光 路标 伸缩缝 桥梁 天桥 桥面 机械 齿轮 滑轮 杠杆 轴承 自行车 螺丝 发动机 电梯 工程"),
    "old-eaves": ("古建人文", "story", "屋脊 脊兽 走兽 斗拱 斗栱 榫卯 亭子 牌楼 古建 古亭 老街 屋檐 飞檐 抱鼓石 门墩 门枕石 日晷 太阳钟 古代 寺庙 博物馆 历史"),
    "plant-mechanisms": ("植物生态", "science", "植物 银杏 叶脉 叶片 树叶 叶子 荷叶 荷花 莲叶 水珠 梧桐 果球 悬铃木 苔藓 青苔 地衣 种子 花瓣 向日葵 松果 发芽 光合 花粉 树根"),
    "micro-nature": ("微观察自然", "story", "树皮 皮孔 虫子 昆虫 蝉蜕 蝉壳 知了 蜘蛛 蛛网 蜗牛 田螺 蝴蝶 蚂蚁 甲虫 蜜蜂 瓢虫 蜻蜓 毛毛虫 蜕壳 动物"),
}
_DOMAIN_WORDS = {route: tuple(data[2].split()) for route, data in _DOMAINS.items()}
_PLANETS = {"life": "city-engineering", "build": "old-eaves", "plant": "plant-mechanisms",
            "animal": "micro-nature", "nature": "micro-nature", "space": "city-engineering"}
_GENERIC = re.compile(
    r"^(?:请|能不能|可以|那|你能|再)*(?:为啥|为什么|为何|然后|还有|怎么了|还有什么|继续|再来|"
    r"(?:多|再|继续)*(?:说|讲|聊|解释)(?:说|讲|讲看|一讲|一下|一点点?|一些|更多)?|"
    r"(?:它|这|这个)?(?:是什么|为什么会这样|为什么长这样|怎么回事|有什么用|以前是什么样的)|"
    r"有人讲过它的故事|谁说的|出处|原文|好|嗯|知道了|谢谢)[吗呀啊哦呢吧啦]*$"
)
_QUESTION = re.compile(r"为何|为啥|为什么|怎么|如何|怎样|什么|谁|哪里|哪儿|哪种|能否|能不能|会不会|是不是|多少|多久|多大|几|吗|呢|[?？]|区别|原理|用途|作用|关系|结构|故事")
_STOP = set("为什么 什么 为什 怎么 有什 这样 这个 那个 它的 这是 是什 会不 是不 起来 一起 可以 原理 作用 故事 不同 有用 照片 这里".split())


def _norm(text):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).lower()) if isinstance(text, str) else ""


def _grams(text):
    return {text[i:i+2] for i in range(len(text)-1) if text[i:i+2] not in _STOP}


def _domains(text):
    return [route for route, words in _DOMAIN_WORDS.items() if any(word in text for word in words)]


def _route(item):
    route = item.get("route_id")
    return route if route in _DOMAINS else _PLANETS.get(item.get("planet"), "")


def _curiosities(questions):
    # Preserve the original wording and order, with concrete questions taking precedence.
    chosen = {}
    for i, q in enumerate(questions):
        key = _norm(q)
        if len(key) < 3 or _GENERIC.fullmatch(key) or not _QUESTION.search(q):
            continue
        score = (bool(_domains(key)), bool(_SCIENCE_Q.search(q) or _COMPARE_Q.search(q)), i)
        chosen[key] = (score, q)
    ranked = sorted(chosen.values(), reverse=True)[:MAX_QUESTIONS_PER_PHOTO]
    return [q for score, q in sorted(ranked, key=lambda pair: pair[0][-1])]


def _valid_id(value, screen=_clean_text):
    # Reject oversized IDs instead of merging distinct keys with a shared prefix.
    return (value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value)
            and screen(value, 64) else "")


def _treasure(value, *, quest=False, screen=_clean_text):
    if not isinstance(value, dict):
        return None
    ident = _valid_id(value.get("id"), screen)
    target = screen(value.get("target"), 32)
    if not ident or not target:
        return None
    route = screen(value.get("route_id"), 24)
    planet = screen(value.get("planet"), 12)
    item = {"id": ident, "target": target,
            "route_id": route if route in _DOMAINS else "custom",
            "planet": planet if planet in _PLANETS else "unknown",
            "difficulty": _clamp_int(value.get("difficulty"), 1, 3)}
    if quest:
        item["aliases"] = _clean_list(value.get("aliases"), 8, 32)
    return item


def _matches(name, seen):
    return bool(name and seen and (name == seen or
                min(len(name), len(seen)) >= 2 and (name in seen or seen in name)))


def _interest(scores):
    top = max((r for r in _DOMAINS if r in scores), key=scores.get, default="")
    return {"interest_domains": dict(scores), "top_route": top,
            "top_interest": _DOMAINS[top][0] if top else ""}


def _excerpt(text: str, room: int, cues: set[str]) -> str:
    """Prefer a complete relevant sentence, retaining qualifiers and negation."""
    if len(text) <= room:
        return text
    if cues:
        sentences = [s for s in re.split(r"(?<=[。！？；!?])", text) if s]
        best = max(sentences, key=lambda s: len(cues & _grams(_norm(s))))
        if len(best) <= room and cues & _grams(_norm(best)):
            return best
    end = max((m.end() for m in re.finditer(r"[。！？；!?]", text[:room])), default=0)
    return text[:end] if end else text[:room - 1] + "…"


def _turn_line(turn, cues, width, *, latest=False):
    """Share a line's space between the question and its own answer."""
    label = turn.get("detail") or "这里"
    question, answer = turn.get("question", ""), turn.get("text", "")
    guide = turn.get("guide") if latest else ""
    line = f"我刚顺口反问：{guide}；" if guide else ""
    line += f"对方问({label})：" if question else f"点了{label}"
    speaker = _TURN_KINDS.get(turn.get("narration"), "我讲了")
    prefix = f"；{speaker}：" if answer else ""
    room = width - len(line) - len(prefix)
    if question:
        line += _excerpt(question, max(room // 2, room - len(answer)), cues)
    if answer:
        line += prefix
        line += _excerpt(answer, width - len(line), cues)
    return line


def _recall_turns(older, other, question, cues, focus):
    """Keep a comparison anchored to the named object, then retrieve earlier facts."""
    recalled = []
    # "杯把手" can be named explicitly while discussing "杯", but mentioning
    # only the handle does not separately request all prior notes on "杯".
    rest = question.replace(focus, "")
    named = max((turn for turn in other if (name := turn.get("detail"))
                 and name in (rest if name in focus else question)),
                key=lambda turn: len(turn["detail"]), default=None)
    if named:
        recalled.append(named)
    elif other and re.search(r"它俩|两者|上一个|(?:和|跟|比)(?:刚才|之前|前面)那", question):
        recalled.append(other[0])
    if older:
        # A phrase may be present only in the prior answer, not in the child's wording.
        def relevance(turn):
            text = turn.get("question", "") + " " + turn.get("text", "")
            return len(cues & _grams(_norm(text)))

        best = max(older, key=relevance)
        if relevance(best):
            recalled.append(best)
        if older[-1] not in recalled:
            recalled.append(older[-1])
    return recalled[:2]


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

    treasures_found: int = 0
    found_ids: list[str] = field(default_factory=list)
    recent: list[int] = field(default_factory=list)
    interest_domains: dict[str, int] = field(default_factory=dict)
    last_activity: str = ""

    def learn(self, signal: int, domains) -> None:
        # Event time works offline across devices with different clocks. A single
        # enthusiastic response should not undo a sustained preference.
        self.recent = [*self.recent[-7:], max(-2, min(2, signal))]
        self.interest_domains = {r: n * 4 // 5 for r, n in self.interest_domains.items() if n >= 2}
        for route in domains:
            self.interest_domains[route] = self.interest_domains.get(route, 0) + 8

    @property
    def recent_bias(self) -> str:
        if len(self.recent) < 3:
            return "balanced"
        weighted = sum(i * n for i, n in enumerate(self.recent, 1))
        threshold = len(self.recent) * (len(self.recent) + 1) // 4
        return "science" if weighted > threshold else "story" if weighted < -threshold else "balanced"

    @property
    def content_style(self) -> str:
        if self.override_style in {"science", "story", "balanced"}:
            return self.override_style
        if self.recent_bias != "balanced" or len(self.recent) >= 6:
            return self.recent_bias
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
        if self.total_turns + self.treasures_found < 2 and self.override_style == "auto" and self.override_pace == "auto":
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

    def observe(self, *, mode: str = "", question: str = "", emotion: str = "", domains=()) -> None:
        self.total_turns = min(999, self.total_turns + 1)
        signal = 0
        q = question.strip()
        if q:
            self.followup_turns = min(999, self.followup_turns + 1)
            if _SCIENCE_Q.search(q):
                self.science_score = min(999, self.science_score + 2)
                signal += 2
                self.why_count = min(999, self.why_count + 1)
            if _STORY_Q.search(q):
                self.story_score = min(999, self.story_score + 2)
                signal -= 2
                self.story_q_count = min(999, self.story_q_count + 1)
            if _COMPARE_Q.search(q):
                self.compare_count = min(999, self.compare_count + 1)
                self.science_score = min(999, self.science_score + 1)
                signal += 1
        else:
            self.tap_turns = min(999, self.tap_turns + 1)
            if mode == "science":
                self.science_score = min(999, self.science_score + 1)
                signal += 1
            elif mode == "story":
                self.story_score = min(999, self.story_score + 1)
                signal -= 1
        if emotion in _WARM_EMOTIONS:
            self.story_score = min(999, self.story_score + 1)
            signal -= 1

        self.learn(signal, domains)

    def apply_overrides(self, *, override_style: str | None = None, override_pace: str | None = None) -> None:
        if override_style in _VALID_STYLE_OVERRIDES:
            self.override_style = override_style
        if override_pace in _VALID_PACE_OVERRIDES:
            self.override_pace = override_pace

    def to_dict(self) -> dict:
        return {
            "treasures_found": self.treasures_found,
            "found_ids": list(self.found_ids),
            "recent": list(self.recent),
            "recent_bias": self.recent_bias,
            "last_activity": self.last_activity,
            **_interest(self.interest_domains),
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
    def from_dict(cls, data: dict | None, *, screen=_clean_text) -> "PersonaProfile":
        if not isinstance(data, dict):
            return cls()
        style = data.get("override_style", "auto")
        pace = data.get("override_pace", "auto")
        recent = data.get("recent")
        ids = data.get("found_ids")
        scores = data.get("interest_domains")
        return cls(
            recent=[n for n in recent[-8:] if type(n) is int and -2 <= n <= 2] if isinstance(recent, list) else [],
            interest_domains={r: n for r in _DOMAINS if (n := _clamp_int(scores.get(r), 0, 40))}
            if isinstance(scores, dict) else {},
            last_activity=data.get("last_activity") if data.get("last_activity") in ("photo", "treasure") else "",
            treasures_found=_clamp_int(data.get("treasures_found")),
            found_ids=list(dict.fromkeys(i for i in ids[:999] if _valid_id(i, screen))) if isinstance(ids, list) else [],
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

    treasure_history: list[dict] = field(default_factory=list)
    active_quest: dict | None = None

    @staticmethod
    def _photo_answer(text: str, guide: str, mode: str, narration: str = "") -> dict:
        return {
            "text": _clean_text(text, 260),
            "guide": _clean_text(guide, 90),
            "mode": mode if mode in {"story", "science", "observation"} else "observation",
            "narration": narration if narration in _TURN_KINDS else "",
        }

    def replace_photo_answer(self, *, detail: str, text: str, guide: str, mode: str) -> None:
        """A perspective switch changes the answer, without adding another child interaction."""
        if self.photo_turns and self.photo_turns[-1]["detail"] == _clean_text(detail, 24):
            self.photo_turns[-1].update(self._photo_answer(text, guide, mode))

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
        narration: str = "",
    ) -> None:
        clean_detail = _clean_text(detail, 24)
        clean_q = _clean_text(question, 80)
        if clean_detail and clean_detail not in self.photo_items:
            self.photo_items.append(clean_detail)
            self.photo_items = self.photo_items[-MAX_ITEMS_PER_PHOTO:]
        if isinstance(scene_terms, str):
            scene_terms = (scene_terms,)
        for term in scene_terms or ():
            clean_term = _clean_text(term, 16)
            if clean_term and clean_term not in self.photo_scene:
                self.photo_scene.append(clean_term)
        self.photo_scene = self.photo_scene[:6]
        if clean_detail or clean_q:
            self.photo_turns.append({
                "detail": clean_detail,
                "question": clean_q,
                **self._photo_answer(text, guide, mode, narration),
                "emotion": emotion if emotion in (_WARM_EMOTIONS | _CALM_EMOTIONS) else "",
            })
            self.photo_turns = self.photo_turns[-MAX_PHOTO_TURNS:]
        if observe:
            domains = _domains(clean_detail + " " + clean_q) or _domains(" ".join(self.photo_scene))
            self.persona.observe(mode=mode, question=clean_q, emotion=emotion, domains=domains)

    def archive_current_photo(self) -> dict | None:
        """Deterministically compress current photo's exploration into a long-term memory card."""
        if not self.photo_items and not self.photo_turns:
            self.clear_working_memory()
            return None
        items = list(self.photo_items[:MAX_ITEMS_PER_PHOTO])
        questions, candidates = [], []
        # Extending in-session recall must not expand what can enter client storage.
        for turn in self.photo_turns[-_RECENT_TURNS:]:
            q = turn.get("question", "")
            if not q or _GENERIC.fullmatch(_norm(q)):
                continue
            if q not in questions:
                questions.append(q)
            # Resolve a pronoun against the tapped object, even when several
            # objects in one photo were asked about using the same wording.
            detail = turn.get("detail", "")
            if detail and re.match(r"^它们?", q):
                q = _clean_text(re.sub(r"^它们?", lambda _: detail, q), 80)
            candidates.append(q)
        curiosities = _curiosities(candidates)
        questions = questions[-MAX_QUESTIONS_PER_PHOTO:]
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

        if curiosities:
            last_q = curiosities[-1].rstrip("？?。！")
            room = 120 - len(base) - len("，还聊到了「」。")
            if len(last_q) > room:
                last_q = last_q[:room - 1] + "…"
            summary = f"{base}，还聊到了「{last_q}」。"
        else:
            summary = f"{base}。"

        summary = _clean_text(summary, 120)
        if not summary:
            self.clear_working_memory()
            return None
        entry = {"scene": scene, "items": items, "questions": questions, "summary": summary,
                 "curiosity_questions": curiosities, "domains": _domains(" ".join([scene, *items, *curiosities]))}
        self.persona.last_activity = "photo"
        # Avoid duplicating identical summary on accidental re-upload of the exact same state.
        if self.long_term and self.long_term[0].get("summary") == summary:
            self.long_term[0] = entry
        else:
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
        self.treasure_history = []
        self.active_quest = None
        self.persona = PersonaProfile()

    def set_active_quest(self, quest: dict | None, *, verified_author: str = "") -> None:
        self.active_quest = _treasure(quest, quest=True)
        if self.active_quest:
            author = _clean_text(verified_author, 64)
            if author and len(verified_author) <= 64:
                self.active_quest["zhihu_author"] = author

    def quest_matches(self, label: str) -> bool:
        if not self.active_quest:
            return False
        seen = _norm(_clean_text(label, 64))
        for name in [self.active_quest["target"], *self.active_quest.get("aliases", [])]:
            term = _norm(name)
            if term and (term == seen or len(term) >= 2 and term in seen):
                return True
        return False

    def record_treasure_found(self, event: dict) -> dict:
        item = _treasure(event)
        if not item:
            return {"added": False, "reason": "invalid"}
        ident = item["id"]
        if self.active_quest and self.active_quest["id"] == ident:
            self.active_quest = None
        p = self.persona
        if ident in p.found_ids or any(row["id"] == ident for row in self.treasure_history):
            return {"added": False, "id": ident, "reason": "duplicate"}
        self.treasure_history = [item, *self.treasure_history[:MAX_TREASURES - 1]]
        p.found_ids = [ident, *p.found_ids[:998]]
        p.treasures_found = min(999, p.treasures_found + 1)
        p.last_activity = "treasure"
        route = _route(item)
        style = _DOMAINS[route][1] if route else ""
        if style == "science":
            p.science_score = min(999, p.science_score + 1)
        elif style == "story":
            p.story_score = min(999, p.story_score + 1)
        p.learn(1 if style == "science" else -1 if style else 0, [route] if route else [])
        return {"added": True, "id": ident, "style": style, "delta": int(bool(style)),
                "treasures_found": p.treasures_found}

    def recall_relevant(self, current_detail="", question="", scene_terms=(), limit=1) -> list[dict]:
        """Rank memories by the current focus first. Recency alone cannot create a hit."""
        if not (self.long_term or self.treasure_history):
            return []
        focus = _norm(current_detail)
        scene = scene_terms if isinstance(scene_terms, str) else " ".join(scene_terms or ())
        text = " ".join((focus, _norm(question), _norm(scene)))
        grams = _grams(text)
        domains = set(_domains(text))
        hits = []
        for kind, rows in (("photo", self.long_term), ("treasure", self.treasure_history)):
            for age, row in enumerate(rows):
                if kind == "photo":
                    entities = row.get("items") or []
                    clues = row.get("curiosity_questions", row.get("questions", []))
                    past = " ".join([*entities, row.get("scene", ""), *clues]).strip() or row.get("summary", "")
                    routes = row.get("domains") or _domains(past)
                else:
                    past = row["target"]
                    entities = [past]
                    routes = [_route(row)]
                names = [_norm(name) for name in entities]
                match = next((entity for entity, name in zip(entities, names) if _matches(name, focus)), "")
                mentioned = any(len(name) >= 2 and name in text for name in names)
                shared = len(grams & _grams(past.lower()))
                affinity = bool(domains.intersection(routes))
                strength = 60 * bool(match) + 28 * mentioned + 9 * min(3, shared) + 12 * affinity
                if not strength:
                    continue
                hint = (f"寻宝时找到过「{past}」" if kind == "treasure" else row.get("summary", ""))
                if hint:
                    hits.append({"kind": kind, "hint": hint, "score": strength * 100 // (10 + age),
                                 "items": list(entities), "matched_item": match})
        hits.sort(key=lambda hit: -hit["score"])
        return hits[:_clamp_int(limit, 0, 18)]

    def recommend_treasures(self, treasures, progress=None, atlas=()) -> list[dict]:
        """Use stable map order for ties. Progress and remembered finds both exclude a point."""
        found = set(self.persona.found_ids)
        found.update(t["id"] for t in self.treasure_history)
        if isinstance(progress, dict):
            found.update(k for k, v in progress.items() if v or isinstance(v, dict))
        elif progress:
            found.update(progress)
        totals, completed = {}, {}
        for item in treasures:
            unit = item.get("route_id", "custom")
            totals[unit] = totals.get(unit, 0) + 1
            completed[unit] = completed.get(unit, 0) + int(item["id"] in found)
        # A child's own question outweighs a tap, which outweighs an atlas label.
        clues = []
        for age, row in enumerate(self.long_term):
            for q in row.get("curiosity_questions", row.get("questions", [])):
                clues.append((_norm(q), 90 - 5 * age, "问过"))
            for name in row.get("items", []):
                clues.append((_norm(name), 76 - 5 * age, "看过"))
        for entry in (atlas or ())[:24]:
            if isinstance(entry, dict):
                clues.append((_norm(_clean_text(entry.get("label"), 40)), 45, "看过"))
        p = self.persona
        level = self.treasure_history[0].get("difficulty", 1) if self.treasure_history else 1
        if p.prompt_pace == "active":
            level = min(3, level + 1)
        ranked = []
        for item in treasures:
            if item["id"] in found:
                continue
            unit, target = item.get("route_id", "custom"), item["target"]
            route = _route(item)
            names = [_norm(name) for name in [target, *(item.get("aliases") or [])]]
            link, reason = 0, ""
            for text, weight, verb in clues:
                if weight > link and any(len(name) >= 2 and name in text for name in names):
                    link = weight
                    reason = f"还记得你{verb}「{text[:30]}」，这次去找找「{target}」吧！"
            close = completed[unit] > 0 and totals[unit] - completed[unit] == 1
            affinity = p.interest_domains.get(route, 0)
            style = bool(route and p.content_style == _DOMAINS[route][1])
            gap = abs(_clamp_int(item.get("difficulty"), 1, 3) - level)
            score = link + min(24, affinity * 2) + 10 * style + 30 * close + 3 * min(3, completed[unit]) - 6 * gap
            if not reason:
                if close:
                    reason = f"这个单元只差「{target}」了，找齐就能打开宝箱！"
                elif affinity:
                    reason = f"最近你对{_DOMAINS[route][0]}很感兴趣，一起去看看「{target}」吧！"
                elif style:
                    angle = "背后的故事" if p.content_style == "story" else "里的小原理"
                    reason = f"我们一起去探探「{target}」{angle}吧！"
                else:
                    reason = f"和家长一起找找「{target}」，拍下你最先注意到的细节吧！"
            ranked.append({"item": item, "score": score, "reason": reason})
        return sorted(ranked, key=lambda row: -row["score"])

    def recommend_next_treasure(self, treasures, progress=None, atlas=()) -> dict | None:
        ranked = self.recommend_treasures(treasures, progress, atlas)
        return ranked[0] if ranked else None

    def build_photo_context(self, current_detail: str = "", question: str = "", scene_terms=()) -> str:
        """Use active-photo turns for reference resolution only, never as source evidence."""
        turns = list(reversed(self.photo_turns))
        focus = current_detail[:24] if current_detail else (turns[0].get("detail", "") if turns else "")
        same = [turn for turn in turns if turn.get("detail") == focus]
        other = [turn for turn in turns if turn.get("detail") != focus]
        cues = _grams(_norm(question)) - _grams(_norm(focus))
        recent = same[:_RECENT_TURNS] if question else same[:4]
        recall = []
        if question:
            older = [turn for turn in same[_RECENT_TURNS:] if turn not in recent]
            recall = _recall_turns(older, other, question, cues, focus)

        notes = []
        hits = self.recall_relevant(current_detail, question, scene_terms or self.photo_scene)
        if hits:
            notes.append(f"往日回忆（仅供接话，不能当作原文依据）：{hits[0]['hint']}")
        other_items = [item for item in self.photo_items if item and item != focus]
        if other_items and not question:
            notes.append(f"同图还看过：{'、'.join(other_items[:4])}")

        if not recent and not recall:
            return "\n".join(notes)
        rows = ["同图对话（仅供接话，不能当作原文依据）："]
        # Give the latest guide and answer priority. Divide the remaining space across
        # complete turns instead of cutting off the last question mid-sentence.
        budget = MAX_PHOTO_CONTEXT if question else 520
        room = budget - sum(len(row) + 1 for row in rows + notes)
        selected = recent + recall
        for i, turn in enumerate(selected):
            if room < _MIN_LINE:
                break
            latest = i == 0 and turn is turns[0] and turn.get("detail") == focus
            width = room if latest else min(room, max(_MIN_LINE, room // (len(selected) - i)))
            marker = "" if i < len(recent) else "相关回顾："
            line = marker + _turn_line(turn, cues, width - len(marker), latest=latest)
            rows.append(line)
            room -= len(line) + 1
        return "\n".join(rows + notes)

    def welcome_for_new_photo(self, is_user_photo: bool = True) -> str:
        """Warm opening for a new photo that naturally connects to prior summarized memory."""
        if self.active_quest:
            author = self.active_quest.get("zhihu_author")
            clue = f"带着知乎答主 @{author} 的线索，" if author else ""
            return f"还记得我们的任务吗？{clue}一起找找「{self.active_quest['target']}」，看到了就指给我吧！"
        if self.treasure_history and (not self.long_term or self.persona.last_activity != "photo"):
            return f"上次一起找到了「{self.treasure_history[0]['target']}」！这回你又发现了什么？"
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
                return f"上次一起看了{prev}。这张新照片里有什么构造或细节想接着拆解吗？点图或按麦克风都能问我。"
            if style == "story":
                return f"我还记得刚才一起看过{prev}呢～来看看这张新图里又藏着什么好玩的小秘密吧！"
            return f"刚才我们一起探索了{prev}，真有意思！这张新照片里你最先注意到哪儿？点图或直接开口问我都行～"
        return f"我记着上次的发现呢～这张新图里你最想看哪里？点图或点麦克风告诉我吧。"

    def load_client_state(self, payload: dict | None) -> None:
        """Safely hydrate long-term summaries & nurtured persona from client localStorage."""
        if not isinstance(payload, dict):
            return
        # Reuse a verdict only within this snapshot, keyed by the whole
        # original value. No global cache of user text or unsafe prefixes.
        checked = {}

        def screen(value, limit):
            if not isinstance(value, str):
                return ""
            if value not in checked:
                checked[value] = _clean_text(value, len(value))
            return checked[value][:limit]

        if "persona" in payload:
            self.persona = PersonaProfile.from_dict(payload.get("persona"), screen=screen)
        raw_memories = payload.get("long_term")
        if isinstance(raw_memories, list):
            cleaned: list[dict] = []
            for item in raw_memories[:MAX_LONG_TERM_MEMORIES]:
                if not isinstance(item, dict):
                    continue
                summary = screen(item.get("summary", ""), 120)
                if not summary:
                    continue
                scene = screen(item.get("scene", ""), 16)
                items = _clean_list(item.get("items"), MAX_ITEMS_PER_PHOTO, 24, screen)
                questions = _clean_list(item.get("questions"), MAX_QUESTIONS_PER_PHOTO, 80, screen)
                curiosity = item.get("curiosity_questions")
                selected = _clean_list(curiosity, 3, 80, screen) if isinstance(curiosity, list) else questions
                chosen = _curiosities(selected)
                cleaned.append({"scene": scene, "items": items, "questions": questions, "summary": summary,
                                "curiosity_questions": chosen, "domains": _domains(" ".join([scene, *items, *chosen]))})
            self.long_term = cleaned

        history = payload.get("treasure_history")
        if isinstance(history, list):
            unique = {}
            for value in history:
                item = _treasure(value, screen=screen)
                if item:
                    unique.setdefault(item["id"], item)
                if len(unique) == MAX_TREASURES:
                    break
            self.treasure_history = list(unique.values())
        p = self.persona
        p.found_ids = list(dict.fromkeys([*(row["id"] for row in self.treasure_history), *p.found_ids]))[:999]
        p.treasures_found = max(p.treasures_found, len(p.found_ids))
        if not p.interest_domains and not p.recent:
            for row in reversed(self.long_term):
                for route in row.get("domains", []):
                    p.interest_domains[route] = p.interest_domains.get(route, 0) + 4
            for row in self.treasure_history:
                if route := _route(row):
                    p.interest_domains[route] = p.interest_domains.get(route, 0) + 1
        if "active_quest" in payload:
            self.set_active_quest(payload["active_quest"])
        if payload.get("clear_active_quest"):
            self.active_quest = None

    def to_public_dict(self) -> dict:
        return {
            "photo_items": list(self.photo_items),
            "photo_turns": len(self.photo_turns),
            "long_term": list(self.long_term),
            "persona": self.persona.to_dict(),
            "interest_profile": {**_interest(self.persona.interest_domains), "recent_bias": self.persona.recent_bias},
            "active_quest": self.active_quest,
            "treasure_history": list(self.treasure_history),
        }
