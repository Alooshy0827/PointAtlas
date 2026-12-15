"""语音意图识别：把 ASR 文本分类成可执行动作（纯规则，可离线单测）。

为什么要单独一层：
  - 状态机只接收"已经判定好的信号"，不该知道孩子说的是"下一页"还是
    "为什么小猪在哭"；
  - 规则先行的好处是离线、可单测、不依赖 VLM；规则不命中时由主循环
    回落到现有 /api/qa（ASR → 检索 → LLM → TTS），两条路互不阻塞。

分类目录（8 类儿童指令 + 附加交互 + 家长指令）：
  1. page.next     翻下一页（投影端只给翻页引导，不伪造物理翻页）
  2. page.prev     翻回上一页
  3. story.repeat  再讲一遍
  4. story.continue 继续讲
  5. qa.ask        提问（书里内容）
  5b. page.read    读这一页（只读原文，不编故事）
  6. branch.left   往左（探索态切分支）
  7. branch.right  往右
  8. nav.back      回去 / 退一步（语音版撤销）
  附加：audio.pause / audio.resume / explore.exit / social.greet / social.chat /
        health.eye
  家长：parent.pause / parent.resume / parent.calibrate / parent.exit /
        parent.mode_on / parent.mode_off

"全状态可用，但有条件"：
  - ALLOWED 给出每个状态允许的意图白名单；
  - decide() 返回 allowed=False 时附一句孩子能听懂的引导语；
  - 家长指令不受儿童白名单限制，但危险指令（退出/重标定）要二次确认。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum

from . import config as C
from .state import State


class Intent(str, Enum):
    PAGE_NEXT = "page.next"
    PAGE_PREV = "page.prev"
    REPEAT = "story.repeat"
    CONTINUE = "story.continue"
    ASK = "qa.ask"
    READ = "page.read"      # “帮我读一下这一页”：只读页面原文，不编故事
    LEFT = "branch.left"
    RIGHT = "branch.right"
    BACK = "nav.back"
    PAUSE = "audio.pause"
    RESUME = "audio.resume"
    EXIT_EXPLORE = "explore.exit"
    EXPLORE_START = "explore.start"   # 孩子主动说“去想象的世界”：直接进探索
    GREET = "social.greet"
    CHAT = "social.chat"   # 陪伴闲聊：情绪表达/社交提问，走 /api/chat（复用本地 7B）
    REVIEW = "review.recall"  # 读后回顾：讲刚才读过的几页，应用层读本地轨迹
    EYE_EXERCISE = "health.eye"  # 护眼/眼保健操：应用层带做，不进状态机
    # 语音调节：全状态可用，纯投影端/能力层执行，不进状态机
    SLOWER = "voice.slower"
    FASTER = "voice.faster"
    LOUDER = "voice.louder"
    QUIETER = "voice.quieter"
    # 确认 / 拒绝：讲故事、想象模式共用；认字单独一条
    CONFIRM = "confirm.accept"
    DENY = "confirm.decline"
    LESSON = "lesson.start"
    LESSON_OFF = "lesson.close"   # "退出拼音/不学了"：只关闭识字卡，不退出应用
    # 家长指令
    PARENT_PAUSE = "parent.pause"
    PARENT_RESUME = "parent.resume"
    PARENT_CALIBRATE = "parent.calibrate"
    PARENT_EXIT = "parent.exit"
    PARENT_MODE_ON = "parent.mode_on"
    PARENT_MODE_OFF = "parent.mode_off"
    UNKNOWN = "unknown"


PARENT_INTENTS = frozenset({
    Intent.PARENT_PAUSE, Intent.PARENT_RESUME,
    Intent.PARENT_CALIBRATE, Intent.PARENT_EXIT,
    Intent.PARENT_MODE_ON, Intent.PARENT_MODE_OFF,
})

# 需要二次确认的家长指令（说错一句不至于把设备退掉）
DANGEROUS_PARENT = frozenset({Intent.PARENT_EXIT, Intent.PARENT_CALIBRATE})

# 语音调节：全状态可用，_on_asr 里纯应用层执行（像 GREET），不进状态机
VOICE_ADJUST = frozenset({
    Intent.SLOWER, Intent.FASTER, Intent.LOUDER, Intent.QUIETER,
})


@dataclass(frozen=True)
class Decision:
    """一次分类结果。reply 为 None 表示可以静默执行。"""

    intent: Intent
    text: str
    confidence: float
    allowed: bool
    reply: str | None = None
    reason: str = "rule"
    slot: dict = field(default_factory=dict)
    parent: bool = False

    @property
    def fallback_qa(self) -> bool:
        """规则没命中：交给现有 VLM 问答链路。"""
        return self.intent is Intent.UNKNOWN and self.reason == "no-rule"


def normalize(text: str) -> str:
    """去掉空白与标点，统一小写。ASR 文本的标点不可靠，不参与匹配。"""
    if not text:
        return ""
    text = text.lower()
    return re.sub(r"[\s\u3000，。！？、；：,.!?;:~…—\-_/\\（）()\[\]【】\"'“”‘’]+",
                  "", text)


# ============================================================
# 规则表
# ============================================================

@dataclass(frozen=True)
class Rule:
    intent: Intent
    patterns: tuple[str, ...]
    priority: int = 60


# 优先级只影响"同一句里同时命中多个规则"时选谁：
#   ASK 高于普通指令——"左边有什么"是问题，不是"往左"；
#   PAGE_PREV 高于 BACK——"回上一页"不是"退一步"。
_PARENT_RULES = (
    Rule(Intent.PARENT_MODE_OFF, (r"退出家长模式|关闭家长模式|取消家长模式|"
                                  r"退出模式|关闭模式",), 98),
    Rule(Intent.PARENT_MODE_ON, (r"进入家长模式|开启家长模式|打开家长模式|"
                                 r"进入模式|开启模式|^模式$",), 97),
    Rule(Intent.PARENT_PAUSE, (r"暂停|停一下|静音|别说了|闭嘴|安静",), 90),
    Rule(Intent.PARENT_RESUME, (r"继续|恢复|接着讲|开声音|取消静音",), 88),
    Rule(Intent.PARENT_CALIBRATE, (r"标定|校准|重标|重新校准|调一下投影",), 90),
    Rule(Intent.PARENT_EXIT, (r"退出|关机|结束|关闭|停止运行",), 92),
)

_RULES = (
    # 孩子主动进入想象模式：必须带“去/进入/带我去/想象的世界”等动作或名词，
    # 不能只认“想象”两个字，否则“我想象不出来”会误触发。
    Rule(Intent.EXPLORE_START, (r"去想象|进入想象|想象的世界|想去想象|"
                                r"带我去想象|我们去想象|去想象里|进入想象里",), 90),
    # 确认/拒绝只认整句或很短的句式，避免"好漂亮""不要翻页"被误判
    Rule(Intent.DENY, (r"^(我)?(不要|不用|不想|不听|不听了|不讲了|不看了|自己看|"
                       r"先不要|先不用|算了|不用了|不要了|不想听了|不想看了|"
                       r"不想读了|不想玩|不玩了)$",
                       r"^(我)?(不要|不用|不想).{0,4}(听|讲|读|故事|看|玩|去|了)",
                       r"^(no|nope|don'?t|stop it)$"), 87),
    Rule(Intent.CONFIRM, (r"^(好|好好|好好好|好呀|好啊|好的|好嘞|要|要听|想听|"
                          r"想|想玩|想看看|听吧|讲吧|讲|可以|行|嗯|是的|对|对呀)$",
                          r"^(我)?(要|想|好).{0,4}(听|讲|故事|看|玩|想象|去)",
                          r"^(yes|yeah|ok|okay|sure|please)$"), 86),
    Rule(Intent.LESSON_OFF, (r"退出拼音|退出识字|退出认字|退出注音|"
                             r"收起拼音|收起卡片|关掉拼音|关掉卡片|"
                             r"不学拼音|不认字了|不学认字|"
                             r"(卡片|拼音).{0,2}(关掉|关了吧|收起来)|"
                             r"(quit|exit) (pinyin|lesson)",), 88),
    Rule(Intent.LESSON, (r"教我认字|教我拼音|学认字|认字|学拼音|读拼音|"
                         r"拼音怎么读|注音|识字|"
                         r"(这个|那个|这|那).{0,3}(字|词|句)?.{0,2}"
                         r"(读什么|念什么|怎么读|怎么念|读啥|念啥)|"
                         r"teach me (to read|pinyin)|how do i read",), 84),
    # “读这一页”必须高于 ASK（否则“能不能帮我读一下这一页”会被“吗/什么”
    # 抢去走问答，模型按画面现编故事），但低于 LESSON/REPEAT：
    # “这个字读什么”“再读一遍”仍走各自更精确的规则。
    Rule(Intent.READ, (r"帮我读|给我读|替我读|读一下|读一读|念一下|念一念|"
                       r"朗读|读这(一)?页|念这(一)?页|读整页|念整页|"
                       r"把这(一)?页(读|念)|把这页(读|念)|"
                       r"\b(read (this|the) page|read it to me|read aloud)\b",), 82),
    Rule(Intent.ASK, (r"为什么|为啥|是什么|什么是|是什么意思|什么意思|怎么|怎样|"
                      r"谁|哪里|哪儿|哪个|多少|几点|会不会|是不是|有没有|"
                      r"讲了什么|讲了啥|说了什么|"
                      r"有什么|在干嘛|干什么|吗|呢|"
                      r"\b(why|what|who|where|which|how)\b",), 72),
    Rule(Intent.PAGE_PREV, (r"上一页|上页|往前翻|翻回|翻回去|回上一页|上一张|前一篇|"
                            r"\b(previous page|last page|go back|turn back)\b",), 80),
    Rule(Intent.PAGE_NEXT, (r"下一页|下页|往后翻|翻过去|翻过去吧|下一张|下一篇|翻页|"
                            r"\b(next page|turn the page|next)\b",), 80),
    Rule(Intent.REPEAT, (r"再讲一遍|再讲一次|再说一遍|再说一次|重新讲|重新读|"
                         r"再读一遍|再读一次|没听懂|再来一遍|"
                         r"\b(read again|say again|repeat)\b",), 84),
    Rule(Intent.CONTINUE, (r"继续讲|接着讲|继续读|接着读|然后呢|后面呢|往下讲|"
                           r"继续吧|接着吧|\b(continue|go on|keep going)\b",), 78),
    Rule(Intent.LEFT, (r"往左|向左|左边|左转|去左|看左|^左$",), 62),
    Rule(Intent.RIGHT, (r"往右|向右|右边|右转|去右|看右|^右$",), 62),
    Rule(Intent.BACK, (r"退一步|退回去|退回|返回|倒回去|撤销|回去|不要了|退一下",), 70),
    Rule(Intent.PAUSE, (r"暂停|停一下|先停|停一停|等一等|别讲了|别读了",), 76),
    Rule(Intent.RESUME, (r"继续|恢复|开声音",), 64),
    # 语音调节：慢/快优先于大声/小声；都要求带"声/音/响/轻"语境，
    # 避免把"苹果大一点"这类描述误判成调音量。
    Rule(Intent.SLOWER, (r"慢一点|慢点|说慢|讲慢|读慢|慢一些|放慢|语速慢|慢速",), 75),
    Rule(Intent.FASTER, (r"快一点|快点|说快|讲快|读快|快一些|加快|语速快|快速",), 75),
    Rule(Intent.LOUDER, (r"大声|大点声|声音大|响一点|音量调大|调大音量|"
                         r"声音调大|调大声音|调大点声音",), 74),
    Rule(Intent.QUIETER, (r"小声|小点声|声音小|轻一点|音量调小|调小音量|"
                          r"声音调小|调小声音|调小点声音|安静一点",), 74),
    Rule(Intent.EXIT_EXPLORE, (r"回到书|回来看书|退出探索|不看了|回去看书",), 82),
    Rule(Intent.GREET, (r"你好|您好|嗨|哈喽|早上好|晚上好|晚安|谢谢|真棒|好厉害|"
                        r"喜欢你|你真棒|真聪明|好漂亮",), 50),
    # 陪伴闲聊：明确的情绪表达/社交邀请才命中，环境人声不会误触发。
    # 优先级高于 ASK：「你在干嘛」是跟伙伴聊天，不是问书页内容。
    Rule(Intent.CHAT, (r"陪我聊天|陪我说说话|聊聊天|说说话|陪我玩|好无聊|无聊|"
                       r"陪我读|陪我念|陪我一起读|陪我看书|"
                       r"我不开心|我不高兴|我难过|我好难过|我想哭|我哭了|"
                       r"我生气|我好害怕|我害怕|我有点怕|我想妈妈|我想爸爸|"
                       r"我好开心|我好高兴|我太开心|我好兴奋|今天真开心|"
                       r"你是谁|你叫什么|你几岁|你喜欢什么|你爱吃什么|"
                       r"你在干嘛|你在干什么|你会什么|你能陪我",), 74),
    # 护眼/眼保健操：明确的眼部休息表达才命中，应用层带做，不进状态机。
    Rule(Intent.EYE_EXERCISE, (r"眼保健操|做眼操|护眼|眼睛累|眼睛酸|眼睛疼|"
                               r"休息眼睛|让眼睛休息|眨眨眼|看看远处",), 76),
    # 读后回顾：必须带“刚才/前面/之前/今天”这类跨页线索，不能把
    # “这一页讲了什么”抢成回顾（那种问题走 ASK 问答）。
    Rule(Intent.REVIEW, (r"(刚才|刚刚|前面|之前|今天).{0,6}(讲了|读了|讲过|读过|听了)",
                         r"回顾|复习一下|回忆一下|我们读过什么|读过哪些",), 79),
)

# 否定词只看关键词前面 4 个字就够："不要翻页"/"先别讲"/"不是下一页"
_NEG_RE = re.compile(r"(不要|不用|别|先别|不想|不是|没有|不)$")
_NEG_BLOCK_RE = re.compile(r"(不要|不用|别|先别|不想|不是).{0,4}(翻|讲|读|继续|"
                           r"左|右|回去|退)")

# ---------- 儿童口语容错（2026-11-14 语音链路仿真驱动，见 tools/voice_roundtrip） ----------
# 1) 口气词剥离：孩子开口先"嗯/那个/呃"再说话，锚定规则（^好$ 这类）会整句失效。
#    把句首最多 4 个口气字剥掉后再补一次匹配（与原句匹配结果合并，不互相覆盖）。
_FILLER_CHARS = "嗯啊呃这那个吧呢而当哦"
_FILLER_MAX = 4


def _strip_fillers(norm: str) -> str:
    i = 0
    while i < len(norm) and i < _FILLER_MAX and norm[i] in _FILLER_CHARS:
        i += 1
    return norm[i:]


# 2) 拼音声母容错：SenseVoice 对儿童式短句的同音误识非常规律——
#    "下一页→夏一燕""再讲一遍→再讲异变""大声一点→诞声一点""往右→王佑/我又"
#    字全错但**声母骨架完全不变**（仿真实测，185 组）。规则全不命中时，
#    用整句声母骨架与高频指令比对，救回这类误识。
#    安全性：骨架必须覆盖整句（不是子串匹配），"需要"(xy) 不会撞上"下一页"(xyy)。
#    2 字骨架（jb/xt/wy/wz）太短易撞，只在当前状态允许该意图时启用
#    （st=None 的离线评估模式视为全允许）。POINTATLAS_INTENT_FUZZY=0 一键回滚。
INTENT_FUZZY = os.getenv("POINTATLAS_INTENT_FUZZY", "1").strip().lower() not in (
    "0", "false", "off", "no")

_FUZZY_SKELETONS: tuple[tuple[str, Intent], ...] = (
    # ≥3 字骨架：任何状态下都可兜底（整句等长约束已经足够严）
    ("dshyd", Intent.LOUDER), ("xshyd", Intent.QUIETER),
    ("zjyb", Intent.REPEAT), ("jwrz", Intent.LESSON),
    ("hdsh", Intent.EXIT_EXPLORE), ("hnsh", Intent.EXIT_EXPLORE),
    ("fhshyy", Intent.PAGE_PREV),
    ("myd", Intent.SLOWER), ("kyd", Intent.FASTER),
    ("xyy", Intent.PAGE_NEXT), ("syy", Intent.PAGE_PREV),
    ("jxj", Intent.CONTINUE),
    # 2 字骨架：仅在状态白名单允许时启用（jm/qt 是"讲吧/想听"的高频误识，
    # 这两句正是系统提示孩子跟读的原话，误识率最高、救回价值最大）
    ("jb", Intent.CONFIRM), ("jm", Intent.CONFIRM),
    ("xt", Intent.CONFIRM), ("qt", Intent.CONFIRM),
    ("wy", Intent.RIGHT), ("wz", Intent.LEFT),
)
_FUZZY_SHORT_MIN = 3  # 低于这个骨架长度的意图必须过状态白名单


def _skeleton(norm: str) -> str:
    """整句拼音声母骨架（无声母的字跳过，如"嗯"）。"""
    try:
        from pypinyin import Style, lazy_pinyin
        return "".join(lazy_pinyin(norm, style=Style.INITIALS, strict=False))
    except Exception:
        return ""


def _fuzzy_decide(norm: str, st: State | None) -> Intent | None:
    skel = _skeleton(norm)
    if not skel:
        return None
    for target, it in _FUZZY_SKELETONS:
        # 结巴容忍：首字重复是儿童典型口语（"下下一页"），
        # 骨架首字母双写且去掉一个后命中目标，同样兜底（目标≥3 字才允许，
        # 避免"小小兔"(xxt) 这类叠词开头撞上 2 字短骨架）。
        matched = skel == target or (
            len(target) >= _FUZZY_SHORT_MIN
            and len(skel) == len(target) + 1
            and skel[0] == skel[1]
            and skel[1:] == target)
        if not matched:
            continue
        if len(target) < _FUZZY_SHORT_MIN and st is not None \
                and it not in ALLOWED.get(st, set()):
            continue  # 短骨架在不允许该意图的状态里不兜底
        return it
    return None


@dataclass(frozen=True)
class _Hit:
    intent: Intent
    score: int


def _find_hits(text: str, rules) -> list[_Hit]:
    hits: list[_Hit] = []
    for rule in rules:
        best = 0
        for pattern in rule.patterns:
            for m in re.finditer(pattern, text):
                # 否定：关键词前 4 个字里出现"不要/别/不是..."就不算
                prefix = text[max(0, m.start() - 4):m.start()]
                if _NEG_RE.search(prefix):
                    continue
                best = max(best, len(m.group(0)))
        if best:
            hits.append(_Hit(rule.intent, rule.priority * 100 + best))
    return hits


# ============================================================
# 状态白名单
# ============================================================

_PARENT = set(PARENT_INTENTS)
_VOICE_ADJUST = set(VOICE_ADJUST)

ALLOWED: dict[State, set[Intent]] = {
    State.S0: {Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S1: {Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S2: {Intent.PAGE_NEXT, Intent.PAGE_PREV, Intent.ASK, Intent.READ,
               Intent.CONFIRM, Intent.DENY, Intent.LESSON, Intent.EXPLORE_START,
               Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S3: {Intent.PAGE_NEXT, Intent.PAGE_PREV, Intent.REPEAT,
               Intent.CONTINUE, Intent.ASK, Intent.READ, Intent.PAUSE, Intent.RESUME,
               Intent.BACK, Intent.CONFIRM, Intent.DENY, Intent.LESSON,
               Intent.EXPLORE_START, Intent.GREET, Intent.CHAT,
               Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S4: {Intent.PAGE_NEXT, Intent.PAGE_PREV, Intent.REPEAT,
               Intent.ASK, Intent.READ, Intent.BACK, Intent.CONFIRM, Intent.DENY,
               Intent.LESSON, Intent.EXPLORE_START, Intent.GREET, Intent.CHAT,
               Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S4A: {Intent.ASK, Intent.READ, Intent.CONFIRM, Intent.DENY, Intent.LESSON,
                Intent.EXPLORE_START, Intent.GREET, Intent.CHAT,
                Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S5: {Intent.REPEAT, Intent.ASK, Intent.READ, Intent.PAUSE, Intent.RESUME,
               Intent.BACK, Intent.EXPLORE_START, Intent.GREET, Intent.CHAT,
               Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S6: {Intent.CONFIRM, Intent.DENY, Intent.EXIT_EXPLORE, Intent.EXPLORE_START,
               Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S7: {Intent.LEFT, Intent.RIGHT, Intent.BACK, Intent.PAUSE,
               Intent.RESUME, Intent.EXIT_EXPLORE, Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S8: {Intent.LEFT, Intent.RIGHT, Intent.BACK, Intent.EXIT_EXPLORE,
               Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S9: {Intent.GREET, Intent.CHAT, Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
    State.S10: {Intent.PAGE_NEXT, Intent.PAGE_PREV, Intent.REPEAT,
                Intent.ASK, Intent.READ, Intent.BACK, Intent.LESSON_OFF,
                Intent.EXPLORE_START, Intent.GREET, Intent.CHAT,
                Intent.EYE_EXERCISE} | _PARENT | _VOICE_ADJUST,
}

# 回顾读本地轨迹，任何状态都能用：孩子读到哪一页都能问"刚才读了什么"。
for _allowed in ALLOWED.values():
    _allowed.add(Intent.REVIEW)


def denial_reply(intent: Intent, st: State) -> str:
    """意图在当前状态不可用时，说一句孩子能听懂的引导。"""
    if intent in (Intent.PAGE_NEXT, Intent.PAGE_PREV):
        if st in (State.S6, State.S7, State.S8):
            return "我们在故事里，说“回到书”就能回来"
        return "先把书放好，我看看是哪一页"
    if intent in (Intent.LEFT, Intent.RIGHT):
        return "说“往左”要在故事里才有用"
    if intent is Intent.ASK:
        return "先把书放到光里，我再回答你"
    if intent is Intent.READ:
        if st in (State.S0, State.S1):
            return "先把书放好，我才能读给你听"
        return "这一页还没准备好，等我看完再读给你听"
    if intent is Intent.EXPLORE_START:
        if st in (State.S0, State.S1):
            return "先把书放好，我再带你去想象的世界"
        if st in (State.S7, State.S8):
            return "我们已经在想象里啦，说“回到书”就能回来"
        return "现在还不能去想象的世界"
    if intent is Intent.EXIT_EXPLORE:
        return "我们正在看书呢"
    if intent is Intent.BACK:
        return "我们已经在书里啦"
    if intent in (Intent.CONTINUE, Intent.RESUME):
        return "现在没有在讲，说“再讲一遍”吧"
    if intent is Intent.PAUSE:
        return "现在没有在播放呀"
    if intent in (Intent.CONFIRM, Intent.DENY):
        if st in (State.S0, State.S1):
            return "先把书放到光里，我再问你"
        if st in (State.S6, State.S7, State.S8):
            return "我们在想象里，说“回到书”就能回来"
        return "现在不用回答这个"
    if intent is Intent.LESSON:
        if st in (State.S0, State.S1):
            return "把书放好，我就教你认字"
        if st in (State.S5, State.S6, State.S7, State.S8):
            return "回到书里，我再教你认字"
        return "这一页还没有准备好，等我看完再教你"
    if intent is Intent.LESSON_OFF:
        return "现在没有打开拼音卡片呀"
    return "现在还不能做这个"


def decide(text: str, st: State | None = None) -> Decision:
    """文本 → 意图。st 为 None 时只分类、不检查白名单。"""
    norm = normalize(text)
    if len(norm) < 1:
        return Decision(Intent.UNKNOWN, text, 0.0, False,
                        C.VOICE_UNCLEAR_TEXT, reason="empty")

    # 家长模式开关：整句识别，不强制“家长”前缀（孩子不会主动说这句）
    if norm in ("家长模式", "进入家长模式", "开启家长模式", "打开家长模式"):
        return Decision(Intent.PARENT_MODE_ON, text, 0.95, True, None,
                        reason="parent-mode", parent=True)
    if norm in ("退出家长模式", "关闭家长模式", "取消家长模式", "退出模式"):
        return Decision(Intent.PARENT_MODE_OFF, text, 0.95, True, None,
                        reason="parent-mode", parent=True)

    # 家长指令：必须带前缀，避免孩子听到"家长"两个字误触发
    for prefix in C.VOICE_PARENT_PREFIXES:
        p = normalize(prefix)
        if norm.startswith(p):
            rest = norm[len(p):]
            if not rest:
                return Decision(Intent.UNKNOWN, text, 0.3, False,
                                C.VOICE_PARENT_UNCLEAR, reason="parent-prefix",
                                parent=True)
            hits = _find_hits(rest, _PARENT_RULES)
            if not hits:
                return Decision(Intent.UNKNOWN, text, 0.3, False,
                                C.VOICE_PARENT_UNCLEAR, reason="parent-unclear",
                                parent=True)
            hits.sort(key=lambda h: h.score, reverse=True)
            intent = hits[0].intent
            return Decision(intent, text, 0.95, True, None,
                            reason="parent", parent=True,
                            slot={"target": intent.value.split(".", 1)[1]})

    # 整句否定（"别翻页""不要继续"）不 Action，但也别掉进问答：
    # 提示孩子换一种说法，比把"别翻页"送去 VLM 编故事靠谱。
    if _NEG_BLOCK_RE.search(norm) and not _find_hits(norm, _RULES):
        return Decision(Intent.UNKNOWN, text, 0.4, False,
                        "好，那我先不动", reason="negated")

    hits = _find_hits(norm, _RULES)
    stripped = _strip_fillers(norm)
    if stripped != norm:
        # 口气词剥离后的补匹配（"嗯我想听故事" → "我想听故事"）
        hits += _find_hits(stripped, _RULES)
    if not hits and INTENT_FUZZY:
        # 规则全不命中时的声母骨架兜底（救 ASR 同音误识）。
        # 放在否定检查之后：否定句的骨架含"不要/别"的字，天然撞不上指令骨架。
        fuzzy = _fuzzy_decide(norm, st)
        if fuzzy is not None:
            allowed = True if st is None else fuzzy in ALLOWED.get(st, set())
            reply = None if allowed else denial_reply(fuzzy, st)
            return Decision(fuzzy, text, 0.6, allowed, reply,
                            reason="fuzzy-pinyin")
    if not hits:
        return Decision(Intent.UNKNOWN, text, 0.0, False, None, reason="no-rule")

    hits.sort(key=lambda h: h.score, reverse=True)
    top = hits[0]
    # 歧义：分数完全相同但意图不同（例如同时命中"继续"和"左边"）
    rivals = [h for h in hits[1:] if h.score == top.score and h.intent != top.intent]
    if rivals:
        return Decision(Intent.UNKNOWN, text, 0.4, False,
                        C.VOICE_AMBIGUOUS_TEXT, reason="ambiguous")

    allowed = True if st is None else top.intent in ALLOWED.get(st, set())
    reply = None if allowed else denial_reply(top.intent, st)
    return Decision(top.intent, text, 0.9, allowed, reply, reason="rule")


# ============================================================
# 唤醒词
# ============================================================

def strip_wake_word(text: str,
                    words: tuple[str, ...] | None = None) -> tuple[bool, str]:
    """识别并去掉句首唤醒词，返回 (是否唤醒, 剩余文本)。

    允许前面的"嗯/那个"之类口气词（最多 2 个字），但唤醒词必须出现在
    开头附近，避免孩子讲故事时随口说到"小灯"就把系统叫醒。
    """
    norm = normalize(text)
    # 句首最多 2 个口气词；唤醒词出现在句子中间（讲故事、电视声）不算唤醒
    fillers = set("嗯啊呃这那个吧呢")
    for word in (words if words is not None else C.VOICE_WAKE_WORDS):
        w = normalize(word)
        if not w:
            continue
        idx = norm.find(w)
        if idx < 0 or idx > 2:
            continue
        prefix = norm[:idx]
        if prefix and not all(ch in fillers for ch in prefix):
            continue
        return True, norm[idx + len(w):]
    return False, norm


def has_wake_word(text: str,
                  words: tuple[str, ...] | None = None) -> bool:
    return strip_wake_word(text, words)[0]


# ============================================================
# 家长指令二次确认
# ============================================================

class ParentGate:
    """危险家长指令要连说两次，防止 ASR 偶发误识别直接退出设备。"""

    def __init__(self, window_s: float | None = None):
        self.window_s = (C.PARENT_CONFIRM_S if window_s is None else window_s)
        self._pending: tuple[Intent, float] | None = None

    @property
    def pending(self) -> Intent | None:
        return self._pending[0] if self._pending else None

    def clear(self):
        self._pending = None

    def check(self, intent: Intent, now: float) -> tuple[bool, str | None]:
        """返回 (是否执行, 需要说的提示语)。非危险指令直接放行。"""
        if intent not in DANGEROUS_PARENT:
            self._pending = None
            return True, None
        if self._pending is not None:
            prev, t = self._pending
            if prev is intent and now - t <= self.window_s:
                self._pending = None
                return True, None
        self._pending = (intent, now)
        return False, C.PARENT_CONFIRM_TEXT
