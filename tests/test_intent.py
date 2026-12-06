"""语音意图识别：8 类指令 + 家长指令 + 状态条件（纯规则，离线）。"""
import unittest

from app import config as C
from app import intent
from app.state import State


class TestNormalize(unittest.TestCase):
    def test_punctuation_and_space(self):
        self.assertEqual(intent.normalize("  小灯，下一页！ "), "小灯下一页")
        self.assertEqual(intent.normalize(""), "")


class TestChildIntents(unittest.TestCase):
    def test_page_turns(self):
        self.assertIs(intent.decide("翻到下一页吧").intent, intent.Intent.PAGE_NEXT)
        self.assertIs(intent.decide("翻回上一页").intent, intent.Intent.PAGE_PREV)

    def test_repeat_and_continue(self):
        self.assertIs(intent.decide("再讲一遍").intent, intent.Intent.REPEAT)
        self.assertIs(intent.decide("继续讲").intent, intent.Intent.CONTINUE)

    def test_question_falls_into_ask(self):
        d = intent.decide("小猪为什么哭了")
        self.assertIs(d.intent, intent.Intent.ASK)
        self.assertNotEqual(d.reason, "no-rule")

    def test_question_beats_side_command(self):
        """"左边有什么"是问题，不能当成"往左"。"""
        self.assertIs(intent.decide("左边有什么").intent, intent.Intent.ASK)

    def test_side_commands(self):
        self.assertIs(intent.decide("往左").intent, intent.Intent.LEFT)
        self.assertIs(intent.decide("往右").intent, intent.Intent.RIGHT)
        self.assertIs(intent.decide("左").intent, intent.Intent.LEFT)

    def test_back_and_page_prev_precedence(self):
        self.assertIs(intent.decide("回去").intent, intent.Intent.BACK)
        self.assertIs(intent.decide("退一步").intent, intent.Intent.BACK)
        # "回上一页"是翻页，不是撤销
        self.assertIs(intent.decide("回上一页").intent, intent.Intent.PAGE_PREV)

    def test_pause_and_greet(self):
        self.assertIs(intent.decide("暂停一下").intent, intent.Intent.PAUSE)
        self.assertIs(intent.decide("你好呀").intent, intent.Intent.GREET)

    def test_no_rule_falls_back_to_qa(self):
        d = intent.decide("把书拿过来")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertTrue(d.fallback_qa)

    def test_empty_is_low_confidence(self):
        d = intent.decide(" …… ")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertFalse(d.allowed)
        self.assertEqual(d.reply, C.VOICE_UNCLEAR_TEXT)

    def test_confirm_and_deny(self):
        self.assertIs(intent.decide("好呀").intent, intent.Intent.CONFIRM)
        self.assertIs(intent.decide("讲吧").intent, intent.Intent.CONFIRM)
        self.assertIs(intent.decide("要听故事").intent, intent.Intent.CONFIRM)
        self.assertIs(intent.decide("想玩").intent, intent.Intent.CONFIRM)
        self.assertIs(intent.decide("不要").intent, intent.Intent.DENY)
        self.assertIs(intent.decide("不用了").intent, intent.Intent.DENY)
        self.assertIs(intent.decide("不想玩").intent, intent.Intent.DENY)
        self.assertIs(intent.decide("我自己看").intent, intent.Intent.DENY)

    def test_explore_start(self):
        # 孩子主动进入想象：必须是“去/进入/想象的世界”这类完整说法，
        # 单独一个“想象”不触发（避免“我想象不出来”误判）。
        for text in ("去想象的世界", "进入想象", "我想去想象的世界",
                     "带我去想象", "我们去想象吧", "去想象里"):
            self.assertIs(intent.decide(text).intent,
                          intent.Intent.EXPLORE_START, text)
        for text in ("我想象不出来", "想象", "这本书很有想象力"):
            self.assertNotEqual(intent.decide(text).intent,
                                intent.Intent.EXPLORE_START, text)

    def test_confirm_does_not_eat_praise(self):
        # “好漂亮”是夸奖，不是同意
        self.assertIs(intent.decide("好漂亮").intent, intent.Intent.GREET)

    def test_lesson_intent(self):
        for text in ("教我认字", "我想学拼音", "教我拼音吧", "读拼音",
                     "这个读什么", "这个字念什么", "这个字怎么念"):
            self.assertIs(intent.decide(text).intent, intent.Intent.LESSON,
                          text)

    def test_chat_invitation_to_read(self):
        # 真机 ASR 原句：小纸，今天陪我读点书
        self.assertIs(intent.decide("今天陪我读点书").intent, intent.Intent.CHAT)

    def test_confirm_allowed_only_when_asked(self):
        self.assertIn(intent.Intent.CONFIRM,
                      intent.ALLOWED[intent.State.S4])
        self.assertIn(intent.Intent.CONFIRM,
                      intent.ALLOWED[intent.State.S6])
        self.assertNotIn(intent.Intent.CONFIRM,
                         intent.ALLOWED[intent.State.S0])


