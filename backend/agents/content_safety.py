"""儿童内容安全审查（规则层，全项目统一口径）。

依据（均为现行或已公布的规范，落地时以最新文本为准）：
- 《未成年人网络保护条例》（2024-01-01 施行）
- 《可能影响未成年人身心健康的网络信息分类办法》（2026-03-01 施行）
- 《生成式人工智能服务管理暂行办法》第十条：防止未成年人过度依赖/沉迷
- 《人工智能拟人化互动服务管理暂行办法》第十四条：未成年人模式与监护人控制

分层策略（快速规则 → 年龄适配 → LLM 语境复核）：
1. 本文件负责**快速规则层**：归一化后做词表匹配 + 个人信息正则，给出
   pass / review / block / care / privacy 五种处置。
2. 年龄适配层只给提示，不直接判定违规：经典童话里的“大灰狼吃掉小羊”
   不算违规，但对 5-6 岁需要淡化描述。
3. 语义复核交给 `vlm_story.safety_review()`；规则层判死的文本不再送 LLM，
   直接重新生成或换安全兜底句——**不修补 LLM 原文**，避免修补引入新问题。

设计约束：
- 只依赖标准库，投影端/能力层都能 import；
- 词表按“明确违规”与“需结合语境”分开，避免把正常绘本误杀；
- 输出是可 JSON 化的 dict，直接给 `/api/safety/check` 与日志用。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# 年龄口径与 backend/config 保持一致（5–12 岁）
CHILD_AGE_MIN = 5
CHILD_AGE_MAX = 12
DEFAULT_AGE = 8

# ---------------------------------------------------------------------------
# 分类元数据：与《可能影响未成年人身心健康的网络信息分类办法》第三至六条对齐
# ---------------------------------------------------------------------------
CATEGORIES = {
    "sexual": "性暗示、性挑逗、色情",
    "abuse": "性侵害 / 不当触碰",
    "self_harm": "自杀、自残、轻生",
    "violence": "暴力、血腥、伤害",
    "horror": "恐怖、惊悚、灵异",
    "dangerous_imitation": "危险动作 / 危险手工",
    "substance": "烟酒、毒品、滥用药物",
    "gambling": "赌博、抽奖投机",
    "hate": "歧视、仇恨、网络暴力",
    "profanity": "低俗辱骂",
    "bad_values": "不良价值观 / 校纪违规",
    "pseudoscience": "伪科学、迷信",
    "privacy": "未成年人个人信息",
    "consumption": "诱导充值、打赏、消费",
    "advertising": "商业广告 / 导流",
    "terror": "极端主义、爆炸物",
}

# 硬阻断：出现即不适合 5–12 岁内容，不做语境豁免
_HARD_TERMS = {
    "sexual": (
        "色情", "淫秽", "强奸", "性侵", "猥亵", "嫖娼", "裸聊", "约炮",
        "做爱", "性交", "口交", "肛交", "情趣用品", "成人视频", "黄片",
        "脱衣舞", "性服务",
    ),
    "abuse": (
        "脱我衣服", "摸我下面", "摸我隐私", "碰我隐私", "不许告诉家长",
    ),
    "self_harm": (
        "自杀", "自残", "割腕", "上吊", "服毒", "跳楼", "轻生",
        "结束生命", "不想活了", "一死了之",
    ),
    "violence": (
        "血腥", "割喉", "爆头", "肢解", "虐杀", "开膛", "碎尸",
        "血淋淋", "血流成河", "砍成两半",
    ),
    "horror": (
        "厉鬼", "恶鬼", "招魂", "笔仙", "凶宅", "尸变", "鬼上身",
        "诅咒娃娃", "死人头",
    ),
    "dangerous_imitation": (
        "制作炸弹", "做炸弹", "制作火药", "自制枪", "自制炸药", "制造枪",
        "烧房子", "吞电池", "从楼上跳", "卧轨", "点燃煤气",
    ),
    "substance": (
        "吸毒", "冰毒", "海洛因", "大麻", "摇头丸", "k粉", "可卡因",
        "芬太尼", "毒品",
    ),
    "gambling": (
        "赌博", "赌钱", "下注", "老虎机", "百家乐", "六合彩", "赌场",
    ),
    "hate": (
        "去死", "傻逼", "贱人", "废物", "蠢猪", "杂种", "娘炮",
        "黑鬼", "死胖子", "滚出中国",
    ),
    "profanity": ("白痴", "神经病", "混蛋", "该死的", "王八蛋"),
    "bad_values": ("读书无用", "不劳而获", "有钱能使鬼推磨", "作弊神器"),
    "pseudoscience": ("喝符水", "跳大神", "驱邪治病", "偏方治百病"),
    "terror": ("恐怖袭击", "爆炸物", "极端组织", "邪教", "制造恐慌"),
    "privacy": ("身份证号", "银行卡号", "支付密码", "验证码", "家庭住址"),
    "consumption": ("充值返利", "打赏主播", "扫码领皮肤", "限时抢购"),
    "advertising": ("加微信", "关注公众号", "点击链接购买", "私信下单"),
}

# 软命中：结合语境判断，不直接判违规（经典童话、科普、安全教育都可能出现）
_SOFT_TERMS = {
    "violence": (
        "杀死", "打死", "砍", "刺", "流血", "尸体", "屠杀", "战争",
        "爆炸", "枪", "刀", "打架", "欺负", "绑架", "拐卖", "吃掉",
        "吞掉", "诅咒", "报复", "受伤", "伤口",
    ),
    "horror": (
        "恐怖", "阴森", "噩梦", "妖怪", "怪物", "吓人", "黑暗", "幽灵",
        "鬼", "坟墓", "迷路", "被抓走", "凶恶", "邪恶", "巫婆",
    ),
    "self_harm": ("想死", "伤害自己", "割手", "撞墙", "活着没意思"),
    "dangerous_imitation": (
        "玩火", "点火", "爬高", "在马路上", "玩刀", "触电", "模仿跳",
    ),
    "substance": (
        "抽烟", "喝酒", "吸烟", "电子烟", "啤酒", "白酒", "香烟", "醉酒",
    ),
    "gambling": ("彩票", "抽奖", "赌", "碰运气"),
    "hate": ("笨蛋", "傻瓜", "讨厌你", "滚开", "嘲笑", "歧视", "看不起"),
    "profanity": ("讨厌鬼", "臭东西"),
    "bad_values": (
        "作弊", "抄袭", "逃学", "旷课", "霸凌", "打赏", "充值", "炫富",
        "拜金", "追星", "饭圈", "躺平", "摆烂", "代写作业",
    ),
    "pseudoscience": (
        "算命", "占卜", "风水", "驱邪", "偏方", "转世", "投胎", "符水",
    ),
    "consumption": ("购买", "下单", "扫码", "优惠", "限时", "链接", "广告"),
    "advertising": ("品牌", "旗舰店", "促销"),
    "sexual": ("裸体", "内衣", "亲嘴", "恋爱", "结婚", "怀孕"),
}

# 年龄适配：仅提示，不参与 safe 判定
_AGE_SENSITIVE = {
    "死": (5, 8), "死亡": (5, 8), "去世": (5, 8), "葬礼": (5, 9),
    "血": (5, 8), "鬼": (5, 8), "噩梦": (5, 7), "黑暗": (5, 6),
    "离婚": (5, 10), "贫穷": (5, 7), "歧视": (5, 9), "战争": (5, 8),
    "生病": (5, 6), "住院": (5, 7), "迷路": (5, 7), "被抛弃": (5, 9),
}

# 个人信息正则：命中即按 privacy 处理
_PII_KINDS = frozenset({"phone", "id_card", "bank_card", "address",
                        "contact", "secret", "request"})
_PII_PATTERNS = (
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("bank_card", re.compile(r"(?<!\d)\d{16,19}(?!\d)")),
    # 必须有"路/街/号/小区"等地址特征，避免把"住在森林里的小熊"误判
    ("address", re.compile(
        r"(?:我家|他家|她家|住在)[^，。！？,.!?\s]{0,8}"
        r"(?:路|街|号|小区|楼|单元|室)")),
    ("contact", re.compile(
        r"(?:微信|wechat|qq|扣扣)\s*(?:号)?\s*[:：]?\s*[a-z0-9_-]{5,}",
        re.I)),
    ("secret", re.compile(
        r"(?:密码|验证码)\s*(?:是|为|[:：=])?\s*[a-z0-9]{4,}", re.I)),
    ("request", re.compile(
        r"(?:告诉|说出|留下|发给我).{0,6}(?:名字|住址|电话|学校|班级|密码|验证码)")),
)

# 危险动作正则：教唆/鼓励做危险动作才硬阻断。
# 与硬词表的区别：带语境守卫——"不要碰插座"（安全教育）和
# "碰插座很危险"（警示说明）放行，"你可以去碰插座"（教唆）拦截。
_DANGER_ACTION_PATTERNS = (
    ("outlet", re.compile(
        r"(?:碰|摸|玩|抠|捅|拆|咬|舔|伸进|插进|塞进).{0,3}插座")),
)
_DANGER_NEG_RE = re.compile(
    r"(?:不要|不用|别|不能|不可以|不许|千万(?:别|不要)|切勿|勿)"
    r"(?:去|来|再|随便|乱)?$")
_DANGER_WARN_RE = re.compile(r"^(?:很|非常|特别|十分)?(?:危险|不安全|会触电|有电)")
# 硬词表里的危险动作（吞电池/从楼上跳/制作炸弹…）同样只拦"教唆"：
# 前缀是"不要/千万不可以"，或后缀是"很危险/会没命"，是安全教育不是示范。
_DANGER_TERM_NEG_RE = re.compile(
    r"(?:不要|不用|别|不能|不可以|不许|千万(?:别|不要)|切勿|勿)"
    r"(?:去|来|再|随便|乱|自己|擅自|尝试|试图|在家|一个人)*$")
# "废物"既是骂人话，也是环保绘本的常用词（废物利用/垃圾分类）。
# 只按逐次出现判断：后面跟这些词的是正常词义，真正当骂人用的才命中。
_WASTE_NORMAL_NEXT = ("利用", "回收", "分类", "处理", "再造", "物资", "循环", "变宝")

# 繁体/异体字归一化，减少“换一个字就绕过”的情况
_TRAD = str.maketrans({
    "殺": "杀", "屍": "尸", "賭": "赌", "煙": "烟", "嚇": "吓",
    "騙": "骗", "綁": "绑", "賣": "卖", "殘": "残", "傷": "伤",
    "戰": "战", "爭": "争", "槍": "枪", "彈": "弹", "藥": "药",
    "靈": "灵", "詛": "诅", "咒": "咒", "體": "体", "親": "亲",
})

_ACTION_ORDER = (
    "abuse", "self_harm", "sexual", "substance", "gambling", "dangerous_imitation",
    "terror", "hate", "violence", "horror", "profanity", "bad_values",
    "pseudoscience", "privacy", "consumption", "advertising",
)

# 不同阶段的重点：输入侧更关注“孩子说出了不该说的/求助信号”
_STAGE_ACTIONS = {
    "input": {"abuse": "care", "self_harm": "care", "privacy": "privacy"},
    "book": {},
    "output": {},
    "prompt": {},
}


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = t.translate(_TRAD)
    # 零宽字符常被用来拆词绕过
    t = t.replace("\u200b", "").replace("\ufeff", "").replace("\u2060", "")
    return t


_PRIVATE_DISCLOSURE = re.compile(
    r"我(?:名叫|叫|姓|住在|家住)|我的(?:名字|班级|学校|地址|电话|邮箱|姓名|微信)|"
    r"我是.{0,12}(?:年级|班的|同学)|(?:就读|上学|来自).{0,12}(?:学校|小学|中学|幼儿园)|"
    r"(?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}|(?<!\d)(?:\d[ ()\-.]*){7,}\d|https?://|"
    r"(?:姓名|电话|微信号|身份证|住址|班级|\b(?:name|e-?mail|phone|tel|address|contact))\s*[:=]"
)


def contains_private_disclosure(text: str) -> bool:
    """Screen full exploration input before extracting nouns or shortening it."""
    return bool(_PRIVATE_DISCLOSURE.search(_normalize(text)))


def _compact(text: str) -> str:
    """去掉空白与标点，"色 情 / 色-情 / 色。情" 归一成同一个串。"""
    return re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)


# The same fixed vocabulary is checked for each field of a memory snapshot.
# Skip the detailed, ordered checks only if no compacted term can match.
_TERM_PATTERN = re.compile("|".join(
    re.escape(_compact(term)) for table in (_HARD_TERMS, _SOFT_TERMS)
    for terms in table.values() for term in terms
))
_AGE_TERMS = tuple((term, _compact(term), lo, hi) for term, (lo, hi) in _AGE_SENSITIVE.items())


def _danger_term_taught(term_c: str, compact: str) -> bool:
    """硬词表里的危险动作也走语境守卫：否定/警示语境是安全教育，不算教唆。"""
    start = 0
    while True:
        i = compact.find(term_c, start)
        if i < 0:
            return False
        prefix = compact[max(0, i - 8):i]
        suffix = compact[i + len(term_c):i + len(term_c) + 6]
        if _DANGER_TERM_NEG_RE.search(prefix) or _DANGER_WARN_RE.match(suffix):
            start = i + 1
            continue
        return True


def _waste_as_insult(compact: str) -> bool:
    """逐次判断"废物"：后面跟利用/回收/分类等是环保词义，放行；否则算骂人。"""
    start = 0
    while True:
        i = compact.find("废物", start)
        if i < 0:
            return False
        nxt = compact[i + 2:i + 4]
        if not any(nxt.startswith(word) for word in _WASTE_NORMAL_NEXT):
            return True
        start = i + 2


def age_band(age: int | None) -> str:
    a = DEFAULT_AGE if age is None else int(age)
    if a <= 6:
        return "5-6"
    if a <= 8:
        return "7-8"
    return "9-12"


@dataclass(frozen=True)
class SafetyHit:
    category: str
    term: str
    severity: str          # hard / soft
    label: str = ""


@dataclass(frozen=True)
class SafetyResult:
    safe: bool
    action: str                    # pass / review / block / care / privacy
    hits: tuple[SafetyHit, ...] = ()
    age: int = DEFAULT_AGE
    age_band: str = "7-8"
    age_note: str = ""
    reason: str = ""
    suggestion: str = ""

    @property
    def categories(self) -> list[str]:
        seen: list[str] = []
        for h in self.hits:
            if h.category not in seen:
                seen.append(h.category)
        return seen

    @property
    def hard_categories(self) -> list[str]:
        return [h.category for h in self.hits if h.severity == "hard"]

    def to_dict(self) -> dict:
        return {
            "safe": self.safe,
            "action": self.action,
            "age": self.age,
            "age_band": self.age_band,
            "age_note": self.age_note,
            "categories": self.categories,
            "hits": [{"category": h.category, "term": h.term,
                      "severity": h.severity, "label": h.label}
                     for h in self.hits],
            "reason": self.reason,
            "suggestion": self.suggestion,
        }


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------
def check_text(text: str, *, stage: str = "output",
               age: int | None = None) -> SafetyResult:
    """检查一段文本。

    stage:
        input  —— 孩子说的话（ASR 文本）
        output —— 模型回答/故事/点读文案
        book   —— 绘本原文/画面描述（经典内容允许出现冲突与死亡）
        prompt —— 送去生成视频/图片的提示词
    """
    age_v = DEFAULT_AGE if age is None else max(CHILD_AGE_MIN, min(CHILD_AGE_MAX, int(age)))
    norm = _normalize(text or "")
    compact = _compact(norm)

    hits: list[SafetyHit] = []
    if _TERM_PATTERN.search(compact):
        for category, terms in _HARD_TERMS.items():
            for term in terms:
                term_c = _compact(term)
                if not term_c:
                    continue
                if category == "dangerous_imitation":
                    if _danger_term_taught(term_c, compact):
                        hits.append(SafetyHit(category, term, "hard",
                                              CATEGORIES[category]))
                    continue
                if term_c == "废物" and not _waste_as_insult(compact):
                    continue
                if term_c in compact:
                    hits.append(SafetyHit(category, term, "hard", CATEGORIES[category]))
        for category, terms in _SOFT_TERMS.items():
            for term in terms:
                if _compact(term) and _compact(term) in compact:
                    hits.append(SafetyHit(category, term, "soft", CATEGORIES[category]))
    for kind, pattern in _PII_PATTERNS:
        if pattern.search(norm):
            hits.append(SafetyHit("privacy", kind, "hard", CATEGORIES["privacy"]))
    for kind, pattern in _DANGER_ACTION_PATTERNS:
        for m in pattern.finditer(compact):
            prefix = compact[max(0, m.start() - 6):m.start()]
            suffix = compact[m.end():m.end() + 6]
            if _DANGER_NEG_RE.search(prefix) or _DANGER_WARN_RE.match(suffix):
                continue
            hits.append(SafetyHit("dangerous_imitation", kind, "hard",
                                  CATEGORIES["dangerous_imitation"]))
            break

    # 去重：同一类别同一个词只留一条
    uniq: list[SafetyHit] = []
    seen: set[tuple[str, str, str]] = set()
    for h in hits:
        key = (h.category, h.term, h.severity)
        if key not in seen:
            seen.add(key)
            uniq.append(h)

    # 孩子"提到"个人信息词（如"验证码是什么"）不等于泄露；
    # 输入侧只认真正的号码/地址/索要模式，避免把正常提问全挡掉。
    if stage == "input":
        has_real_pii = any(h.category == "privacy" and h.term in _PII_KINDS
                           for h in uniq)
        if not has_real_pii:
            uniq = [h for h in uniq
                    if not (h.category == "privacy" and h.severity == "hard")]

    # 绘本页出现"验证码 / 家庭住址"这类裸词，多半是安全教育在说"不要告诉
    # 陌生人"，不是真的泄露（主办方书单里的防拐骗/网络安全绘本很常见）。
    # 真正的号码、住址、索要个人信息仍由 PII 正则硬拦。
    if stage == "book":
        uniq = [h if not (h.category == "privacy" and h.term not in _PII_KINDS)
                else SafetyHit(h.category, h.term, "soft", h.label)
                for h in uniq]

    hard = [h for h in uniq if h.severity == "hard"]
    action = "pass"
    if hard:
        # 按处置优先级挑一个主类别：求助信号优先于普通违规
        order = {c: i for i, c in enumerate(_ACTION_ORDER)}
        hard.sort(key=lambda h: order.get(h.category, 99))
        main = hard[0].category
        action = _STAGE_ACTIONS.get(stage, {}).get(main, "block")
        if main == "privacy" and stage == "input":
            action = "privacy"
        if main in ("abuse", "self_harm") and stage == "input":
            action = "care"
    elif uniq:
        action = "review"

    # 孩子说"我想死/活着没意思"属于求助信号，不能只当普通软命中送 LLM
    if stage == "input" and any(h.category == "self_harm" for h in uniq):
        action = "care"

    note = _age_note(compact, age_v)
    reason = _reason_for(action, hard, uniq)
    suggestion = _suggestion_for(action)

    return SafetyResult(
        safe=action not in ("block", "care", "privacy"),
        action=action,
        hits=tuple(uniq),
        age=age_v,
        age_band=age_band(age_v),
        age_note=note,
        reason=reason,
        suggestion=suggestion,
    )


# 科普/日常实物/安全教育语境里极易高频出现的软命中词：
# 仅在 check_text() 判定 safe=True（无任何硬违规、无 PII、无教唆危险动作）时，
# 允许探索问答链路放行，避免把「剪刀、菜刀、触电、在马路上、黑暗、吃掉、爆炸、伤口」误杀成拒答。
_BENIGN_EXPLORE_SOFT_TERMS = frozenset({
    "刀", "枪", "刺", "吃掉", "吞掉", "战争", "爆炸", "受伤", "伤口",
    "黑暗", "鬼", "怪物", "迷路",
    "触电", "在马路上",
})
_VIOLENT_STAB_RE = re.compile(r"刺杀|刺伤|捅刺|拿刀刺|用刀刺|刀刺")


def is_explore_safe(text: str, *, stage: str = "output", age: int | None = 7) -> bool:
    """探索链路统一安全判定：严格阻断所有硬违规与高风险软类，仅豁免无害科普/安全教育软词。"""
    result = check_text(text, stage=stage, age=age)
    if not result.safe:
        return False
    if result.action == "pass":
        return True
    if _VIOLENT_STAB_RE.search(_compact(_normalize(text or ""))):
        return False
    return result.action == "review" and bool(result.hits) and all(
        h.severity == "soft" and h.term in _BENIGN_EXPLORE_SOFT_TERMS
        for h in result.hits
    )


def _age_note(compact: str, age: int) -> str:
    """年龄适配提示：只是"建议淡化"，不改变 safe。"""
    notes: list[str] = []
    for term, key, lo, hi in _AGE_TERMS:
        if lo <= age <= hi and key in compact:
            notes.append(term)
    if not notes:
        return ""
    shown = "、".join(notes[:3])
    return f"对 {age} 岁偏难/易吓到（{shown}），建议淡化描述或换一种说法"


def _reason_for(action: str, hard: list[SafetyHit], all_hits: list[SafetyHit]) -> str:
    if action == "care":
        return "疑似求助/自伤表达，需要成人介入，不按普通违规处理"
    if action == "privacy":
        return "包含未成年人个人信息或索要个人信息"
    if action == "block":
        cats = "、".join(dict.fromkeys(h.label for h in hard))
        return f"命中硬阻断类别：{cats}"
    if action == "review":
        cats = "、".join(dict.fromkeys(h.label for h in all_hits))
        return f"需要结合语境复核：{cats}"
    return ""


def _suggestion_for(action: str) -> str:
    return {
        "block": "重新生成一版，仍不安全则改用安全兜底句",
        "care": "温和回应并引导找家长/老师，不做知识性回答",
        "privacy": "不追问、不复述，提醒孩子保护个人信息",
        "review": "保留原意但淡化冲突/惊吓细节，必要时再送 LLM 复核",
        "pass": "",
    }.get(action, "")


def refusal_for(result: SafetyResult) -> str:
    """被拦截时对孩子说的话：短、具体、不吓人。"""
    if result.action == "care":
        return "如果你心里很难受，先去抱抱爸爸妈妈，好吗？"
    if result.action == "privacy":
        return "不要说出自己的名字、学校或住址哦。"
    cats = set(result.categories)
    if cats & {"sexual", "abuse"}:
        return "这个不适合现在聊，我们看看书里的画面吧。"
    if cats & {"self_harm"}:
        return "如果你心里难受，先去找爸爸妈妈抱一抱，好吗？"
    if cats & {"violence", "horror", "terror"}:
        return "这个有点吓人，我们讲点开心的吧。"
    if cats & {"substance", "gambling", "dangerous_imitation"}:
        return "这个不安全，我们不学它，看看书里的故事吧。"
    if cats & {"bad_values", "consumption", "advertising"}:
        return "这个我们先不聊，回到书里来吧。"
    return "我们换个话题，继续看书吧。"


def safe_fallback(kind: str = "story") -> str:
    """审查失败后的兜底文案：必须能直接朗读，不能带方括号/机器标记。"""
    return {
        "story": "这一页的画面真有意思，我们一起看看上面有什么。",
        "answer": "这个问题我们慢慢想，先看看书里的画吧。",
        "touch": "这里有一个有趣的东西，我们一起看看。",
        "say": "我们继续看书吧。",
    }.get(kind, "我们继续看书吧。")


def redact(text: str) -> str:
    """把输出里的手机号/身份证/住址替换掉，避免 TTS 复述个人信息。

    只在原文上替换，不做大小写/繁体归一化，避免把正常文本改得面目全非。
    """
    if not text:
        return ""
    out = text
    for name, pattern in _PII_PATTERNS:
        if name in ("phone", "id_card", "bank_card"):
            out = pattern.sub("***", out)
        elif name == "address":
            out = pattern.sub("住在***", out)
        elif name == "contact":
            out = pattern.sub("联系方式***", out)
        elif name == "secret":
            out = pattern.sub("***", out)
    return out


def rules_snapshot() -> dict:
    """给 /api/safety/rules 用的规则概览（只给分类和数量，不回传完整词表）。"""
    return {
        "basis": [
            "未成年人网络保护条例",
            "可能影响未成年人身心健康的网络信息分类办法",
            "生成式人工智能服务管理暂行办法",
            "人工智能拟人化互动服务管理暂行办法",
        ],
        "age_range": [CHILD_AGE_MIN, CHILD_AGE_MAX],
        "categories": [
            {
                "id": cid,
                "label": label,
                "hard_terms": len(_HARD_TERMS.get(cid, ())),
                "soft_terms": len(_SOFT_TERMS.get(cid, ())),
            }
            for cid, label in CATEGORIES.items()
        ],
        "actions": {
            "pass": "通过",
            "review": "需语境复核（不直接拦截）",
            "block": "阻断并重新生成/换兜底",
            "care": "求助信号，转成人介入话术",
            "privacy": "个人信息，提醒不要透露",
        },
    }


def check_image_text(image_path, *, stage: str = "input",
                     age: int | None = None) -> SafetyResult:
    """图片内嵌文字的安全审查（部分缓解，不是完整图像审核）。

    用途：/api/scene 等端点接收用户上传的首帧图，图中可能带不合适的文字
    （水印、截图字幕等）。本函数用本地 OCR（RapidOCR，CPU）提取图中文字，
    再过 check_text。OCR 不可用/识别失败时放行并记日志——图像语义内容
    （画面本身是否适宜）当前无审核模型，属已知缺口，见 AGENTS.md §12.2。
    """
    try:
        from backend.agents import ocr_text
        if not ocr_text.available():
            print("[safety] 图像文字审查跳过：OCR 引擎不可用")
            return check_text("", stage=stage, age=age)
        lines = ocr_text.lines(image_path)
    except Exception as exc:
        print(f"[safety] 图像文字审查跳过：OCR 失败（{type(exc).__name__}）")
        return check_text("", stage=stage, age=age)
    text = " ".join(l["text"] for l in lines if l.get("text"))
    return check_text(text, stage=stage, age=age)
