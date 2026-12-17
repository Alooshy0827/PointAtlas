"""Regression checks for subject identity, follow-up intent and child-facing prose."""
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import narration_audit as audit, source_match as sm, zhida_narrator as gen
from backend.agents import explanation as exp


def row(body, title="老物件", index=1):
    return dict(ContentText=body, Title=title, AuthorName=f"作者{index}",
                Url=f"https://www.zhihu.com/question/100/answer/{index}")


class EvidenceTests(unittest.TestCase):
    def test_topic_switch_is_not_evidence_for_the_old_subject(self):
        switched = row("说完了车轮，我们再来聊聊车灯，车灯通常安装在车头用来照亮前方。", "车轮和车灯")
        detail = {"label": "车轮", "point_target": "object"}
        self.assertIsNone(sm.match_source([switched], detail, ["车轮"]))
        primary = dict(url=row("", index=2)["Url"], title="车轮", author="作者2", evidence="车轮用来支撑车身")
        views = sm.match_perspectives([switched], detail, ["车轮"], "science", primary)
        self.assertEqual(len(views), 1)

    def test_no_topic_switch_in_appended_context(self):
        hit = row("车轮通常由轮圈和轮胎组成。说完车轮，再看车灯，车灯能用来照明。")
        source = sm.match_source([hit], {"label": "车轮"}, ["车轮"])[1]
        self.assertNotIn("车灯", source["evidence"])

    def test_an_unconfirmed_named_variant_is_not_the_generic_object(self):
        hit = row("折叠自行车（又称便携自行车）通常装有能折叠的车架。", "折叠自行车")
        self.assertIsNone(sm.match_source([hit], {"label": "自行车", "point_target": "object"}, ["自行车"]))
        self.assertIsNotNone(sm.match_source([hit], {"label": "折叠自行车", "point_target": "object"}, ["折叠自行车"]))

    def test_prefer_visible_action_and_effect_over_an_unrelated_list(self):
        hits = [row("风车通常由塔架、底座和几个机械部件组成。"),
                row("风吹在风车的叶片上，叶片就会转起来。", index=2)]
        source = sm.match_source(hits, {"label": "风车", "point_target": "object"}, ["风车"])[1]
        self.assertIn("叶片", source["evidence"])

    def test_mounting_question_requires_requested_location_and_reason(self):
        q = "这个小灯为什么要装在帽檐上？"
        self.assertFalse(audit.answers_followup("小灯用来照明，底座能固定小灯。", q, "小灯"))
        self.assertFalse(audit.answers_followup("小灯装在帽檐上。", q, "小灯"))
        self.assertTrue(audit.answers_followup("小灯装在帽檐上，能照亮眼前的路。", q, "小灯"))

    def test_where_requires_contact_point_not_motion_or_parroting(self):
        q = "风吹到哪里，风车才会转起来？"
        self.assertFalse(audit.answers_followup("风吹到风车上，风车就会转起来。", q, "风车"))
        self.assertTrue(audit.answers_followup("风吹到叶片上，带动风车转动。", q, "风车"))

    def test_enumeration_requires_actual_examples(self):
        q = "它们分为哪几类？"
        self.assertFalse(audit.answers_followup("按大小分为几类。", q, "乐器"))
        self.assertTrue(audit.answers_followup("文中列出了吹奏、拉弦、弹拨和打击乐器。", q, "乐器"))
        self.assertTrue(audit.answers_followup("乐器分为吹奏、拉弦、弹拨和打击乐器。", q, "乐器", require_signal=True))


class GenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_reject_invented_second_sentence_even_when_first_is_correct(self):
        source = dict(evidence="轮子的边缘装有叶片，水流冲击叶片，带动轮子转动", author="小林")
        result = dict(status="ok", text="水流冲击叶片，带动轮子转动。微型电机负责自动散热。")
        with patch.object(gen, "_request_qwen_followup", AsyncMock(return_value=result)):
            with self.assertRaises(gen.ZhidaUnavailable):
                await gen.narrate_followup_qwen(kind="science", source=source, label="轮子",
                                                question="水推到哪里？", previous_text="")

    async def test_followup_enumeration_reuses_citation_and_still_needs_review(self):
        source = dict(evidence="它们分为吹奏、拉弦、弹拨和打击乐器", author="小林",
                      title="乐器分类", url=row("")["Url"])
        prev = dict(source=source, text="这篇文章介绍乐器。", kind="science", query="乐器")
        draft = dict(status="ok", text="文中列出了吹奏、拉弦、弹拨和打击乐器。")
        with (patch.object(gen, "_request_qwen_followup", AsyncMock(return_value=draft)),
              patch.object(exp, "qwen_followup_available", return_value=True),
              patch.object(exp, "narration_provider", return_value="qwen"),
              patch.object(exp, "search_posts", AsyncMock(return_value=[])) as search,
              patch.object(exp, "audit_narration_llm", AsyncMock(return_value=audit.AuditDecision(True))) as review):
            out = await exp.explain_detail({"label": "乐器", "open_label": True, "status": "recognized",
                                            "previous_explanation": prev}, "它们分为哪几类？")
        search.assert_not_called()
        review.assert_awaited_once()
        self.assertEqual(out["source"]["url"], source["url"])
        self.assertIn("打击乐器", out["text"])

    async def test_author_from_another_relevant_view_is_kept_in_sync(self):
        src = dict(url=row("")["Url"], title="风车历史", author="小唐", evidence="风车是古老的机械装置")
        part = dict(url=row("", index=2)["Url"], title="风车原理", author="小张",
                    evidence="风吹到风车的叶片上，叶片就会转起来")
        prev = dict(source=src, text="风车的历史很长。", kind="science", query="风车",
                    active_perspective_id="p1", perspectives=[dict(src, id="p1", kind="science"),
                                                             dict(part, id="p0", kind="science")])
        detail = dict(label="风车", status="recognized", open_label=True, previous_explanation=prev)
        draft = dict(status="ok", text="风吹到叶片上，叶片就会转起来。")
        with (patch.object(gen, "_request_qwen_followup", AsyncMock(return_value=draft)),
              patch.object(exp, "qwen_followup_available", return_value=True),
              patch.object(exp, "narration_provider", return_value="qwen"),
              patch.object(exp, "search_posts", AsyncMock(return_value=[])) as search,
              patch.object(exp, "audit_narration_llm", AsyncMock(return_value=audit.AuditDecision(True)))):
            out = await exp.explain_detail(detail, "风吹到哪里，风车才会转起来？")
        search.assert_not_called()
        self.assertEqual(out["active_perspective_id"], "p0")
        self.assertEqual(out["source"]["url"], part["url"])
        self.assertIn(part["author"], out["text"])
        self.assertEqual(prev["active_perspective_id"], "p1")

    async def test_review_cannot_invent_a_fastener_for_an_uncited_retry(self):
        question = "为什么挂在横杆上？"
        body = "挂在横杆上能让布帘在前后两侧自然垂下。"
        with (patch.object(audit, "narration_audit_enabled", return_value=True),
              patch.object(audit, "_request_qwen_followup", AsyncMock(return_value={
                  "pass": False, "fix_hint": "请补充靠穿钉固定的原理。"})) as request):
            decision = await audit.audit_narration_llm(body, label="布帘", question=question,
                                                       narration="third_party_ai")
        request.assert_awaited_once()
        self.assertFalse(decision.passed)
        self.assertNotIn("穿钉", decision.hint)
        self.assertFalse(audit.audit_narration_rules("挂在横杆上是因为穿钉把它牢牢固定了。", label="布帘",
                         question=question, narration="third_party_ai").passed)


