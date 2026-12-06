"""句级切分的契约测试。

核心是那条最强不变量：拼回原文逐字相等。只要它成立，"分段合成"就只是
播放层面的切分，不会让孩子的回答少半句、改一个字。
"""
import unittest

from backend.agents import sentences as S


class TestJoinInvariant(unittest.TestCase):
    """拼回原文必须逐字相等——分段优化的唯一安全底线。"""

    CASES = [
        "",
        "好。",
        "嗯！",
        "   ",
        "小和尚走进山谷，看见一条小鱼。他蹲下来问：你在干什么呀？"
        "小鱼摆了摆尾巴，没有说话。",
        "他说：“第一句。第二句。”然后就走了，再也没有回来过。",
        "他喊：「有人吗？！有人吗？！」山谷里只有回声。",
        "Hello there. This is a test of the emergency broadcast system, "
        "which is quite long indeed, and it keeps going.",
        "Pi is 3.14 and that is fine. Mr. Smith agrees.",
        "没有标点的一长串文字" * 12,
        "……",
        "。！？；",
        "混合 English 和中文。第二句 here. 第三句！",
        "换行也算断句\n第二行内容继续写下去\n第三行。",
    ]

    def test_join_equals_original(self):
        for text in self.CASES:
            with self.subTest(text=text[:20]):
                segs = S.split_segments(text)
                self.assertEqual("".join(segs), text)

    def test_no_empty_segments(self):
        for text in self.CASES:
            with self.subTest(text=text[:20]):
                for seg in S.split_segments(text):
                    self.assertTrue(seg, "不允许出现空段")


class TestBasics(unittest.TestCase):

    def test_empty_returns_empty_list(self):
        self.assertEqual(S.split_segments(""), [])

    def test_whitespace_only_kept_as_is(self):
        self.assertEqual(S.split_segments("   "), ["   "])

    def test_short_text_single_segment(self):
        self.assertEqual(S.split_segments("好。"), ["好。"])

    def test_two_sentences_two_segments(self):
        segs = S.split_segments(
            "小和尚走进山谷，看见一条小鱼。他蹲下来问：你在干什么呀？小鱼没说话。")
        self.assertGreaterEqual(len(segs), 2)
        self.assertTrue(segs[0].endswith("。"))

    def test_returns_list_of_str(self):
        segs = S.split_segments("第一句很长很长很长很长很长。第二句也不短。")
        self.assertIsInstance(segs, list)
        self.assertTrue(all(isinstance(s, str) for s in segs))


class TestQuoteProtection(unittest.TestCase):
    """引号/括号里的句号不算断句，否则会把一句台词劈成两半。"""

    def test_no_cut_inside_quotes(self):
        text = "他说：“我喜欢你。真的喜欢你。”然后跑开了。"
        segs = S.split_segments(text, min_chars=0)
        # “……” 内部不得被切开：找到含引号的那段，必须同时含左右引号
        joined_quote = [s for s in segs if "“" in s]
        self.assertTrue(joined_quote, "引号段不能丢")
        self.assertIn("”", joined_quote[0], "引号被切断了")

    def test_no_cut_inside_brackets(self):
        text = "答案见《小王子（插图版）》。下一句在这里，也够长了。"
        segs = S.split_segments(text, min_chars=0)
        joined = [s for s in segs if "（" in s]
        self.assertTrue(joined)
        self.assertIn("）", joined[0])


class TestEnglishRules(unittest.TestCase):
    """英文句号只有后接空白才算断句：3.14 / Mr. 不能被切碎。"""

    def test_decimal_not_cut(self):
        segs = S.split_segments("Pi is 3.14 and that is fine for kids.",
                                min_chars=0)
        self.assertEqual(len(segs), 1)

    def test_sentence_period_cut(self):
        segs = S.split_segments(
            "This is the first sentence here. This is the second sentence.",
            min_chars=0)
        self.assertEqual(len(segs), 2)
        self.assertTrue(segs[0].rstrip().endswith("."))


class TestLengthControl(unittest.TestCase):

    def test_long_segment_split_at_comma(self):
        text = ("这一段特别长一直不停地说下去，中间只有一个逗号可以断开，"
                "但整体长度已经远远超过了上限所以必须切。")
        segs = S.split_segments(text, min_chars=8, max_chars=24)
        self.assertGreaterEqual(len(segs), 2)
        for seg in segs[:-1]:
            self.assertLessEqual(len(seg), 24)

    def test_max_chars_zero_disables_split(self):
        text = "很长的句子" * 20
        segs = S.split_segments(text, min_chars=0, max_chars=0)
        self.assertEqual(segs, [text])

    def test_min_chars_zero_keeps_short(self):
        segs = S.split_segments("好。嗯。对。", min_chars=0)
        self.assertEqual(len(segs), 3)

    def test_short_pieces_merged(self):
        segs = S.split_segments("好。嗯。对。这是一句足够长的话了。",
                                min_chars=10)
        self.assertEqual(len(segs), 1, "短碎片必须并成一段，避免多次 TTS 调用")

    def test_max_segments_cap(self):
        text = "第一句话在这里。第二句话在这里。第三句话在这里。" * 4
        segs = S.split_segments(text, min_chars=5, max_chars=30,
                                max_segments=3)
        self.assertLessEqual(len(segs), 3)
        self.assertEqual("".join(segs), text)


class TestLatencyPremise(unittest.TestCase):
    """这个模块存在的理由：首段必须显著短于全段。"""

    def test_first_segment_much_shorter_than_full(self):
        text = ("小和尚走进山谷，看见一条正在哭的小鱼。他蹲下来，轻轻问："
                "“你为什么哭呀？”小鱼说：“我找不到妈妈了。”"
                "小和尚想了想，说：“我陪你一起找。”于是他们沿着溪水往前走，"
                "一直走到太阳落山，终于看见了鱼妈妈。小鱼高兴地跳了起来。")
        segs = S.split_segments(text)
        self.assertGreaterEqual(len(segs), 3)
        self.assertLess(len(segs[0]), len(text) / 2,
                        "首段占全文一半以上就失去了分段的意义")
        self.assertEqual("".join(segs), text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
