"""故事搭车字段：防御解析保证故事永不丢，小贴士/小问题按上限截断。"""
import unittest
from unittest import mock

from backend.agents import vlm_story

PAGE = {"text": "小和尚看着乌龟。", "scene": "草地",
        "characters": [{"name": "小和尚"}], "objects": [{"name": "乌龟"}],
        "action": "看", "emotion": "好奇"}


class TestParseStoryBundle(unittest.TestCase):
    def test_valid_json_all_fields(self):
        raw = ('{"story":"小和尚扶起乌龟。","parent_tip":"问问孩子为什么这样做",'
               '"open_question":"你觉得乌龟现在开心吗"}')
        out = vlm_story._parse_story_bundle(raw)
        self.assertEqual(out["story"], "小和尚扶起乌龟。")
        self.assertEqual(out["parent_tip"], "问问孩子为什么这样做")
        self.assertEqual(out["open_question"], "你觉得乌龟现在开心吗")

    def test_plain_text_keeps_story_extras_empty(self):
        out = vlm_story._parse_story_bundle("小和尚扶起乌龟，笑了。")
        self.assertEqual(out["story"], "小和尚扶起乌龟，笑了。")
        self.assertEqual(out["parent_tip"], "")
        self.assertEqual(out["open_question"], "")

    def test_json_code_block(self):
        raw = '```json\n{"story":"故事正文。","parent_tip":"提示"}\n```'
        out = vlm_story._parse_story_bundle(raw)
        self.assertEqual(out["story"], "故事正文。")
        self.assertEqual(out["parent_tip"], "提示")
        self.assertEqual(out["open_question"], "")

    def test_truncated_json_salvages_story(self):
        # 被 max_tokens 截断：没有闭合大括号，JSON 解析失败，仍抠出完整 story
        raw = '{"story":"小和尚扶起乌龟。","parent_tip":"问问孩子为什'
        out = vlm_story._parse_story_bundle(raw)
        self.assertEqual(out["story"], "小和尚扶起乌龟。")
        self.assertEqual(out["parent_tip"], "")
        self.assertEqual(out["open_question"], "")

    def test_empty_raw(self):
        out = vlm_story._parse_story_bundle("")
        self.assertEqual(out["story"], "")
        self.assertEqual(out["parent_tip"], "")
        self.assertEqual(out["open_question"], "")

    def test_story_capped_at_200(self):
        long_story = "小和尚" * 100        # 300 字，无句号
        raw = '{"story":"' + long_story + '"}'
        out = vlm_story._parse_story_bundle(raw)
        self.assertLessEqual(len(out["story"]), 201)

    def test_extras_capped(self):
        raw = ('{"story":"短故事。","parent_tip":"' + "提" * 80 +
               '","open_question":"' + "问" * 60 + '"}')
        out = vlm_story._parse_story_bundle(raw)
        self.assertEqual(len(out["parent_tip"]), 60)
        self.assertEqual(len(out["open_question"]), 40)

    def test_escaped_quotes_in_story(self):
        raw = '{"story":"他说\\"你好\\"。","parent_tip":"","open_question":""}'
        out = vlm_story._parse_story_bundle(raw)
        self.assertIn('你好', out["story"])


class TestGenerateStory(unittest.IsolatedAsyncioTestCase):
    async def test_returns_dict_from_json(self):
        raw = '{"story":"故事。","parent_tip":"提示","open_question":"问题"}'
        with mock.patch.object(vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value=raw)) as call:
            out = await vlm_story.generate_story(PAGE)
        self.assertEqual(out, {"story": "故事。", "parent_tip": "提示",
                               "open_question": "问题"})
        # parse_json=False：自己防御解析，不让坏 JSON 抛错丢故事
        self.assertFalse(call.await_args.kwargs.get("parse_json", False))

    async def test_plain_text_degrades_gracefully(self):
        with mock.patch.object(vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value="纯文本故事。")):
            out = await vlm_story.generate_story(PAGE)
        self.assertEqual(out["story"], "纯文本故事。")
        self.assertEqual(out["parent_tip"], "")
        self.assertEqual(out["open_question"], "")

    async def test_prompt_asks_for_extras(self):
        captured = {}

        async def fake(payload, parse_json=False):
            captured.update(payload)
            return '{"story":"故事。"}'

        with mock.patch.object(vlm_story, "_call_llm", side_effect=fake):
            await vlm_story.generate_story(PAGE, book_context="第1页：小和尚")
        sys_text = captured["messages"][0]["content"]
        self.assertIn("parent_tip", sys_text)
        self.assertIn("open_question", sys_text)
        self.assertIn("第1页", captured["messages"][1]["content"])
        self.assertEqual(captured["max_tokens"], 600)

    async def test_strict_uses_rewrite_prompt(self):
        captured = {}

        async def fake(payload, parse_json=False):
            captured.update(payload)
            return '{"story":"更克制的故事。"}'

        with mock.patch.object(vlm_story, "_call_llm", side_effect=fake):
            await vlm_story.generate_story(PAGE, strict=True)
        self.assertIn("安全重写", captured["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()