class ScopeTests(unittest.TestCase):
    def test_placement_explanation_is_a_contiguous_excerpt_without_conditions(self):
        from backend.agents.answer_focus import position_evidence
        tail = "其中上层放置绘本，下层放置字典"
        passage = "书籍分为绘本、字典两类。" + tail
        self.assertEqual(position_evidence("它们分为哪几类？", passage), tail)
        for q, text in [("按颜色分为哪几类？", passage), ("哪几类？", "有时" + passage),
                        ("哪几类？", "不能这样说。" + passage), ("有什么用？", passage)]:
            self.assertFalse(position_evidence(q, text))

    def test_adjacent_evidence_must_have_a_repeated_subject(self):
        question = "小灯为什么装在帽檐上？"
        detail = dict(label="小灯", point_target="object", open_label=True)
        focus = sm.plan_search(detail, question)[2]
        link = "灯座装在帽檐上。灯座的形状能让光照向前方。灯座是小灯的底座"
        def match(body):
            return sm.match_source([row(body)], detail, ["小灯"], focus, question=question)
        self.assertEqual(match(link)[1]["evidence"], link)
        for broken in (link.replace("灯座的", "车轮的"), link.replace("。灯座的", "。\n\n灯座的")):
            self.assertIsNone(match(broken))

    def test_architectural_and_vehicle_parts_do_not_share_a_domain(self):
        hit = row("车身的横梁通常能提高车架的强度。", "汽车横梁")
        detail = dict(label="横梁", domain="古建筑", point_target="object")
        self.assertIsNone(sm.match_source([hit], detail, ["横梁"]))
        self.assertIsNotNone(sm.match_source([hit], dict(detail, domain="交通"), ["横梁"]))

    def test_nested_inventory_is_omitted_only_on_first_telling(self):
        first = "车轮由轮圈和轮胎组成"
        inventory = "轮胎包括胎冠和胎侧两部分"
        hit = row(first + "，" + inventory)
        def match(question):
            return sm.match_source([hit], {"label": "车轮"}, ["车轮"], question=question)[1]["evidence"]
        self.assertEqual(match(""), first)
        self.assertIn(inventory, match("轮胎由什么组成？"))

    def test_raising_a_part_is_different_from_its_general_function(self):
        question = "为什么要把底板垫高？"
        self.assertFalse(audit.answers_followup("底板能让箱子更牢固。", question, "底板"))
        self.assertTrue(audit.answers_followup("把底板垫高可以给下方留出通风的空隙。", question, "底板"))

    def test_motion_without_a_contact_point_cannot_answer_a_where_question(self):
        self.assertFalse(audit.answers_followup("用力推，门就会打开。", "推到哪里，门才会打开？", "门"))


class FidelityTests(unittest.IsolatedAsyncioTestCase):
    async def test_added_superlative_is_not_a_position(self):
        evidence = "其中上层放置绘本，下层放置字典"
        draft = dict(status="ok", text="最高的上层放置绘本，下层放置字典。", quote=evidence)
        with patch.object(gen, "_request", AsyncMock(return_value=draft)):
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "unsupported_script"):
                await gen.narrate(kind="science", label="书架", source={"author": "小李", "evidence": evidence})

    async def test_mounting_benefit_cannot_be_filled_in_from_the_question(self):
        source = dict(author="小唐", evidence="灯座装在帽檐上。灯座是小灯的底座")
        draft = dict(status="ok", text="灯座装在帽檐上，是为了让小灯固定又显眼。")
        with patch.object(gen, "_request_qwen_followup", AsyncMock(return_value=draft)):
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "unsupported_qwen_script"):
                await gen.narrate_followup_qwen(kind="science", label="小灯", source=source,
                                                question="小灯为什么装在帽檐上？")

    async def test_one_of_the_highest_cannot_become_the_highest(self):
        evidence = "这座山是当地最高的山峰之一"
        draft = dict(status="ok", text="这座山是当地最高的山峰。", quote=evidence)
        with patch.object(gen, "_request", AsyncMock(return_value=draft)):
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "unsupported_script"):
                await gen.narrate(kind="science", label="山峰", source={"author": "小李", "evidence": evidence})

    async def test_uncited_definition_does_not_keep_groundless_absolute(self):
        first = "灯罩能让灯光散开，照得更柔和。"
        draft = dict(status="ok", text=first + "没有它，你根本看不到任何东西。")
        with (patch.object(gen, "_request_third_party_fallback", AsyncMock(return_value=draft)),
              patch.object(audit, "narration_audit_enabled", return_value=False)):
            out = await gen.narrate_third_party_fallback(label="灯罩")
        self.assertEqual(out["text"], first)
