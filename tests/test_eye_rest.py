"""护眼语音文案安全。"""
import unittest

from tools import voice_prompts as C


class TestEyePools(unittest.TestCase):
    def test_eye_rest_index0_legacy(self):
        self.assertEqual(C.PROMPT_POOLS["eye_rest"][0], C.EYE_REST_TEXT)

    def test_pools_child_safe_no_game(self):
        from backend.agents import content_safety as cs
        for kind in ("eye_rest", "eye_exercise"):
            for line in C.PROMPT_POOLS[kind]:
                self.assertTrue(cs.check_text(line, stage="output").safe, line)
                for bad in ("积分", "得分", "排行榜", "关卡", "奖励", "比赛"):
                    self.assertNotIn(bad, line)


if __name__ == "__main__":
    unittest.main()