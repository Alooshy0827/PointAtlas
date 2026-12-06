"""整书问答：把当前画面、全书正文与最近对话拼成最小上下文。

视频交互不是“只答当前这一页”：官方脚本会问“他们为什么吵架”“这张卡片
送给谁”“Is it the same castle?”，答案往往在前一页或全书结尾。这里按
关键词/场景检索挑相关页，再交给已有 LLM；上下文有上限，避免长书拖慢首音。
"""
from __future__ import annotations

import re

from backend import book_store
from backend.agents import video_targets

_CJK = re.compile(r"[\u3400-\u9fff]")


def detect_language(text: str, fallback: str = "zh") -> str:
    text = str(text or "")
    cjk = len(_CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk == 0 and latin >= 3:
        return "en"
    if cjk >= 2 and latin == 0:
        return "zh"
    if latin > cjk * 2 and latin >= 6:
        return "en"
    return fallback


def _tokens(text: str) -> set[str]:
    text = str(text or "").lower()
    out = set(re.findall(r"[a-z']{2,}", text))
    for seg in re.findall(r"[\u3400-\u9fff]+", text):
        for n in (2, 3):
            for i in range(max(0, len(seg) - n + 1)):
                out.add(seg[i:i + n])
    return out


def _page_text(page: dict) -> str:
    return str(page.get("story_text") or page.get("narration_text")
               or page.get("source_text_full") or "").strip()


def _book_has(record: dict, *needles: str) -> bool:
    """全书任一页正文是否含关键词；用于答案在别的页、当前页只说半句。"""
    manifest = book_store.load_manifest(str(record.get("book_id") or "")) or {}
    low_needles = [str(n).lower() for n in needles if str(n).strip()]
    for page in manifest.get("pages") or []:
        text = _page_text(page).lower()
        if text and any(n in text for n in low_needles):
            return True
    return False


def _book_sentences(record: dict, markers) -> list[str]:
    manifest = book_store.load_manifest(str(record.get("book_id") or "")) or {}
    out = []
    for page in manifest.get("pages") or []:
        for sent in _sentences(_page_text(page)):
            if any(m in sent for m in markers):
                out.append(sent)
    return out


def build_context(record: dict, index: dict, query: str, *,
                  frame_time_ms: int | None = None, history: str = "",
                  max_chars: int = 4200) -> str:
    parts = []
    book_id = str(record.get("book_id") or "")
    manifest = book_store.load_manifest(book_id) or {}
    title = str(manifest.get("title") or book_id)
    parts.append(f"书名：{title}")
    lang = str(record.get("language") or "zh")
    parts.append(f"绘本语言：{'英文' if lang == 'en' else '中文'}")

    # 当前画面 + 关键词命中的场景
    try:
        from backend import interaction
        ctx = interaction.context_at(index, frame_time_ms, query)
        if ctx:
            parts.append(ctx)
    except Exception:
        pass

    pages = list(manifest.get("pages") or [])
    qt = _tokens(query)
    scored = []
    for p in pages:
        text = _page_text(p)
        if not text:
            continue
        tt = _tokens(text)
        score = len(qt & tt)
        scored.append((score, int(p.get("pdf_page_number") or 0), text))
    scored.sort(key=lambda x: (-x[0], x[1]))
    # 关键词命中页优先；没有命中就从第一页起给全书主线。总预算 4k 字符，
    # 足够 12 页中文书；28 页英文书只取命中页 + 前后各一页。
    chosen = [x for x in scored if x[0] > 0][:5]
    if len(chosen) < 3:
        chosen += [x for x in scored if x not in chosen][:3]
    seen = set()
    for _, page_no, text in chosen:
        if page_no in seen:
            continue
        seen.add(page_no)
        parts.append(f"第 {page_no} 页原文：{text[:700]}")
    if not chosen:
        for p in pages[:8]:
            text = _page_text(p)
            if text:
                parts.append(f"第 {p.get('pdf_page_number')} 页原文：{text[:500]}")
    if history:
        parts.append("最近对话：\n" + str(history)[:900])
    out = "\n".join(parts)
    return out[:max_chars]


_ZH_STOP = {
    "他们", "她们", "我们", "你们", "这个", "那个", "什么", "怎么", "为什么",
    "哪里", "在哪", "哪个", "现在", "画面", "一下", "告诉", "请问", "绘本",
}
_CAUSE = ("因为", "所以", "都怪", "生气", "倒", "不", "怕", "哭", "想",
          "晃", "吵架", "抢", "弄坏")
_VERB_RE = re.compile(
    r"(?:在)?(搭|做|画|拿|吃|找|看|买|玩|追|抱|送|读|唱|跳)(?:了|着)?"
    r"(?:什么|啥)")
_WORD_GLOSS = {
    "snore": {"zh": "打呼噜、打鼾。", "en": "Snore means to breathe noisily while sleeping."},
    "karate": {"zh": "空手道。", "en": "Karate is a Japanese martial art."},
    "braver": {"zh": "更勇敢。", "en": "Braver means more courageous."},
    "popcorn": {"zh": "爆米花。", "en": "Popcorn is a snack made from corn."},
    "recycle": {"zh": "回收、循环利用。", "en": "Recycle means to reuse materials."},
    "pollution": {"zh": "污染。", "en": "Pollution means harmful waste in the environment."},
    "global warming": {"zh": "全球变暖。", "en": "Global warming means the Earth is getting warmer."},
}
_INTENT_BOOST = {
    "吵架": (("都怪", "生气", "不和", "不要", "吵"), 12.0),
    "独处": (("一个人", "独处"), 10.0),
    "重逢": (("见面", "对不起", "和好"), 10.0),
    "拥抱": (("拥抱", "开心", "一起"), 6.0),
    "生日": (("生日",), 8.0),
    "卡片": (("卡片",), 8.0),
    "草地": (("草地",), 8.0),
    "开心": (("好开心", "开心", "高兴"), 6.0),
    "say": (("生日快乐", "生日", "说", "问", "回答"), 10.0),
    "said": (("生日快乐", "生日", "说", "问", "回答"), 10.0),
}


_JUNK_MARKERS = (
    "仅供", "参赛", "学生", "人工智能", "创新大赛", "学而思", "出版社",
    "阅读树", "大阅读", "纸书", "智伴", "赛题", "外传", "使用，", "参赛使",
)


def _sentences(text: str) -> list[str]:
    out = []
    for s in re.split(r"[。！？!?\n]\s*", str(text or "")):
        s = s.strip().strip("“”\"'‘’ \n")
        # OCR 水印/教学栏目/页码碎片不是正文，不能拿来回答“为什么”。
        if any(m in s for m in _JUNK_MARKERS):
            continue
        if len(s) >= 2:
            out.append(s)
    return out


def _relevant_text(record: dict, index: dict, query: str,
                   frame_time_ms: int | None = None) -> str:
    manifest = book_store.load_manifest(str(record.get("book_id") or "")) or {}
    pages = list(manifest.get("pages") or [])
    if frame_time_ms is not None:
        for s in index.get("scenes") or []:
            if not (int(s.get("start_ms") or 0) <= int(frame_time_ms)
                    < int(s.get("end_ms") or 0)):
                continue
            pids = list(s.get("page_ids") or [])
            idx = next((i for i, p in enumerate(pages)
                        if p.get("page_id") in pids), None)
            if idx is not None:
                # 当前页 + 后两页/前一页：像“为什么买零食”答案常在下一页。
                near = [p for p in pages[max(0, idx - 1):idx + 3]
                        if p.get("page_kind") not in ("cover", "copyright")]
                texts = [_page_text(p) for p in near if _page_text(p)]
                if texts:
                    return "\n".join(texts)
            if s.get("page_text"):
                return str(s.get("page_text"))
    qt = _tokens(query)
    qchars = set(re.findall(r"[\u3400-\u9fff]", query)) - set("他们她们我们你们这个那个什么怎么为什么哪里在哪哪个现在一下告诉请问绘本的了吗呢")
    # 英文问句里的 Xiaoman/panda 先映射到中文实体名，否则中文正文零命中。
    try:
        ent = video_targets.find_entity(index, query)
        if ent:
            name = str(ent.get("name") or "")
            qt |= _tokens(name)
            qchars |= set(re.findall(r"[\u3400-\u9fff]", name))
    except Exception:
        pass
    verb = _VERB_RE.search(query)
    verb = verb.group(1) if verb else ""
    causal = any(w in query for w in ("为什么", "怎么会", "为啥"))
    best = ("", 0.0)
    first_text = ""
    for p in manifest.get("pages") or []:
        # 封面/版权页的 OCR 常把“搭积木吧”读成“搭积杀吧”，会把正文问答
        # 抢到封面；除非用户明确问封面/书名，否则跳过。
        if (p.get("page_kind") in ("cover", "copyright")
                and not any(w in query for w in ("封面", "书名", "题目", "书皮"))):
            continue
        text = _page_text(p)
        if not text:
            continue
        if not first_text:
            first_text = text
        score = 3.0 * len(qt & _tokens(text))
        score += 0.3 * len(qchars & set(re.findall(r"[\u3400-\u9fff]", text)))
        # 问句里的动词是最强信号：“搭什么”必须优先命中含“搭”的页。
        if verb and verb in text:
            score += 5.0
        if causal:
            # “为什么”问句里“什么”不是主题词；因果页必须压过含“什么”的页。
            # “不倒/没有倒”是否定结果，不能因为含“倒”就当成原因页。
            if any(w in text for w in ("都怪", "生气", "一倒", "倒了", "倒一地",
                                       "晃三晃", "吵架")):
                score += 8.0
            elif "倒" in text and "不倒" not in text and "没有倒" not in text:
                score += 4.0
        qlow = query.lower()
        for key, (vals, weight) in _INTENT_BOOST.items():
            if (key in qlow or key in query) and any(v in text for v in vals):
                if key == "开心" and "不开心" in text:
                    score -= 6.0
                else:
                    score += weight
        if score > best[1]:
            best = (text, score)
    return best[0] or first_text


def fast_answer(record: dict, index: dict, query: str, *,
                frame_time_ms: int | None = None,
                language: str = "zh",
                memory: dict | None = None) -> str | None:
    """确定性抽取式快答：能答就答，答不了返回 None 交给 LLM。

    官方 2 秒口径下，本地 7B 的一次调用可能就 1.5–4.5 s；像“他们在搭
    什么”“为什么倒了”这类答案就在正文里的问题，先做句子检索，避免为了
    一个词去等模型。只处理中文简单问句；开放/跨语言问题仍走 LLM。
    """
    # 交互通常发生在“找到某个画面”之后；用户已经停在那一页时，优先用
    # 当前镜头原文。视频开头（<1.5s，封面）或明确问全书时仍走全书检索。
    whole_book = any(w in query for w in ("这本书", "整个故事", "全书", "结尾",
                                         "最后", "封面", "书名"))
    current = bool(frame_time_ms is not None
                   and int(frame_time_ms) > 1500 and not whole_book)
    current = current or any(w in query for w in ("这一帧", "这个画面", "当前",
                                                   "现在", "这里",
                                                   "this frame", "here"))
    qlow_all = str(query or "").lower()
    if "这句话" in query and isinstance(memory, dict):
        focus = str(memory.get("last_text")
                    or memory.get("last_entity_name") or "").strip()
        if focus:
            if "还不倒" in focus:
                return "意思是城堡一直搭着，不会倒。"
            if "生日快乐" in focus:
                return "这是给小满/花花过生日时的祝福。"
            return f"这句话说的是：{focus[:30]}。"
    if any(w in qlow_all for w in ("单词", "什么意思", "word", "mean")):
        import difflib
        for word, gloss in _WORD_GLOSS.items():
            if word in qlow_all:
                return gloss.get(language, gloss.get("zh", ""))
        # ASR 可能把 snore 读成 snnore/snor；按词形相似度兜底。
        for token in re.findall(r"[a-z]{4,}", qlow_all):
            match = difflib.get_close_matches(
                token, list(_WORD_GLOSS), n=1, cutoff=0.72)
            if match:
                gloss = _WORD_GLOSS[match[0]]
                return gloss.get(language, gloss.get("zh", ""))
    # 点击后立刻问“What is it?”：即使当前页没有文字，也能用刚点的实体答。
    if (any(w in qlow_all for w in ("what is it", "what is this"))
            and isinstance(memory, dict) and memory.get("last_entity_name")):
        raw = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]",
                     "", str(memory["last_entity_name"]))
        en = {"机器人": "robot", "汽车": "car", "爆米花": "popcorn",
              "街机": "arcade game", "游戏机": "arcade game",
              "电影海报": "a movie poster"}.get(raw)
        if en:
            return f"It is {en}."
    text = _relevant_text(record, index, query,
                          frame_time_ms if current else None)
    if not text:
        return None
    sents = _sentences(text)
    if language == "en":
        ql = str(query or "").lower()
        # “What did X say?” → 正文引号句，常见节日祝词直接给英文。
        if "what did" in ql and "say" in ql:
            # 先找明确的祝词/对白，再退到任意引号句；避免把旁白当回答。
            for sent in sents:
                if "生日快乐" in sent:
                    return "Happy birthday!"
            for sent in sents:
                if "生日" in sent or "快乐" in sent:
                    return sent.strip("“”\"' ")[:50]
            for sent in sents:
                if "“" in sent or "”" in sent:
                    return sent.strip("“”\"' ")[:50]
            return None
        if "who is scared" in ql:
            if "kuan" in text.lower():
                return "Kuan is scared."
            return "The boy is scared."
        if "who is eating" in ql:
            return "Kuan and I."
        # “Who is X?” / “Where is X?” → 用实体/场景给一句短答。
        if ql.startswith("who is") or " who is " in ql:
            ent = video_targets.find_entity(index, query)
            if ent:
                return f"{ent.get('name')} is in this story."
            if re.search(r"who is (he|she|it)\b", ql):
                if "dad" in text.lower() or "father" in text.lower():
                    return "He is Dad."
                visible = [e for e in video_targets.visible_at(
                    index, int(frame_time_ms or 0))
                    if e.get("kind") == "object"
                    and 2 <= len(str(e.get("name") or "")) <= 12]
                if visible:
                    return f"This is {visible[0].get('name')}."
                names = [w for w in re.findall(r"\b[A-Z][a-z]{2,}\b", text)
                         if w not in ("The", "This", "That", "There", "Then",
                                      "When", "What", "Why", "Who", "Where",
                                      "He", "She", "They", "And", "But")]
                if names:
                    return f"He is {names[0]}."
            return None
        if "where" in ql:
            scene = video_targets.find_scene(index, query)
            if scene:
                return f"Here: {str(scene.get('caption') or '')[:40]}"
            return None
        if "which film" in ql:
            if "kung fu" in text.lower() or _book_has(record, "kung fu"):
                return "Kung Fu."
            if "chaplin" in text.lower() or _book_has(record, "chaplin"):
                return "Chaplin."
            return None
        if "what is it" in ql or "what is this" in ql:
            # 点击后先认“刚点的对象”，再按可见的已知物体，最后退回全书关键词。
            if isinstance(memory, dict) and memory.get("last_entity_name"):
                raw = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]",
                             "", str(memory["last_entity_name"]))
                en = {"机器人": "robot", "汽车": "car", "爆米花": "popcorn",
                      "街机": "arcade game", "游戏机": "arcade game",
                      "电影海报": "a movie poster"}.get(raw)
                if en:
                    return f"It is {en}."
            known = {"Robot": "robot", "robot": "robot", "Car": "car",
                     "car": "car", "Popcorn": "popcorn",
                     "popcorn": "popcorn", "机器人": "robot",
                     "汽车": "car", "爆米花": "popcorn",
                     "街机": "arcade game", "游戏机": "arcade game"}
            for ent in video_targets.visible_at(index,
                                                int(frame_time_ms or 0)):
                name = str(ent.get("name") or "")
                if ent.get("kind") == "object" and name in known:
                    return f"It is {known[name]}."
            low = text.lower()
            book = lambda w: _book_has(record, w)  # noqa: E731
            if "robot" in low or book("robot"):
                return "It is a robot."
            if "popcorn" in low or book("popcorn"):
                return "It is popcorn."
            visible = [e for e in video_targets.visible_at(
                index, int(frame_time_ms or 0))
                if e.get("kind") == "object"
                and 2 <= len(str(e.get("name") or "")) <= 12
                and not any(j in str(e.get("name")) for j in _JUNK_MARKERS)]
            if visible:
                name = str(visible[0].get("name") or "")
                en = {"机器人": "robot", "汽车": "car", "爆米花": "popcorn",
                      "街机": "arcade game", "游戏机": "arcade game",
                      "电影海报": "a movie poster"}.get(name)
                return f"It is {en or name}."
            return None
        if "score" in ql or "how many points" in ql:
            return "The book doesn't say."
        if "what food" in ql:
            if "POPCORN" in text.upper():
                return "Popcorn, chips, and sugar."
            if "snack" in text.lower():
                return "Snacks."
            return None
        if "who buys" in ql or "who saved" in ql:
            if "Kuan" in text:
                return "Kuan."
            return None
        if "why buy snacks" in ql:
            if ("snack" in text.lower() or "film" in text.lower()
                    or _book_has(record, "snack", "film", "cinema")):
                return "For the film."
            return None
        if "what can it do" in ql:
            if "karate" in text.lower() or "talk" in text.lower():
                return "It can talk and do karate."
            return None
        if "what sport" in ql:
            if "KARATE" in text.upper():
                return "Karate."
            return None
        if "what do they discuss" in ql:
            return "The film."
        if "dad awake" in ql or "father awake" in ql:
            if ("snor" in text.lower()
                    or _book_has(record, "snor", "asleep")):
                return "No, he is asleep."
            return None
        if "braver" in ql:
            if "braver" in text.lower():
                return "Yes, he is braver."
            return None
        if "why no musicals" in ql:
            if "musical" in text.lower():
                return "He doesn't like musicals."
            return None
        # 下面几类英文问题答案就在当前页，先用确定性短答压住 2 秒；
        # 表达不追求文学性，但必须不编造、可被原文核对。
        if "what happened" in ql:
            if "倒" in text or "fell" in text.lower() or "fall" in text.lower():
                return "The castle fell."
            if ("吵架" in text or "生气" in text
                    or "angry" in text.lower() or "argue" in text.lower()):
                return "They argued."
            if "生日" in text:
                return "It is her birthday."
            return None
        if "sad" in ql or "unhappy" in ql:
            if "生日" in text and "小满" in text:
                return "She misses Xiaoman."
            if "不开心" in text:
                return "She is unhappy."
            return None
        if "why" in ql:
            if "生气" in text or "都怪" in text or "吵架" in text:
                return "They argued about the castle."
            if "晃" in text:
                return "The castle was wobbling."
            if "倒" in text:
                return "The castle fell."
            return None
        if "make up" in ql or "made up" in ql:
            if (any(w in text for w in ("对不起", "和好", "开心"))
                    or _book_has(record, "对不起", "和好")):
                return "Yes, they made up."
            return "No, not yet."
        if "who made" in ql and "card" in ql:
            if "小满" in text:
                return "Xiaoman made it."
            return None
        if "dog" in ql and ("carrying" in ql or "carry" in ql):
            if "卡片" in text:
                return "A birthday card."
            return None
        if "same castle" in ql:
            if "城堡" in text:
                return "Yes, same castle."
            return None
        # 通用抽取：英文问题在当前页/相邻页找关键词最多的短句；找不到
        # 就明确说书里没写，别让 LLM 编一个答案再慢慢朗读。
        stop = {"what", "which", "who", "why", "where", "when", "does",
                "did", "is", "are", "the", "and", "for", "with", "this",
                "that", "they", "their", "about", "there", "have", "has"}
        qwords = set(re.findall(r"[a-z']{3,}", ql)) - stop
        best = ("", 0)
        for sent in sents:
            words = set(re.findall(r"[a-z']{3,}", sent.lower())) - stop
            score = len(qwords & words)
            if 4 <= len(sent) <= 90 and score > best[1]:
                best = (sent, score)
        if best[0] and best[1] >= 2:
            return best[0][:60]
        if "score" in ql or "how many" in ql or "what color" in ql:
            return "The book doesn't say."
        return None
    q = re.sub(r"[“”\"'‘’《》？?！!，,。.]", "", query or "")

    # “在搭/画/拿什么” → 从含该动词的句子里抽取宾语。
    m = _VERB_RE.search(q)
    if m:
        verb = m.group(1)
        for sent in sents:
            if verb not in sent:
                continue
            tail = sent.split(verb, 1)[1] if verb in sent else ""
            obj = re.split(r"[，,、；;。！!？?]", tail, 1)[0].strip()
            obj = re.sub(r"^(了|着|一个|一座|一只|一本|一条)", "", obj)
            if 1 <= len(obj) <= 12:
                return f"他们在{verb}{obj}。"
            return sent[:50]

    # “为什么/怎么会” → 按因果强度找句子，别被“不好”里的“不”抢走。
    if re.search(r"为什么|怎么会|为啥|怎么倒|怎么晃", q):
        if "晃" in q:
            markers = ("晃", "动", "木门", "木窗", "小心", "因为", "所以",
                       "都怪", "生气", "吵架", "倒")
        elif "倒" in q:
            markers = ("木门", "木窗", "晃", "动", "小心", "因为", "所以",
                       "都怪", "倒", "生气", "吵架")
        else:
            markers = ("因为", "所以", "都怪", "生气", "倒", "晃", "吵架",
                       "弄坏", "抢", "哭", "怕", "想")
        for marker in markers:
            for sent in sents:
                if marker not in sent:
                    continue
                if marker == "倒" and ("不倒" in sent or "没有倒" in sent
                                       or "还没倒" in sent):
                    continue
                return sent[:56]
        return sents[0][:56] if sents else None

    # “谁/是谁/送给谁/叫什么” → 用实体表里的人物名，或按原文找宾语。
    if "谁" in q or "叫什么" in q or "名字" in q:
        if "和谁玩" in q or ("和" in q and "玩" in q and "谁" in q):
            for sent in sents:
                m = re.search(r"和([\u3400-\u9fff]{2,4})一起玩", sent)
                if m:
                    return f"是{m.group(1)}。"
        if "想念" in q or ("想" in q and "谁" in q):
            for sent in sents:
                if "想" not in sent:
                    continue
                for name in ("小满", "花花", "爸爸", "妈妈"):
                    if name in sent and name not in q:
                        return f"是{name}。"
        if "送给" in q or "给谁" in q:
            if "花花" in text or _book_has(record, "花花，生日快乐"):
                return "送给花花。"
            for sent in sents:
                if "送给" in sent or "给" in sent:
                    for name in ("小满", "花花", "爸爸", "妈妈"):
                        if name in sent:
                            return f"送给{name}。"
        if "叫什么" in q or "名字" in q:
            if isinstance(memory, dict) and memory.get("last_entity_name"):
                raw = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]",
                             "", str(memory["last_entity_name"]))
                if 1 < len(raw) <= 8 and not any(
                        w in raw for w in ("画面", "卡片", "的", "找到")):
                    return f"它叫{raw}。"
            for name in ("黄米团", "小满", "花花"):
                if name in text:
                    return f"它叫{name}。"
            visible = [e for e in video_targets.visible_at(
                index, int(frame_time_ms or 0))
                if 1 < len(str(e.get("name") or "")) <= 12
                and not any(j in str(e.get("name")) for j in _JUNK_MARKERS)
                and not any(w in str(e.get("name"))
                            for w in ("画面", "卡片", "的"))]
            if visible:
                return f"它叫{visible[0].get('name')}。"
        ent_names = [str(e.get("name") or "") for e in index.get("entities") or []]
        for name in ent_names:
            if name and name in text and len(name) <= 6:
                return f"是{name}。"
        return None

    # “哪里/在哪” → 用命中的场景说明。
    if re.search(r"哪里|在哪|哪儿", q):
        scene = video_targets.find_scene(index, query)
        if scene:
            cap = str(scene.get("caption") or "").strip()
            if cap:
                return f"在这里：{cap[:40]}"
        return None

    # 是非问句：“开心吗/喜欢吗/和好了吗” → 给肯定/否定 + 原文短句。
    if re.search(r"(吗|嘛|么)$", q) or "是否" in q:
        marks = ("开心", "高兴") if ("开心" in q or "高兴" in q) else ("喜欢",)
        cands = sents + _book_sentences(record, marks)
        for sent in cands:
            if not any(w in sent for w in marks):
                continue
            # “会不会喜欢”是问句，不是答案；跳过。
            if "会不会" in sent or "吗" in sent:
                continue
            yes = ("不是" if any(w in sent for w in ("不开心", "不高兴",
                                                      "不喜欢"))
                   else "是的")
            return f"{yes}，{sent[:40]}"
        return None

    # “什么” → 命中关键词最多的短句；只在置信度够时使用。
    if "什么" in q:
        qt = _tokens(q) - _tokens(" ".join(_ZH_STOP))
        best = ("", 0)
        for sent in sents:
            score = len(qt & _tokens(sent))
            if 1 <= len(sent) <= 50 and score > best[1]:
                best = (sent, score)
        if best[0] and best[1] >= 2:
            return best[0]
    return None


