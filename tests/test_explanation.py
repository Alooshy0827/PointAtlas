import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import explanation as exp
from backend.provenance import source_md5


def answered(label, text, question="", **detail):
    row = {"Title":label+"观察笔记","AuthorName":"阿禾","ContentText":text,
           "Url":"https://zhuanlan.zhihu.com/p/23"}
    d = dict(status="recognized", label=label, **detail)
    with patch.object(exp, "search_posts", AsyncMock(return_value=[row])):
        return asyncio.run(exp.explain_detail(d, question))


class ExplanationTests(unittest.TestCase):
    def setUp(self):
        # These tests also cover quota outages. Never spend live API credits here.
        patcher = patch.object(exp, "narrate", AsyncMock(side_effect=exp.ZhidaUnavailable("test_offline")))
        self.narrate = patcher.start()
        self.addCleanup(patcher.stop)


    def test_fallback_keeps_first_person_in_attributed_quote(self):
        passage = "去年冬天，我在树林里捡到了一枚松果，表面覆着薄霜。"
        answer = answered("松果", passage)
        self.assertEqual(answer["kind"], "story")
        self.assertIn("阿禾", answer["text"])
        self.assertIn("阿禾写道：“去年冬天，我在树林里捡到", answer["text"])
        self.assertIn(answer["source"]["evidence"], passage)
        self.assertEqual(answer["source"]["source_md5"], source_md5(answer["source"]))

    def test_unavailable_photo_narration_quotes_the_source_photo_observation(self):
        source = dict(author="阿禾", title="分享你拍到的昆虫照片", evidence="这只蝴蝶的翅膀上有两条细纹。")
        result = asyncio.run(exp._narrate_source("science", source, "翅膀", "翅膀", "", ""))
        self.assertEqual(result["narration"], "excerpt")
        self.assertEqual(result["source"], source)
        self.assertNotIn("source_md5", result["source"])
        self.assertIn("知乎作者阿禾说的是原文里的那张照片。", result["text"])
        self.assertIn("“" + source["evidence"] + "”", result["text"])

    def test_concrete_detail_ahead_of_an_unspecified_claim(self):
        answer = answered("上海站", "这些创新使上海站形成了全新的设计。上海站设有南北两个进站口，方便南北两边的乘客进出。")
        self.assertEqual(answer["kind"], "science")
        self.assertIn("南北两个进站口", answer["text"])
        self.assertTrue(answer["source"]["evidence"].startswith("上海站设有南北两个进站口"))

    def test_short_sourced_science_preserves_hedge(self):
        answer = answered("树叶","有些树叶在秋天可能会变成红色。")
        self.assertIn("可能", answer["text"])
        self.assertIn("有些", answer["text"])

    def test_outage_and_empty_are_distinct_and_no_forged_source(self):
        d = {"status":"recognized", "label":"松果"}
        for outcome, expected in ((AsyncMock(return_value=[]),"no_match"),
                                  (AsyncMock(side_effect=exp.SearchUnavailable()),"unavailable")):
            with patch.object(exp,"search_posts",outcome):
                result = asyncio.run(exp.explain_detail(d))
                self.assertEqual(result["status"], expected)
                self.assertIsNone(result["source"])

    def test_unconfigured_search_is_not_an_empty_result_or_a_network_diagnosis(self):
        search = AsyncMock(side_effect=exp.SearchUnavailable("cli_unconfigured", auth=True))
        with patch.object(exp, "search_posts", search):
            result = asyncio.run(exp.explain_detail({"status": "recognized", "label": "茶杯"}))
        self.assertEqual(result["status"], "unavailable")
        self.assertTrue(result["search_access_unavailable"])
        self.assertIsNone(result["source"])
        self.assertNotIn("网络", result["text"])
        self.assertNotIn("cli_unconfigured", str(result))

    def test_one_refined_query_after_no_evidence(self):
        d = {"label":"杯柄", "object":"咖啡杯", "status":"recognized"}
        hit = {"Title":"咖啡杯的设计", "AuthorName":"小禾", "Url":"https://zhuanlan.zhihu.com/p/92",
               "ContentText":"咖啡杯的杯把呈圆环状，方便手指穿过去。"}
        search = AsyncMock(side_effect=[[], [hit]])
        with patch.object(exp, "search_posts", search):
            answer = asyncio.run(exp.explain_detail(d))
        self.assertEqual(answer["source"]["url"], hit["Url"])
        self.assertEqual(search.await_count, 2)
        self.assertEqual(answer["query"], search.await_args.args[0])

    def test_retry_keeps_the_animal_and_part_but_drops_narrowing_terms(self):
        detail = dict(status="recognized", object="熊", label="耳朵")
        with patch.object(exp, "search_posts", AsyncMock(return_value=[])) as search:
            result = asyncio.run(exp.explain_detail(detail))
        self.assertEqual([call.args[0] for call in search.await_args_list],
                         ["熊 耳朵 听声音 特点", "熊 耳朵 科普 特点"])
        self.assertEqual(result["status"], "no_match")

    def test_first_click_retries_refused_fact_and_uses_new_evidence(self):
        detail = dict(status="recognized", label="水壶")
        old = dict(Title="水壶观察", AuthorName="阿禾", ContentText="水壶通常可以盛放饮用水。", Url="https://zhuanlan.zhihu.com/p/42")
        new = dict(Title="壶嘴的设计", AuthorName="小石", ContentText="水壶的壶嘴用来引导水流。", Url="https://zhuanlan.zhihu.com/p/43")
        self.narrate.side_effect = [exp.ZhidaInsufficient(), "小石解释，壶嘴能引导水流。"]
        with patch.object(exp, "search_posts", AsyncMock(side_effect=[[old], [old, new]])) as search:
            answer = asyncio.run(exp.explain_detail(detail))
        self.assertEqual([call.args[0] for call in search.await_args_list], ["水壶", "水壶 原理 科普"])
        self.assertEqual([call.kwargs["source"]["url"] for call in self.narrate.await_args_list], [old["Url"], new["Url"]])
        self.assertEqual((answer["narration"], answer["query"], answer["source"]["url"]),
                         ("zhida", "水壶 原理 科普", new["Url"]))

    def test_repeated_or_insufficient_evidence_stops_within_two_searches(self):
        detail = dict(status="recognized", label="水壶")
        old = dict(Title="水壶观察", AuthorName="阿禾", ContentText="水壶通常可以盛放饮用水。", Url="https://zhuanlan.zhihu.com/p/42")
        new = dict(old, ContentText="水壶的壶嘴用来引导水流。")
        self.narrate.side_effect = exp.ZhidaInsufficient()
        for batches, narrations in (([[old], [old]], 1), ([[old], [new]], 2), ([[], [new]], 1)):
            with self.subTest(batches=batches), patch.object(exp, "search_posts", AsyncMock(side_effect=batches)) as search:
                self.narrate.reset_mock()
                answer = asyncio.run(exp.explain_detail(detail))
                self.assertEqual((search.await_count, self.narrate.await_count), (2, narrations))
                self.assertEqual((answer["status"], answer["narration"], answer["source"]), ("no_match", "none", None))

    def test_followup_refusal_is_final_for_the_fresh_search(self):
        hit = dict(Title="水壶观察", AuthorName="阿禾", ContentText="水壶通常可以盛放饮用水。", Url="https://zhuanlan.zhihu.com/p/42")
        self.narrate.side_effect = exp.ZhidaInsufficient()
        with patch.object(exp, "search_posts", AsyncMock(return_value=[hit])) as search:
            answer = asyncio.run(exp.explain_detail(dict(status="recognized", label="水壶"), "能解释一下吗？"))
        search.assert_awaited_once()
        self.narrate.assert_awaited_once()
        self.assertEqual((answer["status"], answer["source"]), ("no_match", None))

    def test_explicit_evidence_refusal_can_replace_a_story_with_a_fact(self):
        story = dict(Title="海边笔记", AuthorName="阿禾", ContentText="去年夏天，我在海边捡到了一枚贝壳。",
                     Url="https://zhuanlan.zhihu.com/p/42")
        fact = dict(Title="贝壳的结构", AuthorName="小石", ContentText="贝壳能够保护里面柔软的身体。",
                    Url="https://zhuanlan.zhihu.com/p/43")
        self.narrate.side_effect = [exp.ZhidaInsufficient("evidence_insufficient"), "小石说，贝壳能保护柔软的身体。"]
        with patch.object(exp, "search_posts", AsyncMock(side_effect=[[story], [fact]])) as search:
            answer = asyncio.run(exp.explain_detail(dict(status="recognized", label="贝壳")))
        self.assertEqual(search.await_count, 2)
        self.assertEqual([call.kwargs["kind"] for call in self.narrate.await_args_list], ["story", "science"])
        self.assertEqual(answer["source"]["url"], fact["Url"])

    def test_explicit_refusal_uses_other_post_in_same_batch_and_keeps_its_credit(self):
        story = dict(Title="海边笔记", AuthorName="阿禾", ContentText="去年夏天，我在海边捡到了一枚贝壳。",
                     Url="https://zhuanlan.zhihu.com/p/42")
        fact = dict(Title="贝壳的结构", AuthorName="小石", ContentText="贝壳能够保护里面柔软的身体。",
                    Url="https://zhuanlan.zhihu.com/p/43")
        detail = dict(status="recognized", label="贝壳")
        events = []
        self.narrate.side_effect = [exp.ZhidaInsufficient("evidence_insufficient"), "小石讲了贝壳保护身体的作用。"]
        with patch.object(exp, "search_posts", AsyncMock(side_effect=[[story, fact]])) as search:
            answer = asyncio.run(exp.explain_detail(detail, on_progress=lambda e, d: events.append((e, d))))
            credit = asyncio.run(exp.explain_detail({**detail, "previous_explanation": answer}, "谁写的？"))
        search.assert_awaited_once()
        self.assertEqual([c.kwargs["source"]["url"] for c in self.narrate.await_args_list], [story["Url"], fact["Url"]])
        self.assertEqual(answer["query"], search.await_args.args[0])
        self.assertEqual([d["author"] for e, d in events if e == "matched"], ["阿禾", "小石"])
        self.assertEqual([d.get("source_md5") for e, d in events if e == "matched"],
                         [source_md5(story), source_md5(fact)])
        self.assertEqual((answer["source"]["url"], credit["source"], credit["narration"]),
                         (fact["Url"], answer["source"], "attribution"))
        self.assertIn("小石", credit["text"])

    def test_perspective_explanation_recomputes_source_md5(self):
        self.narrate.side_effect = None
        self.narrate.return_value = "阿禾讲到，蚕茧可以保护里面的蛹。"
        perspective = {
            "author": "阿禾", "title": "蚕茧的用处", "kind": "science",
            "url": "https://www.zhihu.com/question/10/answer/20",
            "evidence": "蚕茧可以保护里面的蛹，让它安稳生长。",
        }
        result = asyncio.run(exp.explain_perspective(perspective, "蚕茧"))
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["source"]["source_md5"], source_md5(perspective))

    def test_second_same_batch_refusal_finishes_without_source_or_third_narration(self):
        rows = [
            dict(Title="海边笔记", AuthorName="阿禾", ContentText="去年夏天，我在海边捡到了一枚贝壳。",
                 Url="https://zhuanlan.zhihu.com/p/42"),
            dict(Title="贝壳的结构", AuthorName="小石", ContentText="贝壳能够保护里面柔软的身体。",
                 Url="https://zhuanlan.zhihu.com/p/43"),
        ]
        self.narrate.side_effect = exp.ZhidaInsufficient("evidence_insufficient")
        with patch.object(exp, "search_posts", AsyncMock(side_effect=[rows])) as search:
            answer = asyncio.run(exp.explain_detail(dict(status="recognized", label="贝壳")))
        self.assertEqual((search.await_count, self.narrate.await_count), (1, 2))
        self.assertEqual((answer["status"], answer["source"]), ("no_match", None))

    def test_refined_search_cannot_resubmit_a_clipped_copy_of_refused_evidence(self):
        original = dict(Title="水壶原理", AuthorName="小路", Url="https://zhuanlan.zhihu.com/p/81",
                        ContentText="水壶的壶嘴用来引导水流，但不能保证壶里的水已经放凉。")
        clipped = dict(original, ContentText="水壶的壶嘴用来引导水流。")
        self.narrate.side_effect = exp.ZhidaInsufficient("evidence_insufficient")
        with patch.object(exp, "search_posts", AsyncMock(side_effect=[[original], [clipped]])) as search:
            answer = asyncio.run(exp.explain_detail(dict(status="recognized", label="水壶")))
        self.assertEqual((search.await_count, self.narrate.await_count), (2, 1))
        self.assertEqual((answer["status"], answer["source"]), ("no_match", None))

    def test_privacy_or_attribution_refusal_cannot_trigger_a_retry(self):
        fact = dict(Title="贝壳的结构", AuthorName="小石", ContentText="贝壳能够保护里面柔软的身体。",
                    Url="https://zhuanlan.zhihu.com/p/43")
        for reason in ("private_or_unsafe_input", "no_attribution"):
            with self.subTest(reason=reason), patch.object(exp, "search_posts", AsyncMock(return_value=[fact])) as search:
                self.narrate.side_effect = exp.ZhidaInsufficient(reason)
                answer = asyncio.run(exp.explain_detail(dict(status="recognized", label="贝壳")))
                search.assert_awaited_once()
                self.assertEqual((answer["status"], answer["source"]), ("no_match", None))

    def test_followup_refused_for_privacy_or_identity_never_searches_for_another_post(self):
        previous = {"kind": "science", "text": "阿禾讲解水壶的用途。",
                    "source": {"author": "阿禾", "title": "水壶观察", "url": "https://zhuanlan.zhihu.com/p/42",
                               "evidence": "水壶通常可以盛放饮用水。"}}
        detail = dict(status="recognized", label="水壶", previous_explanation=previous)
        with patch.object(exp, "search_posts", AsyncMock()) as search:
            for reason in ("private_or_unsafe_input", "no_attribution", "cannot_identify_users_photo"):
                with self.subTest(reason=reason):
                    self.narrate.side_effect = exp.ZhidaInsufficient(reason)
                    answer = asyncio.run(exp.explain_detail(detail, "能换个说法吗？"))
                    self.assertEqual((answer["status"], answer["source"]), ("no_match", None))
            search.assert_not_awaited()

    def test_narration_uses_selected_source_not_model_metadata(self):
        self.narrate.side_effect = None
        self.narrate.return_value = "阿禾解释，秋天有些树叶可能会变红。"
        result = answered("树叶", "有些树叶在秋天可能会变成红色。")
        self.assertEqual(result["narration"], "zhida")
        self.assertEqual(self.narrate.await_args.kwargs["source"], result["source"])
        self.assertEqual(self.narrate.await_args.kwargs["kind"], "science")
        self.assertEqual(result["text"], self.narrate.return_value)

    def test_first_person_story_uses_story_prompt(self):
        self.narrate.side_effect = None
        self.narrate.return_value = "阿禾写过，作者在树林里捡到了一枚松果。"
        result = answered("松果", "去年冬天，我在树林里捡到了一枚松果，表面覆着薄霜。")
        self.assertEqual((result["kind"], result["narration"]), ("story", "zhida"))
        self.assertEqual(self.narrate.await_args.kwargs["kind"], "story")

    def test_oddly_worded_followup_can_reuse_evidence(self):
        old = answered("树叶", "有些树叶在秋天可能会变成红色。")
        self.narrate.side_effect = None
        old.update(perspectives=[{"id": "p0", "author": "小草"}, {"id": "p1", "author": "阿禾"}],
                   active_perspective_id="p1")
        self.narrate.return_value = "阿禾说，有些树叶秋天可能变红。"
        d = dict(status="recognized", label="树叶", previous_explanation=old)
        with patch.object(exp, "search_posts", AsyncMock(side_effect=AssertionError("unneeded search"))):
            answer = asyncio.run(exp.explain_detail(d, "刚刚说它会变成什么颜色呀？"))
        self.assertEqual(answer["narration"], "zhida")
        self.assertEqual(answer["source"], old["source"])
        self.assertEqual(self.narrate.await_args.kwargs["previous_text"], old["text"])
        self.assertEqual(answer.get("active_perspective_id"), "p1")
        self.assertEqual(answer["perspectives"], old["perspectives"])
        self.assertEqual(self.narrate.await_args.kwargs["question"], "刚刚说它会变成什么颜色呀？")

    def test_followup_seeks_new_evidence_only_when_needed(self):
        old = answered("树叶", "有些树叶在秋天可能会变成红色。")
        self.narrate.side_effect = [exp.ZhidaInsufficient(), "阿禾讲到，树叶能利用阳光制造养分。"]
        row = dict(Title="树叶有什么用", AuthorName="阿禾",
                   ContentText="树叶可以利用阳光制造养分，帮助树木生长。",
                   Url="https://zhuanlan.zhihu.com/p/89")
        d = dict(status="recognized", label="树叶", previous_explanation=old)
        with patch.object(exp, "search_posts", AsyncMock(return_value=[row])) as search:
            answer = asyncio.run(exp.explain_detail(d, "那它有什么用？"))
        search.assert_awaited_once()
        self.assertEqual(answer["source"]["url"], row["Url"])
        self.assertEqual(answer["narration"], "zhida")
        self.assertEqual(self.narrate.await_args.kwargs["previous_text"], old["text"])

    def test_insufficient_evidence_never_becomes_an_invented_answer(self):
        self.narrate.side_effect = exp.ZhidaInsufficient()
        answer = answered("树叶", "有些树叶在秋天可能会变成红色。", question="这个人姓什么？")
        self.assertEqual((answer["status"], answer["narration"]), ("no_match", "none"))
        self.assertIsNone(answer["source"])

    def test_outage_preserves_literal_source_metadata(self):
        answer = answered("树叶", "有些树叶在秋天可能会变成红色。")
        self.assertEqual(answer["narration"], "excerpt")
        self.assertEqual(answer["source"]["author"], "阿禾")
        self.assertIn(answer["source"]["evidence"], answer["text"])
        self.assertEqual(answer["source"]["evidence"], "有些树叶在秋天可能会变成红色")

    def test_private_followup_stays_local(self):
        with patch.object(exp, "search_posts", AsyncMock(side_effect=AssertionError("search during private query"))):
            answer = asyncio.run(exp.explain_detail(
                dict(status="recognized", label="猫咪"), "我叫张三，猫为什么会眨眼？"))
        self.narrate.assert_not_awaited()
        self.assertEqual(answer["status"], "no_match")

    def test_where_from_reuses_actual_previous_source(self):
        old = answered("蜂巢", "蜂巢的材料——蜂蜡，具有优异的物理特性。")
        d = {"label":"蜂巢", "status":"recognized", "previous_explanation":old}
        with patch.object(exp,"search_posts", AsyncMock(side_effect=AssertionError("unneeded call"))):
            answer = asyncio.run(exp.explain_detail(d, "这段从哪来？"))
            self.assertEqual(answer["source"], old["source"])


    def test_scene_context_searched_first_and_falls_back_gracefully(self):
        d = {"status": "recognized", "label": "勺子", "object": "", "scene_context": "咖啡"}
        cafe = {"Title": "喝咖啡中的知识", "AuthorName": "伊鸭咿呀哟",
                "Url": "https://zhuanlan.zhihu.com/p/676750382",
                "ContentText": "咖啡的勺子用法也很讲究，它是在你加完糖和牛奶后用来搅拌的。"}
        search = AsyncMock(return_value=[cafe])
        with patch.object(exp, "search_posts", search):
            answer = asyncio.run(exp.explain_detail(d))
        self.assertEqual(search.await_args.args[0], "咖啡 勺子")
        self.assertEqual(answer["source"]["url"], cafe["Url"])

        # When scene-grounded search yields nothing, Attempt 2 drops scene_context gracefully.
        d2 = {"status": "recognized", "label": "镜子", "object": "", "scene_context": "卧室"}
        mirror = {"Title": "为什么镜子能颠倒左右？", "AuthorName": "科普中国",
                  "Url": "https://zhuanlan.zhihu.com/p/12345",
                  "ContentText": "镜子能够反射光线，让人看到清晰的像。"}
        search2 = AsyncMock(side_effect=[[], [mirror]])
        with patch.object(exp, "search_posts", search2):
            answer2 = asyncio.run(exp.explain_detail(d2))
        self.assertEqual([c.args[0] for c in search2.await_args_list], ["卧室 镜子", "镜子 科普 特点"])
        self.assertEqual(answer2["source"]["url"], mirror["Url"])


if __name__ == "__main__":
    unittest.main()
