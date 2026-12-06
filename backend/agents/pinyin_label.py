"""拼音注音：逐字取音 + 排版渲染（PIL 离屏出图）。

为什么需要：5–12 岁孩子识字量有限，绘本里超出识字范围的字要「拼音在上、汉字在下」。
投影端只能加光（README §8.4），所以这里不画深色底条，而是输出**透明底、只有字形**
的 RGBA 贴图；叠加时走加色混合（`compose(additive=True)`），纸面原样保留。

取音规则：
    pypinyin 逐字对齐（`lazy_pinyin(..., errors=lambda x: list(x))`），返回长度与原文一致；
    多音字按词组取音（长大 zhǎng dà / 长度 cháng dù / 银行 yín háng）；
    非汉字（标点、字母、数字）不注音，只占位。

三种呈现（都是拼音在上、汉字在下）：
    bar   底部注音条——不遮插画，适合直接叠在书页上
    page  整页教学卡片——按实际幅面联合选择每行字数、行数与字号，「识字 / 跟读」用
    grid  整屏识字格——不继承原书换行/版式，按最大可读字号铺满安全区
    ocr   原图逐字原位注音——走 annotate_inplace(image)：先用 ocr_text 拿行框、
          按字数比例横切成字级框，再把拼音贴到原印刷字正上方（annotate 的
          layout="ocr" 仍抛 NotImplementedError，避免误用成重排版式）

实测（本机，1228×907 安全区）：
    121 字（111 个汉字）：首次取音 + 联合排版约 0.3–0.5 s，仅开卡时执行一次；
    汉字 C:\\Windows\\Fonts\\msyh.ttc，拼音 calibri.ttf，pypinyin 0.55.0

环境变量：
    PINYIN_TONE   mark（声调符号 mā，默认）| number（数字调 ma1）
    PINYIN_FONT   汉字字体路径，默认使用系统安装的中文字体
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
PUNCT = set("，。！？；：、,.!?;:）)】」』…—～·“”‘’")
BREAK_AFTER = set("，。！？；,.;!?")        # 注音条：逗号也断行，读起来更短
SENTENCE_END = set("。！？!?")             # 教学卡片：只在句末断行，行更整齐
NO_LINE_START = set("得地了着过们么")       # 这些字不放到行首（「吹得」不能被拆开）

MARGIN = 80                    # 左右安全边距
BOTTOM = 76                    # 注音条距底边
MAX_HZ = {"bar": 64, "page": 150}   # page 是整幅卡，字要大字才像识字卡
HZ_COLOR = (255, 246, 224)     # 汉字：暖白，同 app/config.WARM_WHITE
PY_COLOR = (255, 212, 137)     # 拼音：琥珀，同 app/config.AMBER
PANEL_COLOR = (255, 212, 137, 16)

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)
PY_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
) + FONT_CANDIDATES
_FONTS: dict[int, object] = {}
_PY_FONTS: dict[int, object] = {}


def _default_tone() -> str:
    return os.getenv("PINYIN_TONE", "mark").strip().lower()


def font_path() -> Path | None:
    env = os.getenv("PINYIN_FONT")
    if env and Path(env).exists():
        return Path(env)
    for c in FONT_CANDIDATES:
        if Path(c).exists():
            return Path(c)
    return None


def _font(size: int):
    from PIL import ImageFont

    if size not in _FONTS:
        p = font_path()
        _FONTS[size] = (ImageFont.truetype(str(p), size) if p
                        else ImageFont.load_default())
    return _FONTS[size]


def _pinyin_font(size: int):
    from PIL import ImageFont

    if size not in _PY_FONTS:
        for candidate in PY_FONT_CANDIDATES:
            if Path(candidate).exists():
                _PY_FONTS[size] = ImageFont.truetype(candidate, size)
                break
        else:
            _PY_FONTS[size] = ImageFont.load_default()
    return _PY_FONTS[size]


# ---------------- 取音 ----------------

def tokens(text: str, tone: str | None = None) -> list[dict]:
    """逐字切分并注音：[{"char","pinyin"}]，pinyin 为 None 表示不注音。"""
    if not text:
        return []
    from pypinyin import Style, lazy_pinyin

    style = Style.TONE3 if (tone or _default_tone()) == "number" else Style.TONE
    parts = lazy_pinyin(text, style=style, errors=lambda x: list(x))
    if len(parts) != len(text):          # 兜底：拼音库偶尔不会逐字返回
        parts = []
        for ch in text:
            if HAN_RE.match(ch):
                one = lazy_pinyin(ch, style=style, errors=lambda x: list(x))
                parts.append(one[0] if one else ch)
            else:
                parts.append(ch)

    out = []
    for ch, py in zip(text, parts):
        out.append({"char": ch,
                    "pinyin": py if HAN_RE.match(ch) and py else None})
    return out


# ---------------- 拼读（点字朗读用） ----------------

_INITIALS = ("zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l",
             "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w")
# 整体认读音节不再拆，直接整读
_WHOLE = {"zhi", "chi", "shi", "ri", "zi", "ci", "si", "yi", "wu", "yu",
          "ye", "yue", "yuan", "yin", "ying", "yun", "yong"}

_INITIAL_HANZI = {
    "zh": "知", "ch": "吃", "sh": "诗", "b": "玻", "p": "坡", "m": "摸",
    "f": "佛", "d": "得", "t": "特", "n": "讷", "l": "勒", "g": "哥",
    "k": "科", "h": "喝", "j": "鸡", "q": "七", "x": "西", "r": "日",
    "z": "资", "c": "次", "s": "思", "y": "衣", "w": "乌",
}
_FINAL_HANZI = {
    "a": "啊", "o": "哦", "e": "鹅", "i": "衣", "u": "乌", "v": "迂",
    "ai": "哀", "ei": "诶", "ao": "熬", "ou": "欧", "an": "安", "en": "恩",
    "ang": "昂", "eng": "鞥", "ong": "翁", "ia": "呀", "ie": "耶", "iao": "腰",
    "iu": "优", "ian": "烟", "in": "因", "iang": "央", "ing": "英",
    "iong": "雍", "ua": "蛙", "uo": "窝", "uai": "歪", "ui": "威",
    "uan": "弯", "un": "温", "uang": "汪", "ueng": "翁", "ue": "约",
    "van": "冤", "vn": "晕",
}


def strip_tone(pinyin: str) -> str:
    """去掉声调符号/数字，ü 统一写成 v，方便按字母拼读。"""
    import unicodedata

    s = unicodedata.normalize("NFD", pinyin or "")
    # NFD 把 ü 拆成 u + 分音符；先把这组记成 v，再过滤其它声调符号
    s = s.replace("u\u0308", "v")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\d", "", s)
    return s.strip().lower()


def split_syllable(pinyin: str) -> tuple[str, str, str]:
    """拆成 (声母, 韵母, 整音节)；整体认读音节声母为空。"""
    base = strip_tone(pinyin)
    if not base:
        return "", "", ""
    if base in _WHOLE:
        return "", base, base
    for ini in _INITIALS:
        if base.startswith(ini) and len(base) > len(ini):
            return ini, base[len(ini):], base
    return "", base, base


def spell_syllable(pinyin: str, mode: str = "letters") -> str:
    """把音节变成可朗读的拼读串。

    letters: "zh，u，ang，zhuang"（最接近课堂拼读，但本机中文 TTS 读拉丁字母会静音）
    hanzi:   "知，乌，昂，zhuang"（TTS 读字母不准时用汉字近似声母/韵母）
    """
    ini, fin, whole = split_syllable(pinyin)
    if not whole:
        return ""
    if not ini:
        return whole
    if mode == "hanzi":
        ini_say = _INITIAL_HANZI.get(ini, ini)
        fin_say = _FINAL_HANZI.get(fin, fin)
        return f"{ini_say}，{fin_say}，{whole}"
    return f"{ini}，{fin}，{whole}"


def _default_spell_mode() -> str:
    return os.getenv("PINYIN_SPELL_MODE", "hanzi").strip().lower()


def spell_for_speech(char: str, pinyin: str, mode: str | None = None) -> str:
    """拼读串 → 中文 TTS 真能读出来的话术。

    实测：本机 Piper 中文音色读 "b，u，bu" 会直接静音（0.36 s、峰值 33，
    正常句峰值 9000+），孩子点字就"没声音"。这里把声母/韵母换成汉字近似，
    整音节换回**这个字本身**：布 → "布。玻，乌，布"。
    整体认读音节（zhi/yi/wu…）拆不开，只读这个字；近似缺失时同样退回读字，
    宁可少说也不出静音。
    """
    mode = mode or _default_spell_mode()
    spelled = spell_syllable(pinyin, mode=mode)
    if not spelled or not re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", spelled):
        return char
    parts = spelled.split("，")
    if len(parts) >= 3:
        return f"{char}。" + "，".join(parts[:-1] + [char])
    return spelled


# ---------------- 点字朗读：读准多音字 ----------------

_MONO: dict[str, bool] = {}          # 字 → 是否单音字（pypinyin 判定）
_HOMO: dict[str, str] | None = None  # 拼音（带调）→ 常用单音同音字


def _readings(char: str) -> list[str]:
    try:
        from pypinyin import Style, pinyin
        return list(pinyin(char, style=Style.TONE, heteronym=True)[0])
    except Exception:
        return []


def _is_single_reading(char: str) -> bool:
    if char not in _MONO:
        _MONO[char] = len(_readings(char)) <= 1
    return _MONO[char]


def _homophones() -> dict[str, str]:
    """拼音 → 常用单音同音字。

    只收词库里出现过的字（出现频次高的先占位），且只收**单音字**：
    多音字当同音字会再次读错，等于没修。构建约 0.03 s，按需触发一次。
    """
    global _HOMO
    if _HOMO is not None:
        return _HOMO
    try:
        from collections import Counter

        from pypinyin.phrases_dict import phrases_dict
        freq: Counter = Counter()
        for word in phrases_dict:
            freq.update(set(word))
        out: dict[str, str] = {}
        for ch, _n in freq.most_common():
            if not HAN_RE.match(ch) or not _is_single_reading(ch):
                continue
            readings = _readings(ch)
            if readings:
                out.setdefault(readings[0], ch)
        _HOMO = out
    except Exception:
        _HOMO = {}
    return _HOMO


def speak_for_char(char: str, pinyin: str, context: str = "") -> str:
    """点字朗读用：返回一个 TTS 读出来一定对得上这个拼音的词。

    多音字单读常读错（“长”在卡片上是 zhǎng，TTS 单读却念 cháng）。
    优先用**本页原文里的真词**锁音（长 → 长大）；没有词就退到单音同音字
    （长 → 掌），仍没有再退回单字。返回值不含拼音字母，避免 TTS 读拉丁字母。
    """
    if not char:
        return ""
    py = (pinyin or "").strip()
    if not py:
        return char
    if _is_single_reading(char):
        return char
    word = word_example(char, context)
    if word and _reading_in_word(char, word) == py:
        return word
    # 没有可用词时，若目标就是这个字的第一读音，直接读字：
    # pypinyin 会把“春”列出 chūn/chǔn 两个音，TTS 实际只读 chūn，
    # 这种情况不该被当成多音字换成生僻同音字。
    readings = _readings(char)
    if readings and readings[0] == py:
        return char
    return _homophones().get(py) or char


_TTS_LEX: dict[str, str] | None = None  # 字 → 本机 TTS 单独读这个字时的音节


def _tts_lexicon() -> dict[str, str]:
    """本机 piper 词库里单字的读音（长 → chang2）。

    pypinyin 的首音不等于 TTS 的默认音：词库把“长”标成 cháng，卡片上却是
    zhǎng。要保证“读音叫做长”真念 zhǎng，必须对齐 TTS 自己用的词库。
    词库缺失时返回空，调用方退回 pypinyin 判断。
    """
    global _TTS_LEX
    if _TTS_LEX is not None:
        return _TTS_LEX
    _TTS_LEX = {}
    try:
        from backend.agents.tts_cpu import model_dir
        path = model_dir() / "lexicon.txt"
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                # 词条行首是汉字，单字行第二列一定是空格；先按这个跳过词组，
                # 2 MB 词库约 0.02 s 读完（逐行 split 要 1 s，会卡住点字）。
                if (len(line) < 4 or line[1] != " "
                        or not HAN_RE.match(line[0])):
                    continue
                parts = line.split()
                if len(parts) >= 4:
                    # 单字行：字 声母 韵母 声调 _ → zhang3
                    _TTS_LEX.setdefault(parts[0], "".join(parts[1:-1]))
    except Exception:
        pass
    return _TTS_LEX


def _tone3(char: str, pinyin: str) -> str:
    """带调拼音 → 数字声调（zhǎng → zhang3），与 TTS 词库对齐。"""
    try:
        from pypinyin import Style, pinyin as get
        marked = list(get(char, style=Style.TONE, heteronym=True)[0])
        numbered = list(get(char, style=Style.TONE3, heteronym=True)[0])
        i = marked.index(pinyin)
        return numbered[i] if i < len(numbered) else ""
    except Exception:
        return ""


def _syllable_for(char: str, pinyin: str) -> str:
    """单独念这个字：返回一个 TTS 一定读对的单字。

    先查本机 TTS 词库认不认这个音；不认就换同音单音字（长 zhǎng → 掌）。
    孩子听到的音不变；返回值只用于语音，不用于屏幕文字。
    """
    py = (pinyin or "").strip()
    if not py:
        return char
    lex = _tts_lexicon()
    if lex:
        want = _tone3(char, py)
        if not want or lex.get(char) == want:
            return char
    else:
        readings = _readings(char)
        if _is_single_reading(char) or (readings and readings[0] == py):
            return char
    return _homophones().get(py) or char


def _reading_in_word(char: str, word: str) -> str:
    """词里这个字实际会读成什么（按词组上下文取音）。"""
    try:
        from pypinyin import Style, lazy_pinyin
        parts = lazy_pinyin(word, style=Style.TONE,
                            errors=lambda x: list(x))
        i = word.find(char)
        return parts[i] if 0 <= i < len(parts) else ""
    except Exception:
        return ""


# ---------------- 字→词（点字组词教学用） ----------------

_WORD_PHRASES: set[str] | None = None
_WORD_STOP = set("的了着过们么吗呢吧啊呀哦啦嘛呗")   # 虚词/语气词不组教学词
# 词库缺词时放宽到相邻两字，但另一字若是高频虚词/连接词，多半只是跨词碎片
# （“大和尚”曾被切成“大和”教给孩子）；这类候选宁可退回“这是大字”。
_LOOSE_STOP = set("和与及或的了着过们么吗呢吧啊呀哦啦嘛呗"
                  "在是有个这那很都也就又还把被让给对从向到为以而但却是")


def _word_lexicon() -> set[str]:
    """复用 pypinyin 自带词库做"是不是真词"的判据：零新依赖、不会教出假词。

    只取双字词。该库偏向多音字词条，覆盖不全——找不到就返回空，
    宁可不组词，也不猜一个像"小和"这样看似成词、实则不是的组合。
    """
    global _WORD_PHRASES
    if _WORD_PHRASES is None:
        try:
            from pypinyin.phrases_dict import phrases_dict
            _WORD_PHRASES = {w for w in phrases_dict
                             if len(w) == 2 and all(HAN_RE.match(c) for c in w)}
        except Exception:
            _WORD_PHRASES = set()
    return _WORD_PHRASES


def word_example(char: str, text: str) -> str:
    """从孩子正在读的这页原文里，找一个含 char 的双字教学词。

    纯本地扫描：候选词必须真实存在于词库（_word_lexicon），两字都不是虚词。
    优先取 char 在前的组合（汉语偏正/动宾更常见），再取 char 在后。
    找不到返回 ""——调用方据此决定是否组词，绝不教假词。
    """
    if not char or not text or not HAN_RE.match(char):
        return ""
    lex = _word_lexicon()
    if not lex:
        return ""
    n = len(text)
    for i, ch in enumerate(text):
        if ch != char:
            continue
        for a, b in ((i, i + 1), (i - 1, i)):
            if a < 0 or b >= n:
                continue
            w = text[a:b + 1]
            if w in lex and w[0] not in _WORD_STOP and w[1] not in _WORD_STOP:
                return w
    return ""


def _adjacent_word(char: str, text: str, pinyin: str) -> str:
    """词库缺词时的退路：多音字取原文里相邻的双字组合，读音必须对得上。

    pypinyin 词库偏多音字词条，“中间”“春天”这类常用词未必收录。只对
    多音字放宽到“相邻两字”：单音字不需要靠词锁音，宁可不组词也不猜词。
    """
    if not char or not text or not pinyin or _is_single_reading(char):
        return ""
    n = len(text)
    for i, ch in enumerate(text):
        if ch != char:
            continue
        for a, b in ((i, i + 1), (i - 1, i)):
            if a < 0 or b >= n:
                continue
            w = text[a:b + 1]
            if (all(HAN_RE.match(c) for c in w)
                    and w[0] not in _LOOSE_STOP and w[1] not in _LOOSE_STOP
                    and _reading_in_word(char, w) == pinyin):
                return w
    return ""


def _lesson_word(char: str, pinyin: str = "", context: str = "") -> str:
    """话术用的本页真词；没有读音对得上的词就返回 ""。"""
    word = word_example(char, context)
    if not word:
        word = _adjacent_word(char, context, pinyin)
    if word and (not pinyin or _reading_in_word(char, word) == pinyin):
        return word
    return ""


def lesson_sentence(char: str, pinyin: str = "", context: str = "") -> str:
    """识字卡点字话术：“这是中间的中，读音叫做中。”

    先在本页原文里找含这个字的真词，用词把字和读音带出来；找不到词时
    退回“这是中字，读音叫做中。”。整句不含拼音字母，避免 TTS 念字母。
    """
    if not char:
        return ""
    py = (pinyin or "").strip()
    word = _lesson_word(char, py, context)
    if word:
        return f"这是{word}的{char}，读音叫做{char}。"
    return f"这是{char}字，读音叫做{char}。"


def lesson_speech(char: str, pinyin: str = "", context: str = "") -> str:
    """话术的 TTS 文本：把目标字换成 TTS 一定读对的单音字。

    “这是长大的长”末尾的“长”会被本机 piper 按默认音读成 cháng；换成同音
    “掌”后听到的仍是 zhǎng。屏幕提示仍显示“长 zhǎng”，不受影响。
    """
    if not char:
        return ""
    py = (pinyin or "").strip()
    tok = _syllable_for(char, py)
    if tok == char:
        return lesson_sentence(char, py, context)
    word = _lesson_word(char, py, context)
    if word:
        return f"这是{word.replace(char, tok)}的{tok}，读音叫做{tok}。"
    return f"这是{tok}字，读音叫做{tok}。"


# ---------------- 断行 ----------------

def _auto_per_line(toks: list[dict]) -> int:
    n = sum(1 for t in toks if t["char"].strip())
    return max(4, -(-max(n, 1) // 3))


def wrap_tokens(toks: list[dict], per_line: int = 7,
                sentence_only: bool = False) -> list[list[dict]]:
    """按字数折行；标点跟住前一个字，不在行首出现。

    sentence_only=True 时只在句末（。！？）提前断行——整页卡片要行齐；
    注音条则允许逗号处断开，横条更短、更像字幕。
    """
    per_line = max(2, int(per_line))
    brk = SENTENCE_END if sentence_only else BREAK_AFTER
    lines: list[list[dict]] = []
    cur: list[dict] = []
    for tok in toks:
        ch = tok["char"]
        if ch == "\n":
            if cur:
                lines.append(cur)
            cur = []
            continue
        if ch.isspace():
            continue
        if len(cur) >= per_line and ch not in PUNCT:
            carry = []
            if ch in NO_LINE_START and len(cur) > 2 and cur[-1]["char"] not in PUNCT:
                carry.append(cur.pop())       # 「吹 / 得」改为上一行少一字，下行保留「吹得」
            lines.append(cur)
            cur = carry
        cur.append(tok)
        if ch in brk and len(cur) >= max(2, per_line // 2):
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    return _balance(lines)


def _balance(lines: list[list[dict]], rounds: int = 24) -> list[list[dict]]:
    """末行太短就从上一行末尾挪字过来，避免出现「上跑，」这种孤行。"""
    for _ in range(rounds):
        if len(lines) < 2:
            break
        a, b = lines[-2], lines[-1]
        if len(a) <= len(b) + 1 or len(a) <= 2:
            break
        moved = a[-1]
        if moved["char"] in PUNCT or b[0]["char"] in PUNCT:
            break
        if moved["char"] in NO_LINE_START:
            break
        b.insert(0, a.pop())
    return [ln for ln in lines if ln]


def wrap(text: str, per_line: int = 7) -> list[str]:
    """折行后的纯文本行（调试 / 单测用）。"""
    return ["".join(t["char"] for t in line)
            for line in wrap_tokens(tokens(text), per_line)]


# ---------------- 排版 ----------------

@dataclass
class Glyph:
    char: str
    pinyin: str | None
    box: tuple[int, int, int, int] = (0, 0, 0, 0)   # x, y, w, h（汉字区）


@dataclass
class Annotation:
    text: str
    layout: str
    size: tuple[int, int]
    image: object                     # PIL.Image.Image（RGBA，透明底）
    glyphs: list[Glyph] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    font_size: int = 0
    pinyin_size: int = 0

    def glyph_at(self, x: float, y: float) -> Glyph | None:
        for g in self.glyphs:
            gx, gy, gw, gh = g.box
            if gx <= x <= gx + gw and gy <= y <= gy + gh:
                return g
        return None

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "layout": self.layout,
            "size": list(self.size),
            "lines": self.lines,
            "font_size": self.font_size,
            "pinyin_size": self.pinyin_size,
            "glyphs": [{"char": g.char, "pinyin": g.pinyin,
                        "box": list(g.box)} for g in self.glyphs],
        }


def _line_cells(line: list[dict], hz_font, py_font, gap: float):
    """一行内的横向位置：整行统一字距（教材那样等距），标点只占半格。

    逐字取宽会让「的 耳朵 吹得」这种宽窄不一的拼音把字距拉开，看着散；
    取本行最宽的一格统一，再把标点压到 0.55 格。
    """
    need = 0.0
    for tok in line:
        py = tok["pinyin"] or ""
        if not py and tok["char"] in PUNCT:
            continue
        need = max(need, hz_font.getlength(tok["char"]),
                   py_font.getlength(py) if py else 0.0)
    cell = need + gap
    cells, x = [], 0.0
    for tok in line:
        if not tok["pinyin"] and tok["char"] in PUNCT:
            cw = cell * 0.55
        else:
            cw = cell
        cells.append((x, cw, tok))
        x += cw
    return cells, x


def _measure_layout(lines: list[list[dict]], hz_size: int, layout: str,
                    width: int, height: int, title: str | None,
                    hint: str | None) -> dict:
    py_size = max(11, int(hz_size * 0.36))
    hz_font, py_font = _font(hz_size), _pinyin_font(py_size)
    gap = hz_size * 0.16
    laid = [_line_cells(line, hz_font, py_font, gap) for line in lines]
    line_w = max(w for _, w in laid) - gap
    page = layout == "page"
    py_h = py_size * (1.20 if page else 1.30)
    line_h = py_h + hz_size * 1.12 if page else py_h + hz_size * 1.14
    vgap = hz_size * (0.24 if page else 0.46)
    block_h = line_h * len(laid) + vgap * (len(laid) - 1)
    title_size = max(22, int(hz_size * 0.44))
    hint_size = max(18, int(hz_size * 0.36))
    border_res = 36 if page else 0
    top_res = max(border_res, 48 + title_size * 1.35 + 24 if title else 0)
    bot_res = max(border_res, hint_size * 1.30 + 60 if hint else 0)
    avail = max(1.0, height - top_res - bot_res)
    height_limit = avail if page else height * 0.62
    margin = 36 if page else MARGIN
    usable = max(160, width - 2 * margin)
    return {
        "hz_size": hz_size, "py_size": py_size, "hz_font": hz_font,
        "py_font": py_font, "gap": gap, "laid": laid, "line_w": line_w,
        "py_h": py_h, "line_h": line_h, "vgap": vgap, "block_h": block_h,
        "title_size": title_size, "hint_size": hint_size, "top_res": top_res,
        "bot_res": bot_res, "avail": avail,
        "fits": block_h <= height_limit and line_w <= usable + 4,
    }


def _fit_layout(lines: list[list[dict]], layout: str,
                width: int, height: int, title: str | None,
                hint: str | None) -> dict:
    best = _measure_layout(lines, 16, layout, width, height, title, hint)
    lo, hi = 17, MAX_HZ[layout]
    while lo <= hi:
        size = (lo + hi) // 2
        metrics = _measure_layout(lines, size, layout, width, height, title, hint)
        if metrics["fits"]:
            best = metrics
            lo = size + 1
        else:
            hi = size - 1
    return best


def _auto_page_layout(toks: list[dict], width: int, height: int,
                      title: str | None, hint: str | None):
    n = sum(1 for t in toks if t["char"].strip())
    upper = max(4, n)
    candidates = set(range(4, min(upper, 40) + 1))
    candidates.add(max(4, -(-max(n, 1) // 3)))
    best = None
    for per in sorted(candidates):
        lines = wrap_tokens(toks, per, sentence_only=True)
        metrics = _fit_layout(lines, "page", width, height, title, hint)
        punct_end = sum(1 for ln in lines if ln[-1]["char"] in PUNCT) / len(lines)
        score = (metrics["fits"], metrics["hz_size"], -abs(len(lines) - 3),
                 punct_end, -per)
        if best is None or score > best[0]:
            best = (score, lines, metrics)
    return best[1], best[2]


# ---------------- 整屏识字格 ----------------

GRID_MAX_COLS = 22
GRID_PAD = 36
GRID_MIN_HZ = 44        # 识字卡最小可读字号：低于它宁可分页，也不缩成蚂蚁字
GRID_MAX_PAGES = 4      # 一页书最多拆 4 张卡，再多说明这页不适合整页认字


@lru_cache(maxsize=4096)
def _ink_metrics(font, text: str):
    # 同一字/拼音会在每次试排的列数与分页中反复测量。
    _, top, _, bottom = font.getbbox(text)
    return font.getlength(text), top, bottom


def _grid_cell(chars: list[dict], cols: int, hz_size: int,
               width: int, height: int, pad: int = GRID_PAD) -> dict:
    """一档字号的格子度量：全卡统一格子宽，字/拼音都在格内居中。

    格子高必须按**真实字墨**算：汉字实际墨高（含上下探出的笔画）常比字号
    大 10–20%，旧实现按字号估高，紧排版时最后一行的字会被画到图外（现场
    反馈"有些字被裁切"）。这里用 getbbox 量出墨顶/墨底，再据此定格子高。
    """
    # 拼音是给孩子跟读用的，太小就失去意义；现场反馈要求明显大于旧 0.36。
    py_size = max(12, int(hz_size * 0.48))
    hz_font, py_font = _font(hz_size), _pinyin_font(py_size)
    gap = hz_size * 0.24
    cell_w = 0.0
    hz_top = hz_bot = py_top = py_bot = 0
    for tok in chars:
        ch, py = tok["char"], tok["pinyin"] or ""
        advance, top, bottom = _ink_metrics(hz_font, ch)
        cell_w = max(cell_w, advance)
        hz_top, hz_bot = min(hz_top, top), max(hz_bot, bottom)
        if py:
            advance, top, bottom = _ink_metrics(py_font, py)
            cell_w = max(cell_w, advance)
            py_top, py_bot = min(py_top, top), max(py_bot, bottom)
    cell_w += gap
    py_h = max(py_size * 1.18, py_bot - py_top)
    hz_h = hz_bot - hz_top
    cell_h = py_h + hz_h + hz_size * 0.10      # 底部留一点呼吸位
    row_gap = hz_size * 0.20
    rows = -(-len(chars) // cols)
    need_w = cell_w * cols
    need_h = cell_h * rows + row_gap * max(0, rows - 1)
    return {
        "fits": (need_w <= width - 2 * pad
                 and need_h <= height - 2 * GRID_PAD),
        "cell_w": cell_w, "cell_h": cell_h, "row_gap": row_gap,
        "py_h": py_h, "hz_font": hz_font, "py_font": py_font,
        "py_size": py_size, "rows": rows, "need_w": need_w, "need_h": need_h,
        # 墨迹相对绘制原点的上下偏移：渲染时把墨顶对齐到分配到的像素带
        "hz_top": hz_top, "py_top": py_top,
    }


def _grid_best(chars: list[dict], width: int, height: int,
               pad: int = GRID_PAD):
    """枚举列数与字号，返回可读性最好的一档：(cols, hz_size, metrics)。

    列数上限不再卡死 14：长文用更多列换更少的行，字号才能跟着变大，
    否则整页 200 多字会被压成 20 px、只占安全区中间一条窄栏。
    """
    n = len(chars)
    if n == 0:
        return None
    best = None
    for cols in range(1, min(n, GRID_MAX_COLS) + 1):
        lo, hi = 14, MAX_HZ["page"]
        found = None
        while lo <= hi:
            size = (lo + hi) // 2
            m = _grid_cell(chars, cols, size, width, height, pad)
            if m["fits"]:
                found = (size, m)
                lo = size + 1
            else:
                hi = size - 1
        if found is None:
            continue
        size, m = found
        usable_w = width - 2 * pad
        usable_h = height - 2 * GRID_PAD
        fill = (m["need_w"] * m["need_h"]) / max(1.0, usable_w * usable_h)
        empty = m["rows"] * cols - n
        score = (size, round(fill, 3), -empty, -abs(m["rows"] - cols))
        if best is None or score > best[0]:
            best = (score, cols, size, m)
    if best is None:
        return None
    _, cols, size, m = best
    m.update({"cols": cols, "hz_size": size, "pad": pad})
    return cols, size, m


def _grid_layout(chars: list[dict], width: int, height: int,
                 pad: int = GRID_PAD):
    """整屏识字格：忽略原书换行与版式，选最大可读字号铺满整幅。

    列数 1..22 全枚举，每档再二分字号；打分先比字号，再比填充率、空位、
    行列接近方阵。孩子看到的是均匀字格，而不是原书那种长短不齐的排版。
    """
    n = len(chars)
    if n == 0:
        raise ValueError("没有可注音的文字")
    found = _grid_best(chars, width, height, pad)
    if found is None:
        cols = min(n, GRID_MAX_COLS)
        metrics = _grid_cell(chars, cols, 14, width, height, pad)
        metrics.update({"cols": cols, "hz_size": 14, "pad": pad})
    else:
        _cols, _size, metrics = found
    cols = metrics["cols"]
    lines = [chars[i * cols:(i + 1) * cols]
             for i in range(metrics["rows"])]
    return lines, metrics


def _split_chunks(chars: list[dict], pages: int) -> list[list[dict]]:
    """均分成 pages 段，并尽量把断点挪到标点后，避免第二个字就换页。

    只向前挪（不超过原定字数），因此仍受每页容量约束。
    """
    n = len(chars)
    if pages <= 1:
        return [chars]
    tol = max(2, n // (pages * 10))
    bounds = [0]
    for k in range(1, pages):
        target = round(n * k / pages)
        low = max(bounds[-1] + 1, target - tol)
        cut = target
        for j in range(target, low - 1, -1):
            if chars[j - 1]["char"] in PUNCT:
                cut = j
                break
        bounds.append(cut)
    bounds.append(n)
    return [chars[a:b] for a, b in zip(bounds, bounds[1:]) if b > a]


def grid_pages(text: str, size: tuple[int, int],
               min_hz: int = GRID_MIN_HZ, max_pages: int = GRID_MAX_PAGES,
               side_pad: int = 0):
    """把整页文字拆成 1..max_pages 张识字卡（页字符列表 + 共享度量）。

    选页规则：在汉字字号不低于 min_hz 的前提下用最少页数；只有一页实在
    放不下时才拆第二页。所有页共用同一套格宽/字号，翻页时字不会忽大忽小。
    side_pad 给左右翻页按钮留空档，避免按钮压在字格上。
    """
    text = re.sub(r"\s+", "", text or "")
    toks = tokens(text)
    chars = [t for t in toks if t["char"].strip()]
    if not chars or not any(t["pinyin"] for t in toks):
        raise ValueError("没有可注音的文字")
    width, height = int(size[0]), int(size[1])
    pad = GRID_PAD + int(side_pad)
    n = len(chars)
    best = None
    for pages in range(1, max_pages + 1):
        chunks = _split_chunks(chars, pages)
        found = [_grid_best(c, width, height, pad) for c in chunks]
        if any(f is None for f in found):
            continue
        # 同一套格子：取最难排的那页（字号最小）的度量，其余页必然放得下
        metrics = min((f[2] for f in found), key=lambda m: m["hz_size"])
        best = (chunks, metrics)
        if metrics["hz_size"] >= min_hz:
            break
    if best is None:
        raise ValueError("没有可注音的文字")
    return best


def _render_grid(chars: list[dict], width: int, height: int,
                 metrics: dict | None = None):
    from PIL import Image, ImageDraw

    if metrics is None:
        lines, metrics = _grid_layout(chars, width, height)
    else:
        # 分页共用度量：行数按本页实际字数重算，最后一页可以不满
        lines = [chars[i * metrics["cols"]:(i + 1) * metrics["cols"]]
                 for i in range(-(-len(chars) // metrics["cols"]))]
    cols = metrics["cols"]
    hz_size, py_size = metrics["hz_size"], metrics["py_size"]
    cell_w, cell_h = metrics["cell_w"], metrics["cell_h"]
    row_gap, py_h = metrics["row_gap"], metrics["py_h"]
    hz_font, py_font = metrics["hz_font"], metrics["py_font"]
    hz_top, py_top = metrics["hz_top"], metrics["py_top"]
    rows = len(lines)
    # 占满安全区：字格略放宽/放高（有上限），避免整块字缩在中间
    pad = int(metrics.get("pad", GRID_PAD))
    usable_w = width - 2 * pad
    usable_h = height - 2 * GRID_PAD
    if cols > 1 and cell_w * cols < usable_w:
        cell_w = min(cell_w * 1.18, usable_w / cols)
    if rows > 1:
        block_h = cell_h * rows + row_gap * (rows - 1)
        if block_h < usable_h:
            row_gap += min((usable_h - block_h) / (rows - 1), hz_size * 0.55)
    block_w = cell_w * cols
    block_h = cell_h * rows + row_gap * max(0, rows - 1)
    left = (width - block_w) / 2
    top = (height - block_h) / 2
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    glyphs: list[Glyph] = []
    for i, tok in enumerate(chars):
        r, c = divmod(i, cols)
        cx = left + c * cell_w
        cy = top + r * (cell_h + row_gap)
        ch, py = tok["char"], tok["pinyin"]
        if py:
            pw = py_font.getlength(py)
            draw.text((cx + (cell_w - pw) / 2, cy - py_top), py,
                      font=py_font, fill=PY_COLOR)
        chw = hz_font.getlength(ch)
        draw.text((cx + (cell_w - chw) / 2, cy + py_h - hz_top), ch,
                  font=hz_font, fill=HZ_COLOR)
        if py:
            # 整格都可点：孩子指拼音或指字都应命中同一字，不能只认汉字框。
            bx = max(0, int(cx))
            by = max(0, int(cy))
            glyphs.append(Glyph(
                char=ch, pinyin=py,
                box=(bx, by, min(int(cell_w), width - bx),
                     min(int(cell_h), height - by))))
    return Annotation(
        text="".join(t["char"] for t in chars), layout="grid",
        size=(width, height), image=img, glyphs=glyphs,
        lines=["".join(t["char"] for t in ln) for ln in lines],
        font_size=hz_size, pinyin_size=py_size)


def render_grid(chars: list[dict], size: tuple[int, int], metrics: dict):
    """按 grid_pages 给出的共享度量渲染其中一页（供翻页复用）。"""
    return _render_grid(chars, int(size[0]), int(size[1]), metrics)


def annotate(text: str, layout: str = "bar", per_line: int | None = None,
             size: tuple[int, int] = (1920, 1080), tone: str | None = None,
             hint: str | None = None, panel: bool = True,
             title: str | None = None) -> Annotation:
    """把一段文字排成注音图（RGBA 透明底）。"""
    from PIL import Image, ImageDraw

    if layout == "ocr":
        raise NotImplementedError(
            "原图逐字原位注音不走这个入口，请用 annotate_inplace(image)："
            "它先用 ocr_text 拿到每个字的框，再把拼音贴到字框正上方")
    if layout not in ("bar", "page", "grid"):
        raise ValueError(f"未知版式：{layout}")

    if layout == "grid":
        # 识字卡不继承原书版式：OCR 的换行/缩进/空格全部压平，只留字与标点。
        text = re.sub(r"\s+", "", text or "")
    toks = tokens(text, tone=tone)
    if not any(t["pinyin"] for t in toks):
        raise ValueError("没有可注音的文字")

    width, height = int(size[0]), int(size[1])
    if layout == "grid":
        chars = [t for t in toks if t["char"].strip()]
        if not chars:
            raise ValueError("没有可注音的文字")
        return _render_grid(chars, width, height)
    if layout == "page" and per_line is None:
        lines, metrics = _auto_page_layout(toks, width, height, title, hint)
    else:
        per_line = max(2, int(per_line or _auto_per_line(toks)))
        lines = wrap_tokens(toks, per_line, sentence_only=(layout == "page"))
        metrics = _fit_layout(lines, layout, width, height, title, hint)
    hz_size, py_size = metrics["hz_size"], metrics["py_size"]
    hz_font, py_font = metrics["hz_font"], metrics["py_font"]
    gap, laid = metrics["gap"], metrics["laid"]
    line_w, py_h = metrics["line_w"], metrics["py_h"]
    line_h, vgap = metrics["line_h"], metrics["vgap"]
    block_h, avail = metrics["block_h"], metrics["avail"]
    title_size, hint_size = metrics["title_size"], metrics["hint_size"]
    top_res, bot_res = metrics["top_res"], metrics["bot_res"]

    if layout == "page":
        # 在「标题下沿 → 提示上沿」之间垂直居中
        top = top_res + max(0.0, (avail - block_h) / 2)
    else:
        top = height - (BOTTOM + (36 if hint else 0)) - block_h
    left = (width - line_w) / 2

    # 半透明底色必须画在独立图层再合成：PIL 的 ImageDraw 在 RGBA 上是直接覆盖
    # 像素（不按 alpha 混合），直接画会把底条画成实心色块、把拼音淹没
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    deco = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(deco)
    if panel and layout == "bar":
        ddraw.rounded_rectangle(
            [left - 44, top - 30, left + line_w + 44, top + block_h + 24],
            radius=30, fill=PANEL_COLOR)
    if layout == "page":
        ddraw.rounded_rectangle([36, 36, width - 36, height - 36],
                                radius=30, outline=(255, 212, 137, 64), width=3)
    if title:
        tf = _font(title_size)
        ddraw.text((MARGIN, 48), title, font=tf, fill=(255, 212, 137, 175))
    if hint:
        f = _font(hint_size)
        tw = f.getlength(hint)
        ddraw.text(((width - tw) / 2, height - bot_res + 8), hint,
                   font=f, fill=(255, 212, 137, 150))
    img = Image.alpha_composite(img, deco)
    draw = ImageDraw.Draw(img)

    glyphs: list[Glyph] = []
    for i, (cells, w) in enumerate(laid):
        y = top + i * (line_h + vgap)
        x0 = (width - (w - gap)) / 2          # 去掉末格尾部的 gap，真正居中
        for cx, cw, tok in cells:
            ch, py = tok["char"], tok["pinyin"]
            if py:
                pw = py_font.getlength(py)
                draw.text((x0 + cx + (cw - pw) / 2, y), py,
                          font=py_font, fill=PY_COLOR)
            chw = hz_font.getlength(ch)
            draw.text((x0 + cx + (cw - chw) / 2, y + py_h), ch,
                      font=hz_font, fill=HZ_COLOR)
            if py:
                bx = max(0, int(x0 + cx))
                by = max(0, int(y + py_h - 4))
                glyphs.append(Glyph(
                    char=ch, pinyin=py,
                    box=(bx, by, min(int(cw), width - bx),
                         min(int(hz_size * 1.12), height - by))))

    return Annotation(text=text, layout=layout, size=(width, height), image=img,
                      glyphs=glyphs, lines=["".join(t["char"] for t in ln)
                                            for ln in lines],
                      font_size=hz_size, pinyin_size=py_size)


# ---------------- 原图逐字原位 ----------------

def annotate_inplace(image, tone: str | None = None, min_score: float = 0.45,
                     ratio: float = 0.50, max_pt: int = 44) -> Annotation:
    """小学注音教材那样：拼音贴在**原印刷字**正上方，位置来自 OCR 字框。

    image 可以是路径或 PIL.Image；返回的 Annotation 里 glyphs 的 box 就是原图坐标，
    点字朗读直接用。没有 OCR 到字、或整页没汉字时抛 ValueError / RuntimeError。
    """
    from PIL import Image, ImageDraw

    from . import ocr_text

    base = Image.open(image).convert("RGB") if isinstance(image, (str, Path)) \
        else image.convert("RGB")
    rows = ocr_text.lines(base, min_score=min_score)
    if not rows:
        raise ValueError("整页没识别到文字")

    img = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    glyphs: list[Glyph] = []
    for row in rows:
        toks = tokens(row["text"], tone=tone)      # 按整行取音，多音字才有上下文
        for tok, cell in zip(toks, row["chars"]):
            py, (x, y, w, h) = tok["pinyin"], cell["box"]
            if not py:
                continue
            size = max(9, min(max_pt, int(h * ratio)))
            f = _pinyin_font(size)
            # 拼音比字宽时缩字号，宁可小一点也不让相邻字的拼音压在一起
            while size > 9 and f.getlength(py) > w * 0.95:
                size -= 1
                f = _pinyin_font(size)
            ty = y - int(size * 1.02)                  # 贴在字框上沿之外
            if ty < 0:                                 # 顶行没余量就压进字内顶部
                ty = y + 1
            tw = f.getlength(py)
            draw.text((x + (w - tw) / 2, ty), py, font=f, fill=PY_COLOR)
            glyphs.append(Glyph(char=tok["char"], pinyin=py, box=(x, y, w, h)))

    if not glyphs:
        raise ValueError("页面上没有可注音的汉字")
    return Annotation(text="\n".join(r["text"] for r in rows), layout="ocr",
                      size=base.size, image=img, glyphs=glyphs,
                      lines=[r["text"] for r in rows])


# ---------------- 叠加与落盘 ----------------

def compose(base, ann: Annotation, additive: bool = True):
    """把注音贴到图上：additive=True 走加色（投影口径），否则普通 alpha 合成。"""
    from PIL import Image, ImageChops, ImageOps

    if isinstance(base, (str, Path)):
        base = Image.open(base)
    base = base.convert("RGB")
    fitted = ImageOps.contain(base, ann.size, Image.LANCZOS)
    canvas = Image.new("RGB", ann.size, (0, 0, 0))
    canvas.paste(fitted, ((ann.size[0] - fitted.width) // 2,
                          (ann.size[1] - fitted.height) // 2))
    if not additive:
        return Image.alpha_composite(canvas.convert("RGBA"), ann.image).convert("RGB")
    # 先与纯黑做 alpha 合成，得到「颜色×透明度」的预乘图，再加色叠加
    black = Image.new("RGBA", ann.size, (0, 0, 0, 255))
    premul = Image.alpha_composite(black, ann.image).convert("RGB")
    return ImageChops.add(canvas, premul)


def save(image, path) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # 产物会被 /outputs 直接托管；直接写目标文件时，浏览器可能读到半截 PNG。
    # 保留原后缀让 PIL 推断格式，写完再原子替换。
    tmp = p.with_name(f"{p.stem}.{uuid.uuid4().hex}.part{p.suffix}")
    try:
        image.save(str(tmp))
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return str(p)


def info() -> dict:
    try:
        import pypinyin
        ver = getattr(pypinyin, "__version__", "?")
    except Exception:
        ver = None
    fp = font_path()
    return {"pypinyin": ver, "font": str(fp) if fp else None,
            "tone": _default_tone(), "layouts": ["bar", "page", "grid"]}
