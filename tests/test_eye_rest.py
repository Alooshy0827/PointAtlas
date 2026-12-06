"""护眼/眼保健操：意图路由 + 全状态可用 + 文案温和（无游戏机制）。"""
import unittest
from unittest import mock

from app import config as C
from app import intent as intent_mod
from app import state
from app.state import State


class TestEyeIntent(unittest.TestCase):
    def test_eye_phrases_hit_eye_exercise(self):
        for text in ("做眼保健操", "眼睛累了", "护眼", "眨眨眼", "看看远处",
                     "让眼睛休息"):
            d = intent_mod.decide(text, State.S4)
            self.assertIs(d.intent, intent_mod.Intent.EYE_EXERCISE, text)

    def test_existing_routes_unchanged(self):
        cases = {"下一页": intent_mod.Intent.PAGE_NEXT,
                 "再讲一遍": intent_mod.Intent.REPEAT,
                 "为什么小猪在哭": intent_mod.Intent.ASK,
                 "我不开心": intent_mod.Intent.CHAT,
                 "你好": intent_mod.Intent.GREET}
        for text, want in cases.items():
            self.assertIs(intent_mod.decide(text, State.S4).intent, want, text)

    def test_eye_allowed_every_state(self):
        for st in State:
            self.assertIn(intent_mod.Intent.EYE_EXERCISE, intent_mod.ALLOWED[st], st)


class TestEyePools(unittest.TestCase):
    def test_eye_rest_index0_legacy(self):
        self.assertEqual(C.PROMPT_POOLS["eye_rest"][0], C.EYE_REST_TEXT)

    def test_rotator_rollback(self):
        rot = state.PromptRotator()
        with mock.patch.object(C, "GUIDE_V2", False):
            self.assertEqual(rot.pick("eye_rest"), C.EYE_REST_TEXT)

    def test_pools_child_safe_no_game(self):
        from backend.agents import content_safety as cs
        for kind in ("eye_rest", "eye_exercise"):
            for line in C.PROMPT_POOLS[kind]:
                self.assertTrue(cs.check_text(line, stage="output").safe, line)
                for bad in ("积分", "得分", "排行榜", "关卡", "奖励", "比赛"):
                    self.assertNotIn(bad, line)


if __name__ == "__main__":
    unittest.main()