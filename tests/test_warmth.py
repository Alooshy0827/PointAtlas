"""语音包问候与提示语的完整性和安全。"""
import unittest

from tools import voice_prompts as C


class TestWarmPools(unittest.TestCase):
    def test_greet_and_praise_pools_exist(self):
        self.assertGreaterEqual(len(C.PROMPT_POOLS["greet"]), 2)
        self.assertGreaterEqual(len(C.PROMPT_POOLS["praise"]), 2)

    def test_index0_is_legacy_for_rollback(self):
        # 第 0 条必须等于旧固定文案，GUIDE_V2=0 时行为不变
        self.assertEqual(C.PROMPT_POOLS["greet"][0], "你好呀，我们一起看书吧")

    def test_pools_are_child_safe(self):
        from backend.agents import content_safety as cs
        for kind in ("greet", "praise", "welcome", "idle", "point_miss"):
            for line in C.PROMPT_POOLS[kind]:
                r = cs.check_text(line, stage="output")
                self.assertTrue(r.safe, (kind, line))

    def test_no_game_mechanics_words(self):
        for kind in ("greet", "praise"):
            for line in C.PROMPT_POOLS[kind]:
                for bad in ("积分", "得分", "排行榜", "关卡", "奖励", "徽章", "比赛"):
                    self.assertNotIn(bad, line)


if __name__ == "__main__":
    unittest.main()