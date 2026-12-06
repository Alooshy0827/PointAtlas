"""对话式阅读：CROWD 提问轮转 / PEER 应答 / 本地跟读检测。

核心不变量（改代码时不要破坏）：

1. **同音误识不算孩子错**。ASR 把"城堡"认成"成保"时，完整度必须是 1.0，
   不能报告漏字——冤枉一次孩子就不肯再读了。
2. **漏读必须精确**。目标有、识别结果没有，才报。
3. **低分不指责**。话术里不出现"错/不对/失败"。
"""
from __future__ import annotations

import unittest

from backend.agents import dialogic as D
from backend.agents import read_aloud as R


class TestReadAloudCompare(unittest.TestCase):
    def test_perfect_read(self):
        r = R.compare("积木城堡没有倒", "积木城堡没有倒")
        self.assertEqual(1.0, r["ratio"])
        self.assertEqual("great", r["level"])
        self.assertEqual([], r["missing"])

    def test_homophone_is_not_a_mistake(self):
        """ASR 同音误识 → 位置对上了就该算读到。"""
        r = R.compare("积木城堡没有倒", "积木成保没有到")
        self.assertEqual(1.0, r["ratio"], "同音误识不能算孩子漏读")
        self.assertEqual("great", r["level"])
        self.assertEqual([], r["missing"])

    def test_real_omission_is_reported(self):
        r = R.compare("积木城堡没有倒", "积木城堡没倒")
        self.assertEqual("good", r["level"])
        self.assertIn("有", r["missing"])

    def test_punctuation_never_counts_as_missing(self):
        r = R.compare("积木城堡没有倒。", "积木城堡没有倒")
        self.assertEqual(1.0, r["ratio"])

    def test_empty_audio_is_try(self):
        r = R.compare("积木城堡没有倒", "")
        self.assertEqual("try", r["level"])
        self.assertEqual(0.0, r["ratio"])
        self.assertEqual([], r["missing"], "没开口时不该点任何字")

    def test_short_target_still_works(self):
        r = R.compare("好", "好")
        self.assertEqual(1.0, r["ratio"])
        self.assertEqual(1, r["target_len"])

    def test_great_read_hides_missing_chars(self):
        """完整度够高时不点漏字，别打断成就感。"""
        r = R.compare("小满和花花在搭积木城堡", "小满和花花在搭积木城")
        self.assertEqual("great", r["level"])
        self.assertEqual([], r["missing"])

    def test_hint_never_blames(self):
        for text in ("积木城堡没有倒", ""):
            for heard in ("积木", "", "完全不相干的一句话"):
                r = R.compare(text, heard)
                hint = R.hint_for(r)
                for bad in ("错", "不对", "失败", "错误"):
                    self.assertNotIn(bad, hint, f"话术不该出现「{bad}」：{hint}")

    def test_hint_points_at_most_two_chars(self):
        r = R.compare("小满和花花在搭积木城堡", "小满")
        self.assertLessEqual(len(r["missing"]), R.MAX_HINT_CHARS)

    def test_pass_threshold(self):
        self.assertTrue(R.is_pass(R.compare("好", "好")))
        self.assertFalse(R.is_pass(R.compare("积木城堡没有倒", "")))


class TestCrowd(unittest.TestCase):
    def test_rotation_covers_all_five_then_wraps(self):
        kinds = [D.next_kind(i) for i in range(10)]
        self.assertEqual(list(D.CROWD), kinds[:5])
        self.assertEqual(kinds[0], kinds[5])

    def test_rotation_survives_bad_input(self):
        self.assertEqual(D.CROWD[0], D.next_kind(None))
        self.assertEqual(D.CROWD[0], D.next_kind("abc"))
        self.assertEqual(D.CROWD[0], D.next_kind(-1))

    def test_prompt_fills_slots(self):
        for kind in D.CROWD:
            line = D.prompt_for(kind, actor="花花", action="搭城堡")
            self.assertTrue(line.strip())
            self.assertIn("花花", line)
            self.assertNotIn("{", line, f"{kind} 模板有未填的槽位")

    def test_prompt_without_slots_does_not_leave_braces(self):
        for kind in D.CROWD:
            line = D.prompt_for(kind)
            self.assertNotIn("{", line)

    def test_giveup_detection(self):
        for s in ("不知道", "不会", "嗯", "忘了", "", "啊？"):
            self.assertTrue(D.looks_like_giveup(s), s)
        for s in ("他在搭积木", "花花在搭城堡", "因为下雨了"):
            self.assertFalse(D.looks_like_giveup(s), s)

    def test_downgrade_goes_to_completion(self):
        """答不上来要降档，最终落到填空题（孩子只需接一个词）。"""
        kind = "distancing"
        for _ in range(4):
            kind = D.next_easier(kind)
        self.assertEqual("completion", kind)


class TestPeer(unittest.TestCase):
    def test_full_reply_has_three_parts(self):
        line = D.peer_reply("他在搭积木", "城堡已经搭到五块了", "花花在搭什么")
        self.assertIn("积木", line)          # 评估点到了孩子说的内容
        self.assertIn("五块", line)          # 扩展补了新信息
        self.assertIn("再说一遍", line)      # 请孩子重复

    def test_evaluate_without_point_still_encourages(self):
        self.assertTrue(D.evaluate_line("").strip())

    def test_expand_empty_returns_empty(self):
        self.assertEqual("", D.expand_line(""))

    def test_reply_never_empty(self):
        self.assertTrue(D.peer_reply().strip(), "PEER 应答不能是空串")

    def test_repeat_can_be_disabled(self):
        line = D.peer_reply("他搭积木", "很高", "在搭什么", include_repeat=False)
        self.assertNotIn("再说一遍", line)

    def test_labels_cover_all_kinds(self):
        for kind in D.kinds():
            self.assertIn(kind, D.labels())


if __name__ == "__main__":
    unittest.main(verbosity=2)
