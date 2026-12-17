"""Regression cases for attribution, search sharing, constrained replies and overload."""
import asyncio
from collections import OrderedDict
import unittest
from unittest.mock import patch

from backend import explore_example
from backend.agents import explanation as e, zhida_narrator as z, zhihu_search as search
from backend.agents.narration_audit import audit_narration_rules

SOURCE = {"author": "阿禾", "title": "保温杯", "url": "https://zhuanlan.zhihu.com/p/12",
          "evidence": "有些保温杯用不锈钢制成，夹层能减慢热量传递。"}
PREVIOUS = dict(kind="science", narration="zhida", text="上次了解过保温杯。", source=SOURCE)
CUP = dict(status="recognized", label="保温杯", previous_explanation=PREVIOUS)


class IntentTests(unittest.IsolatedAsyncioTestCase):
    async def test_attribution_survives_search_outage_without_swallowing_origin(self):
        with patch.object(e, "search_posts", side_effect=search.SearchUnavailable()) as fetch, \
                patch.object(e, "qwen_followup_available", return_value=False), \
                patch.object(e, "narrate", side_effect=z.ZhidaInsufficient("evidence_insufficient")):
            for q in ("谁是作者？", "作者是谁？", "这段话的作者是谁？", "你从哪里知道的？", "来源是哪里？"):
                with self.subTest(question=q):
                    r = await e.explain_detail(CUP, q)
                    self.assertEqual(r["narration"], "attribution")
                    self.assertEqual(r["source"]["url"], SOURCE["url"])
            fetch.assert_not_awaited()
            for q in ("咖啡豆的来源是哪里？", "它的热量来源是什么？"):
                r = await e.explain_detail(CUP, q)
                self.assertEqual(r["status"], "unavailable")
                self.assertIsNone(r["source"])
            self.assertEqual(fetch.await_count, 2)

    async def test_same_evidence_can_answer_rephrased_material_questions(self):
        with patch.object(e, "qwen_followup_available", return_value=False), \
                patch.object(e, "search_posts", side_effect=AssertionError("redundant search")), \
                patch.object(e, "narrate", return_value=SOURCE["evidence"]), \
                patch("backend.agents.narration_audit.qwen_followup_available", return_value=False):
            for q in ("它用什么材料做的？", "它的材质是什么？", "它是什么材料做的？"):
                self.assertEqual((await e.explain_detail(CUP, q))["status"], "matched")
                wrong = audit_narration_rules("咖啡杯用于喝咖啡。", question=q, label="咖啡杯")
                self.assertFalse(wrong.passed)

    async def test_sensory_question_skips_lectures_about_unrelated_properties(self):
        old = dict(Title="保温杯", ContentText="保温杯的杯盖可以防止里面的水洒出来。保温杯用来装水。",
                   Url=SOURCE["url"], AuthorName=SOURCE["author"])
        with patch.object(e, "search_posts", return_value=[old]), \
                patch.object(e, "third_party_fallback_available", return_value=True), \
                patch.object(e, "narrate_third_party_fallback", return_value={"text": "杯壁上的小水滴可能来自空气中的水蒸气。"}) as ai, \
                patch.object(e, "_audited_source", side_effect=AssertionError("unrelated passage")):
            result = await e.explain_detail(dict(label="保温杯", status="recognized"), "杯壁为什么湿湿的？")
        ai.assert_awaited_once()
        self.assertEqual(result["narration"], "third_party_ai")

    async def test_purpose_is_not_evidence_of_origin_and_smell_is_not_taste(self):
        use = "湿润的鼻头有助于捕捉气味，让猫咪的嗅觉更加灵敏。"
        cause = "猫咪鼻头的腺体会分泌液体，让鼻头保持湿润。"
        detail = dict(label="鼻头", object="猫咪", status="recognized",
                      previous_explanation={**PREVIOUS, "source": {**SOURCE, "evidence": use}})
        self.assertTrue(e.property_supported(cause, ["湿润"], ("原理",)))
        self.assertFalse(e.property_supported(use, ["湿润"], ("原理",)))
        with patch.object(e, "search_posts", return_value=[]) as fetch, \
                patch.object(e, "third_party_fallback_available", return_value=False), \
                patch.object(e, "_audited_source", return_value={"status": "matched"}) as narrate:
            await e.explain_detail(detail, "那它为什么总是湿湿的？")
            narrate.assert_not_awaited()
            fetch.reset_mock()
            await e.explain_detail(detail, "这和闻味道有什么关系？")
            narrate.assert_awaited_once()
            fetch.assert_not_awaited()
        self.assertFalse(audit_narration_rules(use, question="糖果的味道是甜的吗？", label="糖果").passed)

    async def test_animal_part_keeps_owner_and_does_not_confirm_a_leading_question(self):
        common = dict(label="鼻尖", object_name="猫咪", narration="third_party_ai")
        self.assertFalse(audit_narration_rules("鼻尖能帮我们感知空气冷热。", question="它有什么用？", **common).passed)
        question = "那它为什么总是湿湿的？"
        self.assertFalse(audit_narration_rules("鼻尖总是湿润的，因为有水分。", question=question, **common).passed)
        safe = "猫咪的鼻尖不一定总是湿润，表面有水分时可能看起来湿湿的。"
        self.assertTrue(audit_narration_rules(safe, question=question, **common).passed)
        with patch.object(z, "_request_third_party_fallback", return_value={"status": "ok", "text": safe}) as model, \
                patch("backend.agents.narration_audit.qwen_followup_available", return_value=False):
            await z.narrate_third_party_fallback(label="鼻尖", object_name="猫咪", question=question)
            self.assertIn("猫咪的鼻尖", model.await_args.args[0])

    def test_offline_quiz_is_a_supported_followup(self):
        topic = explore_example._intent("它有什么用？", "name")
        self.assertEqual(topic, "use")
        question = explore_example.quiz(topic)["question"]
        self.assertIn("最初", question)
        self.assertEqual(explore_example._intent(question, topic), "use")
        self.assertIsNone(explore_example._intent("它最初是什么颜色？", topic))

    async def test_more_carries_public_terms_and_skips_private_context(self):
        with patch.object(e, "search_posts", return_value=[]) as fetch, \
                patch.object(e, "third_party_fallback_available", return_value=False):
            for prior, expected in [("这和闻味道有什么关系？", "味道"), ("它为什么湿湿的？", "湿润"),
                                    ("我叫张三，我的地址是什么？", "")]:
                fetch.reset_mock()
                await e.explain_detail(dict(status="recognized", label="鼻尖", object="猫咪", prior_question=prior),
                                       "再多讲一点吧")
                query = fetch.await_args_list[0].args[0]
                self.assertIn(expected, query)
                self.assertNotIn("张三", query)
                self.assertNotIn(prior, query)

    async def test_qwen_stall_uses_zhida_and_missing_zhida_uses_verified_excerpt(self):
        async def wait(**kw):
            await asyncio.Future()
        with patch.object(e, "_QWEN_ATTEMPT", .03), patch.object(e, "_ZHIDA_ATTEMPT", .03), \
                patch.object(e, "qwen_followup_available", return_value=True), \
                patch.object(e, "narrate_followup_qwen", side_effect=wait), \
                patch.object(e, "narrate", return_value=SOURCE["evidence"]) as zhida, \
                patch("backend.agents.narration_audit.qwen_followup_available", return_value=False):
            a = await asyncio.wait_for(e.explain_detail(CUP, "它的材质是什么？"), 1)
            self.assertEqual(a["narration"], "zhida")
            zhida.side_effect = wait
            b = await asyncio.wait_for(e.explain_detail(CUP, "它的材质是什么？"), 1)
            self.assertEqual(b["narration"], "excerpt")
            self.assertEqual(b["source"]["url"], SOURCE["url"])
            self.assertIn(SOURCE["author"], b["text"])
            self.assertIn(SOURCE["evidence"], b["text"])
            with self.assertRaises(z.ZhidaInsufficient):
                await e._narrate_source("science", SOURCE, "保温杯", "保温杯", "能喝咖啡吗？", "")

    async def test_late_supplement_stops_before_outer_deadline(self):
        async def wait(**kw):
            await asyncio.Future()
        deadline = asyncio.get_running_loop().time() + .65
        with patch.object(e, "search_posts", return_value=[]), \
                patch.object(e, "third_party_fallback_available", return_value=True), \
                patch.object(e, "narrate_third_party_fallback", side_effect=wait):
            r = await e.explain_detail(dict(status="recognized", label="保温杯", deadline=deadline))
        self.assertEqual(r["status"], "unavailable")
        self.assertLess(asyncio.get_running_loop().time(), deadline)
        self.assertIsNone(r["source"])


