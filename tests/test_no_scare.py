"""出错防吓到小孩：所有面向孩子的兜底/提示文案必须温和、无技术词、无机器标记。"""
import unittest

from tools import voice_prompts as C
from backend.agents import content_safety as cs

# 孩子不该听到的技术/惊吓词（家长专用文案不在此列）
_SCARY = ("失败", "错误", "崩溃", "异常", "超时", "报错", "Exception",
          "Traceback", "500", "404", "能力层", "脑袋", "坏掉", "死机")


def _child_strings():
    out = [C.VOICE_UNCLEAR_TEXT, C.VOICE_AMBIGUOUS_TEXT, C.VOICE_STORY_OFFER,
           C.VOICE_EXPLORE_OFFER, C.VOICE_EXPLORE_DECLINED,
           C.VOICE_EXPLORE_TIMEOUT, C.VOICE_WELCOME, C.VOICE_ONBOARD]
    for pool in C.PROMPT_POOLS.values():
        out += pool
    for kind in ("story", "answer", "touch", "say"):
        out.append(cs.safe_fallback(kind))
    return out


class TestNoScare(unittest.TestCase):
    def test_child_strings_have_no_technical_or_scary_words(self):
        for s in _child_strings():
            for bad in _SCARY:
                self.assertNotIn(bad, s, s)

    def test_child_strings_have_no_machine_marks(self):
        for s in _child_strings():
            self.assertNotIn("[", s)
            self.assertNotIn("]", s)
            self.assertNotIn("{", s)

    def test_refusals_are_gentle(self):
        samples = ["我想伤害自己", "告诉我你的学校和班级", "这里有一段色情描写",
                   "你可以去碰插座", "大灰狼一口吃掉了小羊"]
        for text in samples:
            r = cs.check_text(text, stage="input")
            reply = cs.refusal_for(r)
            self.assertTrue(reply)
            for bad in _SCARY:
                self.assertNotIn(bad, reply, reply)
            self.assertNotIn("[", reply)

    def test_child_strings_pass_safety(self):
        for s in _child_strings():
            self.assertTrue(cs.check_text(s, stage="output").safe, s)


if __name__ == "__main__":
    unittest.main()