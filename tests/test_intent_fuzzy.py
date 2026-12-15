"""儿童口语容错回归：严格模式补漏 + 口气词剥离 + 拼音声母容错。

驱动数据：tools/voice_roundtrip 仿真（TTS→ASR→意图，185~200 组），
误识别样例全部来自真实 SenseVoice 输出。
"""
import os
import unittest
from unittest import mock

from app import intent
from app.state import State


class TestStrictPatternFixes(unittest.TestCase):
    """仿真暴露的严格规则漏洞（ASR 文本完全正确，规则自己漏了）。"""

    def test_deny_wo_buxiang_tingle(self):
        """"我不想听了"：全语速 5/5 曾被漏判（锚定写法缺"我不想+动词"）。"""
        d = intent.decide("我不想听了", State.S3)
        self.assertIs(d.intent, intent.Intent.DENY)
        self.assertTrue(d.allowed)

    def test_confirm_wo_xiang_ting(self):
        for text in ("我想听故事", "我要听", "我想听"):
            d = intent.decide(text, State.S2)
            self.assertIs(d.intent, intent.Intent.CONFIRM, text)

    def test_confirm_repeated_hao(self):
        """孩子连说"好好好"：重复应答不得破坏整句锚定。"""
        self.assertIs(intent.decide("好好好", State.S2).intent,
                      intent.Intent.CONFIRM)
        self.assertIs(intent.decide("好好", State.S2).intent,
                      intent.Intent.CONFIRM)


class TestFillerStrip(unittest.TestCase):
    """句首口气词（嗯/那个/呃/而）不得让锚定规则整句失效。"""

    def test_filler_prefixed_confirm(self):
        for text in ("嗯我想听故事", "而我想听故事", "那个我想听"):
            d = intent.decide(text, State.S2)
            self.assertIs(d.intent, intent.Intent.CONFIRM, text)

    def test_filler_does_not_strip_meaningful_prefix(self):
        """"那个怎么读"的"那个"是语义成分：原句匹配仍保留（LESSON）。"""
        self.assertIs(intent.decide("那个字怎么读", State.S4).intent,
                      intent.Intent.LESSON)

    def test_filler_never_eats_wake_word_path(self):
        """口气词剥离不影响唤醒词逻辑（各自独立）。"""
        hit, rest = intent.strip_wake_word("嗯小灯下一页")
        self.assertTrue(hit)
        self.assertEqual(rest, "下一页")


class TestFuzzyPinyin(unittest.TestCase):
    """声母骨架容错：救回 SenseVoice 的同音误识（字全错、声母全对）。"""

    def test_page_next_homophone(self):
        """真机误识："下一页"→"夏一燕"。"""
        d = intent.decide("夏一燕", State.S4)
        self.assertIs(d.intent, intent.Intent.PAGE_NEXT)
        self.assertEqual(d.reason, "fuzzy-pinyin")
        self.assertTrue(d.allowed)

    def test_repeat_homophone(self):
        """"再讲一遍"→"再讲异变"。"""
        self.assertIs(intent.decide("再讲异变", State.S4).intent,
                      intent.Intent.REPEAT)

    def test_louder_homophone(self):
        """"大声一点"→"诞声一点"。"""
        self.assertIs(intent.decide("诞声一点", State.S4).intent,
                      intent.Intent.LOUDER)

    def test_branch_right_homophone_gated_by_state(self):
        """"往右"→"王佑/我又"：2 字骨架只在允许的状态兜底。"""
        self.assertIs(intent.decide("王佑", State.S7).intent,
                      intent.Intent.RIGHT)
        self.assertIs(intent.decide("我又", State.S7).intent,
                      intent.Intent.RIGHT)
        # 阅读态说"我又..."是半截话，不得误判成"往右"
        d = intent.decide("我又", State.S4)
        self.assertIs(d.intent, intent.Intent.UNKNOWN)
        self.assertTrue(d.fallback_qa)

    def test_confirm_homophone_gated_by_state(self):
        """"想听"→"小听"：只在他被问过（CONFIRM 可用）时兜底。"""
        self.assertIs(intent.decide("小听", State.S2).intent,
                      intent.Intent.CONFIRM)
        d = intent.decide("小听", State.S0)
        self.assertIs(d.intent, intent.Intent.UNKNOWN)

    def test_no_false_positive_on_daily_talk(self):
        """环境人声不得撞骨架："需要"(xy)≠"下一页"(xyy)。"""
        for text in ("我需要一支笔", "今天天气真好", "妈妈我饿了"):
            d = intent.decide(text, State.S4)
            self.assertIs(d.intent, intent.Intent.UNKNOWN, text)
            self.assertTrue(d.fallback_qa, text)

    def test_negation_not_fuzzed_into_command(self):
        """"不要翻页"含否定词，骨架全句覆盖天然撞不上"下一页"。"""
        d = intent.decide("不要翻页", State.S4)
        self.assertIsNot(d.intent, intent.Intent.PAGE_NEXT)

    def test_fuzzy_disabled_by_env(self):
        """POINTATLAS_INTENT_FUZZY=0：一键回滚到无兜底行为。"""
        with mock.patch.object(intent, "INTENT_FUZZY", False):
            d = intent.decide("夏一燕", State.S4)
            self.assertIs(d.intent, intent.Intent.UNKNOWN)
            self.assertTrue(d.fallback_qa)

    def test_skeleton_helper(self):
        self.assertEqual(intent._skeleton(intent.normalize("下一页")), "xyy")
        self.assertEqual(intent._skeleton(""), "")


class TestUnclearEscalation(unittest.TestCase):
    """连续"没听清"的递进引导（App._unclear_line 纯逻辑部分）。"""

    def test_pool_progression_and_cap(self):
        from app import config as C
        from app.main import App
        stub = type("S", (), {"_unclear_streak": 0})()
        lines = [App._unclear_line(stub) for _ in range(5)]
        self.assertEqual(lines[0], C.VOICE_UNCLEAR_POOL[0])
        self.assertEqual(lines[1], C.VOICE_UNCLEAR_POOL[1])
        self.assertEqual(lines[2], C.VOICE_UNCLEAR_POOL[2])
        # 到达池底后不再升级，停留在"替代路径"这条
        self.assertEqual(lines[3], C.VOICE_UNCLEAR_POOL[-1])
        self.assertEqual(lines[4], C.VOICE_UNCLEAR_POOL[-1])

    def test_escalate_disabled_by_flag(self):
        from app import config as C
        from app.main import App
        stub = type("S", (), {"_unclear_streak": 2})()
        with mock.patch.object(C, "VOICE_RETRY_ESCALATE", False):
            self.assertEqual(App._unclear_line(stub), C.VOICE_UNCLEAR_TEXT)


if __name__ == "__main__":
    unittest.main()