class TestNegation(unittest.TestCase):
    def test_do_not_page_turn(self):
        d = intent.decide("不要翻页")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertEqual(d.reason, "negated")
        self.assertFalse(d.fallback_qa)

    def test_do_not_continue(self):
        d = intent.decide("先别继续")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertEqual(d.reason, "negated")

    def test_stop_command_not_negated(self):
        """“别讲了”本身是暂停指令，不是否定掉一个不存在的动作。"""
        self.assertIs(intent.decide("别讲了").intent, intent.Intent.PAUSE)


class TestAmbiguity(unittest.TestCase):
    def test_equal_score_different_intent(self):
        d = intent.decide("上一页下一页")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertEqual(d.reason, "ambiguous")
        self.assertEqual(d.reply, C.VOICE_AMBIGUOUS_TEXT)


class TestStateConditions(unittest.TestCase):
    def test_page_turn_denied_when_no_book(self):
        d = intent.decide("下一页", State.S0)
        self.assertIs(d.intent, intent.Intent.PAGE_NEXT)
        self.assertFalse(d.allowed)
        self.assertIn("书", d.reply)

    def test_repeat_allowed_while_reading(self):
        d = intent.decide("再讲一遍", State.S3)
        self.assertTrue(d.allowed)

    def test_side_only_in_explore(self):
        self.assertFalse(intent.decide("往左", State.S4).allowed)
        self.assertTrue(intent.decide("往左", State.S7).allowed)

    def test_parent_bypasses_child_whitelist(self):
        d = intent.decide("家长暂停", State.S0)
        self.assertIs(d.intent, intent.Intent.PARENT_PAUSE)
        self.assertTrue(d.allowed)
        self.assertTrue(d.parent)


class TestParent(unittest.TestCase):
    def test_prefix_required(self):
        # 没有"家长"前缀，"退出"只是普通词，不会触发家长退出
        d = intent.decide("退出")
        self.assertNotEqual(d.intent, intent.Intent.PARENT_EXIT)

    def test_unknown_parent_command(self):
        d = intent.decide("家长随便说点什么")
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertTrue(d.parent)
        self.assertEqual(d.reply, C.VOICE_PARENT_UNCLEAR)

    def test_gate_requires_twice(self):
        gate = intent.ParentGate(window_s=5.0)
        ok, prompt = gate.check(intent.Intent.PARENT_EXIT, now=10.0)
        self.assertFalse(ok)
        self.assertEqual(prompt, C.PARENT_CONFIRM_TEXT)
        ok, prompt = gate.check(intent.Intent.PARENT_EXIT, now=14.0)
        self.assertTrue(ok)
        self.assertIsNone(prompt)

    def test_gate_window_expiry(self):
        gate = intent.ParentGate(window_s=5.0)
        gate.check(intent.Intent.PARENT_EXIT, now=10.0)
        ok, _ = gate.check(intent.Intent.PARENT_EXIT, now=16.0)
        self.assertFalse(ok)

    def test_safe_parent_command_no_confirm(self):
        gate = intent.ParentGate(window_s=5.0)
        ok, prompt = gate.check(intent.Intent.PARENT_PAUSE, now=10.0)
        self.assertTrue(ok)
        self.assertIsNone(prompt)