class LocalQuizTests(unittest.IsolatedAsyncioTestCase):
    source = {**SOURCE, "evidence": "蜜蜂建造蜂巢时，用的是自己分泌的蜂蜡。蜂巢里有许多整齐的小格子。"}

    async def test_timeout_and_disabled_provider_can_still_give_an_evidence_only_quiz(self):
        for available in (True, False):
            with patch.object(z, "qwen_followup_available", return_value=available), \
                    patch.object(z, "_request_qwen_followup", side_effect=z.ZhidaUnavailable("qwen_unavailable")) as model:
                quiz = await z.generate_zhihu_quiz(label="蜂巢", source=self.source)
                self.assertEqual(quiz["options"][quiz["answer_index"]], "蜂蜡")
                self.assertIn(quiz["explanation"], self.source["evidence"])
                self.assertEqual(quiz["source_author"], self.source["author"])
                self.assertEqual(model.await_count, int(available))

    async def test_quiz_rejection_negative_and_unsafe_sentences_do_not_generate_a_cloze(self):
        with patch.object(z, "qwen_followup_available", return_value=True), \
                patch.object(z, "_request_qwen_followup", return_value={"available": False}):
            self.assertIsNone(await z.generate_zhihu_quiz(label="蜂巢", source=self.source))
        with patch.object(z, "qwen_followup_available", return_value=False):
            for text in ("蜜蜂建造蜂巢时，用的不是自己分泌的蜂蜡。", "蜜蜂建造蜂巢用的是自己分泌的蜂蜡吗？",
                         "蜂巢的颜色可能有不同。", "我的手机号是13800001234，蜜蜂用自己分泌的蜂蜡建造蜂巢。"):
                self.assertIsNone(await z.generate_zhihu_quiz(label="蜂巢", source={**self.source, "evidence": text}))


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(search, "_post_cache", OrderedDict()))
        self.enterContext(patch.object(search, "_pending_searches", {}))

    async def test_twenty_simultaneous_readers_one_fetch_independent_results(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def upstream(q):
            entered.set()
            await release.wait()
            return [{"Title": q, "Tags": ["原始"]}]
        with patch.object(search, "_fetch_posts", side_effect=upstream) as fetch:
            tasks = [asyncio.create_task(search.search_posts("保温杯")) for _ in range(21)]
            await asyncio.wait_for(entered.wait(), 1)
            tasks.pop().cancel()
            release.set()
            results = await asyncio.gather(*tasks)
            self.assertEqual(len(results), 20)
            results[0][0]["Tags"].clear()
            self.assertTrue(all(result[0]["Tags"] == ["原始"] for result in results[1:]))
            self.assertEqual((await search.search_posts("保温杯"))[0]["Tags"], ["原始"])
            fetch.assert_awaited_once()
            self.assertFalse(search._pending_searches)

    async def test_no_readers_cancel_provider_and_no_failure_or_empty_result_cached(self):
        entered, stopped = asyncio.Event(), asyncio.Event()
        async def slow(q):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()
        with patch.object(search, "_fetch_posts", side_effect=slow):
            task = asyncio.create_task(search.search_posts("树叶"))
            await asyncio.wait_for(entered.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.wait_for(stopped.wait(), 1)
        self.assertFalse(search._pending_searches)
        with patch.object(search, "_fetch_posts", side_effect=[search.SearchUnavailable(), [], [{"Title": "树叶"}]]) as fetch:
            with self.assertRaises(search.SearchUnavailable):
                await search.search_posts("树叶")
            self.assertEqual(await search.search_posts("树叶"), [])
            self.assertEqual(await search.search_posts("树叶"), [{"Title": "树叶"}])
            self.assertEqual(fetch.await_count, 3)
