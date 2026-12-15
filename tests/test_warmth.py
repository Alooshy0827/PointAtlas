"""温暖陪伴：刘看山的问候与提示语 + 轮换/回滚契约（无游戏机制）。"""
import unittest
from unittest import mock

from app import config as C
from app import state


class TestWarmPools(unittest.TestCase):
    def test_greet_and_praise_pools_exist(self):
        self.assertGreaterEqual(len(C.PROMPT_POOLS["greet"]), 2)
        self.assertGreaterEqual(len(C.PROMPT_POOLS["praise"]), 2)

    def test_index0_is_legacy_for_rollback(self):
        # 第 0 条必须等于旧固定文案，GUIDE_V2=0 时行为不变
        self.assertEqual(C.PROMPT_POOLS["greet"][0], "你好呀，我们一起看书吧")

    def test_rotator_rollback_returns_index0(self):
        rot = state.PromptRotator()
        with mock.patch.object(C, "GUIDE_V2", False):
            self.assertEqual(rot.pick("greet"), C.PROMPT_POOLS["greet"][0])
            self.assertEqual(rot.pick("praise"), C.PROMPT_POOLS["praise"][0])

    def test_rotator_rotates_without_immediate_repeat(self):
        rot = state.PromptRotator()
        with mock.patch.object(C, "GUIDE_V2", True):
            seq = [rot.pick("greet") for _ in range(6)]
        for a, b in zip(seq, seq[1:]):
            self.assertNotEqual(a, b)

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