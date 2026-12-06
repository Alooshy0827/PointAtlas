"""动作提示词与角色第一人称回答。"""
import unittest
from unittest import mock

from backend.agents import vlm_story

PAGE = {
    "text": "小和尚低头看着乌龟。",
    "scene": "草地上，小和尚坐着，乌龟翻倒在地",
    "characters": [{"name": "小和尚"}],
    "objects": [{"name": "乌龟"}],
    "action": "低头看",
    "emotion": "好奇",
}


class TestMotionPrompt(unittest.IsolatedAsyncioTestCase):
    async def test_uses_llm_prompt(self):
        text = "小和尚抬手向乌龟打招呼，镜头轻微推近，温暖的光，纸张质感，画面稳定"
        with mock.patch.object(vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value=text)):
            out = await vlm_story.generate_motion_prompt(PAGE)
        self.assertEqual(out, text)

    async def test_falls_back_when_llm_fails(self):
        async def boom(*a, **kw):
            raise RuntimeError("local down")

        with mock.patch.object(vlm_story, "_call_llm", side_effect=boom):
            out = await vlm_story.generate_motion_prompt(PAGE)
        self.assertIn("小和尚", out)
        self.assertIn("纸张质感", out)
        self.assertLessEqual(len(out), 120)

    async def test_falls_back_when_too_long(self):
        with mock.patch.object(vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value="很长" * 100)):
            out = await vlm_story.generate_motion_prompt(PAGE)
        self.assertIn("小和尚", out)


class TestCharacterAnswer(unittest.IsolatedAsyncioTestCase):
    async def test_character_in_prompt(self):
        captured = {}

        async def fake(payload, parse_json=False):
            captured.update(payload)
            return "我正低头看这只小乌龟呢。"

        with mock.patch.object(vlm_story, "_call_llm", side_effect=fake):
            out = await vlm_story.answer_in_character(
                "你在干嘛？", "小和尚坐着，乌龟翻倒", "小和尚")
        self.assertIn("小乌龟", out)
        sys_text = captured["messages"][0]["content"]
        self.assertIn("第一人称", sys_text)
        user_text = captured["messages"][1]["content"]
        self.assertIn("小和尚", user_text)
        self.assertIn("你在干嘛", user_text)

    async def test_strict_has_safety_note(self):
        captured = {}

        async def fake(payload, parse_json=False):
            captured.update(payload)
            return "我在这儿呢。"

        with mock.patch.object(vlm_story, "_call_llm", side_effect=fake):
            await vlm_story.answer_in_character(
                "你在干嘛？", "context", "小和尚", strict=True)
        self.assertIn("不安全", captured["messages"][1]["content"])


if __name__ == "__main__":
    unittest.main()
