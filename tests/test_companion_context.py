"""Bounded context for follow-ups on a photo, independent of model availability."""
import json
import unittest
from unittest.mock import patch

from backend.agents import explanation, narration_audit, zhida_narrator
from backend.agents.companion_memory import CompanionMemory, MAX_PHOTO_CONTEXT, MAX_PHOTO_TURNS
from backend.agents.object_detail import unsafe_lookup_text
from backend.agents.zhida_narrator import _safe_input


class PhotoContextTests(unittest.TestCase):
    def test_recent_dialogue_and_last_nudge_survive_a_long_conversation(self):
        memory = CompanionMemory()
        for i in range(1, 13):
            memory.record_turn(detail="咖啡杯", question=f"问题{i}，它为什么这么厚？" * 7,
                               text=f"回答{i}，杯壁的厚薄影响散热。" * 20,
                               guide=f"引导{i}，你猜另一种杯子会怎样？")
        context = memory.build_photo_context("咖啡杯", "我猜也会这样，对吗？")
        self.assertLessEqual(len(context), MAX_PHOTO_CONTEXT)
        self.assertIn("引导12，", context[:240])
        self.assertIn("回答12，", context[:240])
        self.assertNotIn("引导11，", context)
        for i in range(5, 13):
            self.assertIn(f"问题{i}，", context)
            self.assertIn(f"回答{i}，", context)
        self.assertLess(context.index("回答12，"), context.index("回答5，"))

    def test_older_fact_is_selected_from_end_of_answer_not_just_first_mention(self):
        memory = CompanionMemory()
        memory.record_turn(detail="杯把手", text="这是杯壁上可以用手握住的把手。")
        intro = "杯把手和杯子的连接处值得观察。" * 12
        self.assertGreater(len(intro), 160)
        clue = "有空气间隙不一定就能完全隔热。"
        memory.record_turn(detail="杯把手", question="它有什么用？", text=intro + clue)
        memory.record_turn(detail="杯把手", text="也有些把手上画着图案。")
        for i in range(10):
            memory.record_turn(detail="杯把手", question=f"第{i}次观察到了什么？",
                               text="杯子的材质和形状各有特点。" * 15)
        context = memory.build_photo_context("杯把手", "你刚才说的空气间隙和隔热有关吗？")
        self.assertIn(clue, context)
        self.assertIn("对方问(杯把手)：它有什么用？", context)
        self.assertIn("可以用手握住", context)
        self.assertNotIn("画着图案", context)
        self.assertIn("不能当作原文依据", context)
        self.assertLessEqual(len(context), MAX_PHOTO_CONTEXT)

    def test_pronoun_stays_with_active_object_and_comparison_recalls_the_right_one(self):
        memory = CompanionMemory()
        for obj, answer in (("松果", "松树结出松果。"), ("莲蓬", "莲蓬里有莲子。"), ("银杏叶", "秋天的叶子会变黄。")):
            memory.record_turn(detail=obj, question="它是什么样的？", text=answer, guide=f"猜猜{obj}？")
        context = memory.build_photo_context("银杏叶", "它跟季节有什么关系？")
        self.assertIn("对方问(银杏叶)", context)
        self.assertNotIn("松果", context)
        self.assertNotIn("莲蓬", context)
        comparison = memory.build_photo_context("银杏叶", "那和松果有什么区别？")
        self.assertIn("对方问(松果)", comparison)
        self.assertIn("松树结出松果。", comparison)
        self.assertNotIn("莲蓬", comparison)
        self.assertNotIn("猜猜松果", comparison)
        self.assertIn("莲蓬里有莲子", memory.build_photo_context("银杏叶", "和刚才那个一样吗？"))
        self.assertNotIn("我刚顺口反问", memory.build_photo_context("树根", "和银杏叶有什么区别？"))

    def test_sources_stay_separate_and_history_titles_do_not_suppress_fallback(self):
        memory = CompanionMemory()
        memory.record_turn(detail="蜂巢", text="上次讲解中的原句。")
        memory.archive_current_photo()
        memory.record_turn(detail="蜂巢", text="浅棕色。", narration="visual_observation")
        memory.record_turn(detail="蜂巢", text="蜂巢有许多小格。", narration="third_party_ai")
        memory.record_turn(detail="蜂巢", text="这段内容来自知乎。", narration="attribution")
        context = memory.build_photo_context("蜂巢", "它是什么做的？")
        self.assertIn("画面观察：浅棕色。", context)
        self.assertIn("AI补充：蜂巢有许多小格。", context)
        self.assertIn("出处说明：这段内容来自知乎。", context)
        self.assertIn("往日回忆（仅供接话，不能当作原文依据）", context)
        self.assertNotIn("上次讲解中的原句", context)
        self.assertFalse(unsafe_lookup_text(context))
        self.assertTrue(_safe_input(context))

    def test_selecting_a_part_does_not_imply_a_comparison_with_its_owner(self):
        memory = CompanionMemory()
        memory.record_turn(detail="咖啡杯", text="杯身上画有树叶。")
        memory.record_turn(detail="咖啡杯把手", text="把手是弯的。")
        context = memory.build_photo_context("咖啡杯把手", "咖啡杯把手为什么是这个形状？")
        self.assertNotIn("树叶", context)
        compared = memory.build_photo_context("咖啡杯", "它跟咖啡杯把手有什么区别？")
        self.assertIn("把手是弯的", compared)

    def test_private_or_age_limited_tail_removes_whole_field_before_shortening(self):
        for tail in ("我叫小明", "电话号码是１３８００１３８０００", "恐怖", "赌\u200b博"):
            with self.subTest(tail=tail):
                memory = CompanionMemory()
                text = "不应保存的内容" * 60 + tail
                memory.record_turn(detail="荷叶", question=text, text=text, guide=text)
                self.assertNotIn("不应保存", str(memory.photo_turns))
                self.assertNotIn("不应保存", memory.build_photo_context("荷叶", "它有什么用？"))
                self.assertNotIn("不应保存", str(memory.archive_current_photo()))

    def test_old_turns_expire_without_expanding_client_storage_or_crossing_photos(self):
        memory = CompanionMemory()
        memory.record_turn(detail="咖啡杯", question="最早这次看到了什么？", text="这条回答应当过期。")
        memory.record_turn(detail="咖啡杯", question="它为什么可以隔热？", text="空气间隙减少传热。")
        for i in range(MAX_PHOTO_TURNS - 1):
            memory.record_turn(detail="咖啡杯", question="再多讲一点吧", text=f"杯子的颜色有变化{i}。")
        context = memory.build_photo_context("咖啡杯", "什么是空气间隙？")
        self.assertEqual(len(memory.photo_turns), MAX_PHOTO_TURNS)
        self.assertNotIn("应当过期", context)
        self.assertIn("空气间隙减少传热", context)
        self.assertNotIn("空气间隙", str(memory.to_public_dict()))
        memory.archive_current_photo()
        self.assertNotIn("为什么可以隔热", str(memory.to_public_dict()))
        memory.record_turn(detail="咖啡杯", text="新图里杯身是蓝色。", narration="visual_observation")
        context = memory.build_photo_context("咖啡杯", "它和之前的一样吗？")
        self.assertNotIn("空气间隙", context)
        self.assertIn("新图里杯身是蓝色", context)
        memory.reset()
        self.assertEqual(memory.build_photo_context("咖啡杯", "还记得吗？"), "")


class FollowupPromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_recalled_hint_allows_fallback_but_is_not_forwarded_to_it(self):
        memory = CompanionMemory()
        memory.load_client_state({"long_term": [{"items": ["卡环"], "summary": "以前一起看过蓝色卡环。"}]})
        memory.record_turn(detail="卡环", text="这轮看过圆形零件。")
        question = "为什么能固定？"
        context = memory.build_photo_context("卡环", question)
        self.assertIn("蓝色卡环", context)
        self.assertIn("圆形零件", context)
        self.enterContext(patch.object(explanation, "search_posts", return_value=[]))
        self.enterContext(patch.object(explanation, "third_party_fallback_available", return_value=True))
        reply = {"text": "卡环能卡在凹槽里。"}
        with patch.object(explanation, "narrate_third_party_fallback", return_value=reply) as provider:
            result = await explanation.explain_detail(
                dict(label="卡环", status="recognized", photo_context=context), question)
        self.assertEqual(result["narration"], "third_party_ai")
        provider.assert_awaited_once()
        self.assertNotIn("蓝色卡环", str(provider.await_args))
        self.assertNotIn("圆形零件", str(provider.await_args))

    async def test_both_narrators_receive_older_context_separate_from_the_evidence(self):
        memory = CompanionMemory()
        memory.record_turn(detail="蜂巢", text="蜂巢里有许多小格。")
        memory.record_turn(detail="蜂巢", text="之前我们把蜂蜡的样子比作小薄片。")
        for i in range(10):
            memory.record_turn(detail="蜂巢", question=f"第{i}次观察还有什么发现？",
                               text="小格整齐地排在一起，像相邻的小房间。" * 8)
        question = "蜂巢是用蜂蜡做的吗？"
        context = memory.build_photo_context("蜂巢", question)
        self.assertGreater(context.index("小薄片"), 600)
        evidence = "蜜蜂用自己分泌的蜂蜡建造蜂巢。蜂蜡可以被塑造成不同形状。"
        source = dict(author="阿禾", title="蜂巢的材料", evidence=evidence,
                      url="https://zhuanlan.zhihu.com/p/11")
        detail = dict(label="蜂巢", status="recognized", photo_context=context,
                      previous_explanation=dict(source=source, kind="science", text="蜂巢有许多小格。"))
        answer = dict(status="ok", text=evidence, quote=evidence)
        self.enterContext(patch.object(explanation, "search_posts", return_value=[]))
        self.enterContext(patch.object(explanation, "third_party_fallback_available", return_value=False))
        self.enterContext(patch.object(narration_audit, "qwen_followup_available", return_value=False))
        qwen_request = self.enterContext(patch.object(zhida_narrator, "_request_qwen_followup", return_value=answer))
        zhida_request = self.enterContext(patch.object(zhida_narrator, "_request", return_value=answer))
        for qwen, provider, history_key, evidence_key in (
            (True, qwen_request, "近期对话记录", "知乎原文"),
            (False, zhida_request, "上轮讲述", "原文"),
        ):
            with self.subTest(qwen=qwen), patch.object(explanation, "qwen_followup_available", return_value=qwen):
                result = await explanation.explain_detail(detail, question)
                provider.assert_awaited_once()
                fields = json.loads(provider.await_args.args[0].splitlines()[-1])
                self.assertEqual(fields[history_key], context)
                self.assertEqual(fields[evidence_key], evidence)
                self.assertEqual(result["status"], "matched")
                self.assertEqual(result["source"]["author"], "阿禾")
                self.assertNotIn("小薄片", result["text"])


if __name__ == "__main__":
    unittest.main()