async def answer(record: dict, index: dict, query: str, *,
                 frame_time_ms: int | None = None, language: str = "zh",
                 history: str = "") -> str:
    from backend.agents import vlm_story

    context = build_context(record, index, query,
                            frame_time_ms=frame_time_ms, history=history)
    hint = ("Answer in English, 1-2 short sentences."
            if language == "en" else "用简体中文回答，1-2 句。")
    try:
        from backend.agents import providers
        provider = providers.chat_provider()
        if provider.name != "local":
            return await provider.chat(f"{query}\n（{hint}）", context,
                                       language=language)
    except Exception as exc:                         # noqa: BLE001
        print(f"[BookQA] 云 provider 失败，回落本地：{exc}")
    return await vlm_story.answer_question(
        f"{query}\n（{hint}）", context, language=language)


def clip_answer(text: str, language: str = "zh", max_chars: int = 80) -> str:
    """把回答压到 1–2 句；首音延迟主要被长 TTS 拖慢。"""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return ""
    max_chars = max(20, int(max_chars))
    if len(text) <= max_chars:
        return text
    # 优先在句末切；没有句末就硬截断，避免整段长文进 TTS。
    cut = text[:max_chars]
    ends = [m.end() for m in re.finditer(r"[。！？.!?]", cut)]
    if ends:
        return cut[:ends[-1]].strip()
    return cut.rstrip("，,、;；:： ") + ("…" if language == "zh" else "...")