class TestWakeWord(unittest.TestCase):
    def test_strip_prefix(self):
        hit, rest = intent.strip_wake_word("小灯，翻到下一页")
        self.assertTrue(hit)
        self.assertEqual(rest, "翻到下一页")

    def test_allow_filler_prefix(self):
        hit, rest = intent.strip_wake_word("嗯小灯下一页")
        self.assertTrue(hit)
        self.assertEqual(rest, "下一页")

    def test_only_wake_word(self):
        hit, rest = intent.strip_wake_word("小灯")
        self.assertTrue(hit)
        self.assertEqual(rest, "")

    def test_not_wake_when_in_middle(self):
        """讲故事时随口提到“小灯”（靠后位置）不能把系统叫醒。"""
        hit, _ = intent.strip_wake_word("从前有一只小灯龙")
        self.assertFalse(hit)

    def test_custom_wake_word(self):
        hit, rest = intent.strip_wake_word("小伴再讲一遍", words=("小伴",))
        self.assertTrue(hit)
        self.assertEqual(rest, "再讲一遍")


class TestParentMode(unittest.TestCase):
    def test_enter_and_exit(self):
        d = intent.decide("家长模式")
        self.assertIs(d.intent, intent.Intent.PARENT_MODE_ON)
        self.assertTrue(d.parent)
        self.assertIs(intent.decide("退出家长模式").intent,
                      intent.Intent.PARENT_MODE_OFF)

    def test_prefix_forms(self):
        self.assertIs(intent.decide("家长进入模式").intent,
                      intent.Intent.PARENT_MODE_ON)
        self.assertIs(intent.decide("家长关闭模式").intent,
                      intent.Intent.PARENT_MODE_OFF)
        # “家长退出”仍是危险指令，不能被模式规则抢走
        self.assertIs(intent.decide("家长退出").intent, intent.Intent.PARENT_EXIT)

    def test_child_question_still_ask(self):
        self.assertIs(intent.decide("小和尚为什么摔倒了").intent, intent.Intent.ASK)


class TestVoiceAdjust(unittest.TestCase):
    """慢/快/大声/小声：全状态可用，纯应用层执行，不进状态机。"""

    def test_slower_faster(self):
        self.assertIs(intent.decide("慢一点").intent, intent.Intent.SLOWER)
        self.assertIs(intent.decide("快一点").intent, intent.Intent.FASTER)

    def test_louder_quieter(self):
        self.assertIs(intent.decide("大声一点").intent, intent.Intent.LOUDER)
        self.assertIs(intent.decide("小声一点").intent, intent.Intent.QUIETER)

    def test_variants(self):
        for text in ("说慢点", "讲慢一些", "放慢", "语速慢", "慢速"):
            self.assertIs(intent.decide(text).intent, intent.Intent.SLOWER, text)
        for text in ("加快", "说快点", "语速快"):
            self.assertIs(intent.decide(text).intent, intent.Intent.FASTER, text)
        for text in ("大点声", "声音大", "响一点", "把声音调大一点"):
            self.assertIs(intent.decide(text).intent, intent.Intent.LOUDER, text)
        for text in ("小点声", "轻一点", "安静一点", "把声音调小一点"):
            self.assertIs(intent.decide(text).intent, intent.Intent.QUIETER, text)

    def test_allowed_in_every_state(self):
        samples = {
            intent.Intent.SLOWER: "慢一点",
            intent.Intent.FASTER: "快一点",
            intent.Intent.LOUDER: "大声一点",
            intent.Intent.QUIETER: "小声一点",
        }
        for st in State:
            for it, text in samples.items():
                d = intent.decide(text, st)
                self.assertIs(d.intent, it, f"{text} in {st}")
                self.assertTrue(d.allowed, f"{it} in {st}")

    def test_description_not_volume(self):
        # “苹果大一点”是描述，不是调音量；应回落问答而非 LOUDER
        d = intent.decide("苹果大一点")
        self.assertIsNot(d.intent, intent.Intent.LOUDER)
        self.assertTrue(d.fallback_qa)

    def test_not_parent_and_no_prefix(self):
        # 孩子直接说就能调，不需要“家长”前缀，也不属于家长指令
        for it in intent.VOICE_ADJUST:
            self.assertNotIn(it, intent.PARENT_INTENTS)
        self.assertFalse(intent.decide("慢一点").parent)


if __name__ == "__main__":
    unittest.main()
