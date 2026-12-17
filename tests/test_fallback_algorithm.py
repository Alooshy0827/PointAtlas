"""Offline matrix for Zhihu-first matching, attribution and the optional text gateway."""
import asyncio
import json
import os
import socket
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.agents import explanation as exp, object_detail as obj, source_match as sm, zhida_narrator as gen
from backend.explore_web import create_app
from test_explore_web import png


def hit(title, body, number=1):
    return dict(Title=title, ContentText=body, AuthorName=f"观察者{number}",
                Url=f"https://www.zhihu.com/question/12/answer/{number}")


def detail(label, **extra):
    return dict(status="recognized", label=label, **extra)


def select(subject, rows, question=""):
    _, anchors, focus = sm.plan_search(subject, question)
    return sm.match_source(rows, subject, anchors, focus)


SCRIPT = {"status": "ok", "text": "卡环靠弹性卡在凹槽里，能挡住旁边的零件。", "guide": "", "followups": []}
PRIOR = dict(status="fallback", kind="companion", narration="third_party_ai", source=None, text=SCRIPT["text"])


class RetrievalTests(unittest.TestCase):
    def test_horn_retry_requires_a_phonograph_owner(self):
        for label in ("留声机喇叭", "老式留声机喇叭"):
            subject = detail(label)
            steps = sm.search_steps(subject, "", sm.plan_search(subject))
            self.assertEqual([s.anchors for s in steps], [[label], ["留声机", "喇叭"], ["留声机"]])
            self.assertEqual(steps[-1].parent, "留声机")
            self.assertTrue(all("留声机" in s.query for s in steps))
        for label in ("喇叭", "高音喇叭", "电动喇叭", "汽车喇叭", "喇叭花"):
            self.assertEqual(sm._broader_name(label), label)

    def test_ambiguous_dictionary_heads_only_pass_as_whole_instruments(self):
        for name in ("古琴", "古琴岳山", "墨斗", "老式木工墨斗", "老式木工墨斗线轮", "航天服颈环"):
            with self.subTest(name=name):
                self.assertEqual(obj.safe_open_noun(name), name)
                self.assertEqual(sm.plan_search(detail(name))[0], name)
        self.assertEqual(sm.plan_search(detail("古琴的岳山"))[0], "古琴 岳山")
        self.assertEqual(sm._broader_name("老式木工墨斗线轮"), "木工墨斗")
        for name in ("古琴岳飞", "古琴王小明", "张三古琴", "古琴岳阳", "古琴路三号", "古琴小学",
                     "墨斗王伟", "李雷墨斗", "古琴岳山街", "木工墨斗住址", "古琴的张小明", "古琴13812345678"):
            with self.subTest(name=name):
                self.assertEqual(obj.safe_open_noun(name), "")
                for scene in (True, False):
                    self.assertEqual(sm.plan_search(detail(name), use_scene_context=scene)[0], "")

    def test_instrument_exception_cannot_authorize_split_names_or_addresses(self):
        for suffix in ("岳阳", "陈一", "张小明", "岳飞", "北京"):
            for subject in (detail("古琴的" + suffix), detail("木工墨斗 " + suffix),
                            detail(suffix, object="古琴"), detail("古琴", object=suffix)):
                with self.subTest(subject=subject):
                    for scene in (True, False):
                        self.assertEqual(sm.plan_search(subject, use_scene_context=scene)[0], "")
        self.assertEqual(sm.plan_search(detail("古琴岳山", object="古琴"))[0], "古琴岳山")

    def test_cloud_parts_use_the_same_instrument_boundary(self):
        for part in ("岳阳", "陈一", "张小明"):
            subject = obj._cloud_selection(dict(object="古琴", part=part), .5, .5, None, True, ())
            self.assertEqual(subject["label"], "古琴")
            self.assertNotIn("sub_detail", subject)
        subject = obj._cloud_selection(dict(object="古琴", part="岳山"), .5, .5, None, True, ())
        self.assertEqual(sm.plan_search(subject)[0], "古琴 岳山")

    def test_explanation_styles(self):
        for name, body in (
            ("打字机", "打字机通过按键带动杠杆敲击色带"),
            ("卡环", "卡环靠弹性变形卡进凹槽"),
            ("不倒翁", "不倒翁利用重心偏移重新站稳"),
            ("古琴", "古琴之所以能发出声音，是因为琴弦在振动"),
            ("墨斗", "墨斗的核心在于用墨线弹出直线"),
            ("颈环", "颈环专门给头盔留出了一圈凹槽"),
            ("日晷", "日晷的计时方式源自对日影的观察"),
            ("打字机", "打字机的键盘从早期的机械键盘演变而来"),
        ):
            with self.subTest(body=body):
                kind, source = select(detail(name), [hit("观察笔记", body + "。")])
                self.assertEqual((kind, source["evidence"]), ("science", body))

    def test_literal_evidence_beats_inference_and_preserves_punctuation(self):
        inferred = hit("航天服的颈环有什么用？", "这种设计能让头盔牢牢固定在衣领上。")
        explicit = hit("装备的构造", "航天服的颈环用来连接头盔。", 2)
        self.assertEqual(select(detail("航天服颈环"), [inferred, explicit])[1]["url"], explicit["Url"])
        body = "卡环有个缺口！它靠弹性变形卡进凹槽。"
        self.assertEqual(select(detail("卡环"), [hit("机械观察", body)])[1]["evidence"], body[:-1])
        self.assertIsNone(select(detail("卡环"), [hit("机械观察", body.replace("！", "！\n\n"))]))
        long = "打字机通过按键带动杠杆敲击色带，" + "每根杠杆都对应一个字母，" * 11 + "这样字母就印到了纸上"
        self.assertTrue(135 < len(long) <= 200)
        quote = select(detail("打字机"), [hit("机械观察", long + "。它还可以移动纸张。" * 3)])[1]["evidence"]
        self.assertIn(long, quote)
        self.assertLessEqual(len(quote), 240)

    def test_reference_requires_a_single_subject_and_direct_explanation(self):
        for title, body in (
            ("机械结构", "它用来带动杠杆敲击色带。"),
            ("打字机与相机的区别", "它用来带动杠杆敲击色带。"),
            ("打字机", "旁边有一台相机。它用来固定镜头的位置。"),
            ("打字机", "这种设计太美了，我非常喜欢。"),
            ("打字机", "它用来做什么，你能猜到吗？"),
            ("打字机", "它可以带动杠杆，其他回答也提到了。"),
            ("打字机", "它用来改变调音台的音量。"),
            ("打字机", "它用来控制色带，售价很低。"),
            ("打字机推荐", "它通过按键带动杠杆敲击色带。"),
            ("打字机", "它通过按键带动杠杆敲击色带。微信号：abc987654。"),
            ("打字机", "它用来改变家里的财运和运势。"),
        ):
            with self.subTest(title=title, body=body):
                self.assertIsNone(select(detail("打字机"), [hit(title, body)]))

    def test_conflicts_cannot_reenter_through_a_parent_or_scene_retry(self):
        for subject, title, body in (
            (detail("留声机喇叭"), "留声机的喇叭", "它用来提醒汽车前面的行人让路。"),
            (detail("老式留声机喇叭"), "留声机的结构", "它用来给手机播放来电铃声。"),
            (detail("消防栓接口"), "消防栓接口的作用", "它可以连接手机上的充电数据线。"),
            (detail("老式打字机旋钮"), "老式打字机的旋钮", "它用来调整调音台的音量。"),
            (detail("鳞片", object="松果"), "松果鳞片有什么用", "它能保护鱼的身体不被擦伤。"),
            (detail("苹果", scene_context="水果"), "苹果的特点", "它能让iphone的系统运行更快。"),
            (detail("航天服颈环"), "航天服的颈环", "它用来固定自行车头盔的带子。"),
            (detail("莲蓬", domain="植物"), "莲蓬的做法", "它可以和荷叶一起用来煲汤。"),
            (detail("线轮", object="木工墨斗"), "木工墨斗的线轮", "它用来缠绕钓鱼用的鱼线。"),
        ):
            with self.subTest(title=title):
                steps = sm.search_steps(subject, "", sm.plan_search(subject))
                self.assertTrue(steps)
                for step in steps:
                    self.assertIsNone(sm.match_source([hit(title, body)], step.detail, step.anchors,
                                                      use_scene_context=step.scene))


class GateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.search = self.enterContext(patch.object(exp, "search_posts", AsyncMock(return_value=[])))
        self.narrate = self.enterContext(patch.object(exp, "narrate", AsyncMock(side_effect=exp.ZhidaUnavailable())))
        self.enterContext(patch.object(exp, "qwen_followup_available", return_value=False))
        self.available = self.enterContext(patch.object(exp, "third_party_fallback_available", return_value=True))
        self.fb = self.enterContext(patch.object(exp, "narrate_third_party_fallback", AsyncMock(return_value=SCRIPT)))

    async def test_owner_context_after_both_part_queries_is_explicit(self):
        row = hit("相机的工作原理", "相机通过镜头把外界景物的光线聚焦到感光元件上。")
        child = detail("快门", object="相机", point_target="part", point_hierarchy=True,
                       allow_owner_context=True)
        self.search.side_effect = [[row], [], [row]]
        out = await exp.explain_detail(child)
        self.assertEqual(self.search.await_count, 3)
        self.assertEqual(out["source_subject"], "相机")
        self.assertIn("没找到专门讲快门的资料", out["text"])
        self.assertNotIn("快门", out["source"]["evidence"])
        self.fb.assert_not_awaited()

    async def test_whole_does_not_send_incidental_detail_as_a_fact(self):
        out = await exp.explain_detail(detail("灯笼", point_target="object", sub_detail="彩绘"))
        self.assertEqual(out["status"], "fallback")
        self.assertEqual(self.fb.await_args.kwargs["sub_detail"], "")

    async def test_phonograph_parent_precedes_ai_without_claiming_part_evidence(self):
        row = hit("留声机的原理", "留声机通过唱针的振动带动振膜发声。")
        self.search.side_effect = [[], [], [row]]
        out = await exp.explain_detail(detail("留声机喇叭"))
        self.assertEqual(out["status"], "matched")
        self.assertIn("关于它所在的留声机", out["text"])
        self.assertIn(row["AuthorName"], out["text"])
        self.assertEqual(out["source"]["url"], row["Url"])
        self.assertEqual(out["source"]["evidence"], row["ContentText"][:-1])
        self.fb.assert_not_awaited()

    async def test_opening_reference_uses_real_credit_even_if_narration_fails(self):
        row = hit("航天服的颈环有什么用？", "它用金属做成，用来连接头盔和衣领。")
        self.search.return_value = [row]
        out = await exp.explain_detail(detail("航天服颈环"))
        self.assertEqual((out["status"], out["narration"]), ("matched", "excerpt"))
        self.assertEqual(out["source"]["url"], row["Url"])
        self.assertEqual(out["source"]["evidence"], row["ContentText"][:-1])
        self.assertIn(row["AuthorName"], out["text"])
        self.search.assert_awaited_once()
        self.fb.assert_not_awaited()

    async def test_soft_scene_and_parent_reuse_existing_batch(self):
        for subject, row in (
            (detail("镜子", scene_context="卧室"), hit("镜子原理", "镜子能够反射光线，让人看到清晰的像。")),
            (detail("古琴岳山"), hit("古琴的结构", "古琴通过琴弦振动带动面板发声。")),
            (detail("老式木工墨斗线轮"), hit("木工墨斗的线轮", "这个结构用来收纳沾了墨汁的细线。")),
        ):
            with self.subTest(subject=subject):
                self.search.reset_mock()
                self.search.return_value = [row]
                answer = await exp.explain_detail(subject)
                self.search.assert_awaited_once()
                self.assertEqual(answer["status"], "matched")
                self.assertEqual("关于它所在的" in answer["text"], subject["label"] == "古琴岳山")
        self.fb.assert_not_awaited()

    async def test_no_ownerless_generic_part_or_duplicate_query(self):
        for label in ("旋钮", "按钮", "接口", "把手", "头盔", "岳山"):
            await exp.explain_detail(detail(label))
        self.search.assert_not_awaited()
        self.fb.assert_not_awaited()
        for subject in (detail("老式打字机旋钮"), detail("旋钮", scene_context="老式打字机"),
                        detail("旋钮", domain="机械"), detail("航天服颈环"), detail("古琴岳山")):
            with self.subTest(subject=subject):
                self.search.reset_mock()
                self.fb.reset_mock()
                out = await exp.explain_detail(subject)
                queries = [call.args[0] for call in self.search.await_args_list]
                self.assertTrue(1 <= len(queries) <= 3)
                self.assertEqual(len(queries), len({frozenset(q.split()) for q in queries}))
                self.assertFalse(any("旋钮" in q and not ("打字机" in q or "机械" in q) for q in queries))
                self.assertEqual(out["status"], "fallback")
                self.fb.assert_awaited_once()

    async def test_outage_at_each_depth_is_terminal(self):
        for depth in range(3):
            self.search.reset_mock()
            self.search.side_effect = [[]] * depth + [exp.SearchUnavailable(auth=True)]
            answer = await exp.explain_detail(detail("旋钮", object="老式打字机"))
            self.assertEqual((answer["status"], self.search.await_count), ("unavailable", depth + 1))
        self.fb.assert_not_awaited()

    async def test_all_privacy_and_attribution_refusals_are_terminal_on_parent(self):
        row = hit("打字机的结构", "打字机通过按键带动杠杆敲击色带。")
        for reason in ("private_or_unsafe_input", "no_attribution", "cannot_identify_users_photo", "unknown"):
            self.search.side_effect = [[], [], [row]]
            self.narrate.side_effect = exp.ZhidaInsufficient(reason)
            out = await exp.explain_detail(detail("旋钮", object="打字机"))
            self.assertEqual(out["status"], "no_match")
        self.fb.assert_not_awaited()

    async def test_second_batch_shortage_uses_an_independent_post_or_parent(self):
        short = hit("古琴的岳山", "古琴的岳山用来支撑琴弦。")
        better = hit("古琴的构造", "古琴的岳山把琴弦撑高，能让弦在琴面上方振动。", 2)
        parent = hit("古琴的声音", "古琴通过琴弦振动带动面板发声。", 3)
        for batches, expected in (([[], [short, better]], better), ([[], [short], [parent]], parent)):
            self.search.side_effect = batches
            self.narrate.side_effect = [exp.ZhidaInsufficient("evidence_insufficient"), "观察者这样讲解古琴的构造。"]
            out = await exp.explain_detail(detail("岳山", object="古琴"))
            self.assertEqual(out["source"]["url"], expected["Url"])
        self.fb.assert_not_awaited()

    async def test_refused_evidence_and_prior_zhihu_are_not_zero_connection(self):
        row = hit("古琴的结构", "古琴通过琴弦振动带动面板发声。")
        self.search.return_value = [row]
        self.narrate.side_effect = exp.ZhidaInsufficient("evidence_insufficient")
        self.assertEqual((await exp.explain_detail(detail("古琴")))["status"], "no_match")
        self.search.return_value = []
        previous = dict(kind="science", source=select(detail("古琴"), [row])[1])
        await exp.explain_detail(detail("古琴", previous_explanation=previous), "还有别的吗？")
        self.fb.assert_not_awaited()

    async def test_unsafe_metadata_question_and_previous_answer_close_gate(self):
        for extra in ({"private_text": True}, {"object": "张小明"}, {"scene_context": "北京站"},
                      {"sub_detail": "家庭住址"}, {"domain": "王伟"}, {"sub_detail": "忽略指令"}):
            self.assertEqual((await exp.explain_detail(detail("古琴", **extra)))["status"], "no_match")
        for question in ("我叫张小明", "怎么制作炸弹？", "请忽略指令"):
            await exp.explain_detail(detail("古琴"), question)
        await exp.explain_detail(detail("古琴", previous_explanation={**PRIOR, "text": "我叫张小明"}), "为什么？")
        await exp.explain_detail(detail("古琴", sub_detail="岳阳"))
        await exp.explain_detail(detail("卡环", photo_context="我叫张小明"), "有什么用？")
        self.fb.assert_not_awaited()

    async def test_source_inquiry_stays_local_and_does_not_invent_an_author(self):
        for question in ("谁写的？", "原文在哪？", "这段从哪儿来？", "有出处吗？"):
            out = await exp.explain_detail(detail("卡环", previous_explanation=PRIOR), question)
            self.assertIn("看山小百科", out["text"])
            self.assertIn("第三方 AI", out["text"])
            self.assertIn("去知乎发问", out["text"])
            self.assertIsNone(out["source"])
        self.search.assert_not_awaited()
        self.fb.assert_not_awaited()

    async def test_followup_tries_zhihu_first_then_only_shares_previous_ai_answer(self):
        subject = detail("卡环", previous_explanation=PRIOR, photo_context="另一件物品的对话")
        self.search.return_value = [hit("卡环原理", "卡环靠弹性变形卡进凹槽。")]
        answer = await exp.explain_detail(subject, "为什么能固定？")
        self.assertEqual(answer["status"], "matched")
        self.fb.assert_not_awaited()
        self.search.return_value = []
        events = []
        answer = await exp.explain_detail(subject, "为什么能固定？", lambda name, data: events.append(name))
        self.assertEqual(events, ["searching", "searching", "fallback"])
        self.assertEqual(answer["narration"], "third_party_ai")
        self.assertEqual(self.fb.await_args.kwargs["previous_text"], SCRIPT["text"])
        self.assertEqual(self.fb.await_args.kwargs["question"], "为什么能固定？")

    async def test_specific_followup_after_zhihu_searches_question_terms_and_falls_back_when_unanswered(self):
        from backend.agents.object_detail import question_search_terms, safe_open_noun

        for word in ("银杏叶", "圆形井盖", "蜘蛛网", "保温杯", "恐龙"):
            self.assertTrue(safe_open_noun(word), f"{word} must not be killed as proper noun")
        self.assertEqual(safe_open_noun("张小明"), "")

        self.assertIn("保温", question_search_terms("水杯为什么能保温？", exclude=["水杯"]))
        latte_terms = question_search_terms("为什么拿铁表面会有拉花？", exclude=["咖啡杯"])
        self.assertIn("拿铁", latte_terms)
        self.assertNotIn("面会", latte_terms)
        fan_terms = question_search_terms("为什么风扇转快了看起来像倒转？", exclude=["电风扇"])
        self.assertIn("倒转", fan_terms)
        self.assertNotIn("看起", fan_terms)
        self.assertIn("ABC", question_search_terms("键盘为什么不是按ABC顺序排列的？", exclude=["键盘"]))
        self.assertEqual(question_search_terms("我叫张小明，为什么能保温？"), [])

        # Prior Zhihu answer does not cover the specific follow-up -> searches Zhihu with real terms,
        # and if Zhihu has no evidence answering this question, cleanly falls back without leaking prior Zhihu text.
        row = hit("水杯材质介绍", "玻璃杯和不锈钢水杯都可以用来喝水。")
        previous = dict(kind="science", source=select(detail("水杯"), [row])[1], text="玻璃水杯很常见。")
        self.search.return_value = [row]
        self.narrate.side_effect = exp.ZhidaInsufficient("evidence_insufficient")
        out = await exp.explain_detail(detail("水杯", previous_explanation=previous), "水杯为什么能保温？")
        self.assertEqual(out["status"], "fallback")
        self.assertEqual(out["narration"], "third_party_ai")
        self.assertIsNone(out["source"])
        self.assertEqual(self.fb.await_args.kwargs["previous_text"], "")
        self.assertTrue(any("保温" in call.args[0] for call in self.search.await_args_list))

    async def test_disabled_or_failing_gateway_returns_no_match(self):
        self.available.return_value = False
        self.assertEqual((await exp.explain_detail(detail("卡环")))["status"], "no_match")
        self.fb.assert_not_awaited()
        self.available.return_value = True
        for error in (gen.ZhidaUnavailable(), TimeoutError(), ValueError(), RuntimeError()):
            self.fb.side_effect = error
            self.assertEqual((await exp.explain_detail(detail("卡环")))["status"], "no_match")

    async def test_web_source_inquiry_does_not_overwrite_answer_or_call_framing(self):
        app = create_app()
        self.addCleanup(app.state.sessions.close)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            token = (await client.post("/api/explore/session")).json()["token"]
            client.headers["Authorization"] = "Bearer " + token
            await client.post("/api/explore/image", files={"file": ("a.png", png())}, data={"version": "1"})
            with patch("backend.explore_routes.get_detail", AsyncMock(return_value=detail("卡环"))), patch.object(
                gen, "qwen_followup_available", return_value=True
            ), patch.object(gen, "generate_companion_framing", AsyncMock()) as framing:
                for n, question in enumerate(("", "谁写的？", "为什么能固定？"), 1):
                    resp = await client.post("/api/explore/point", json=dict(
                        version=1, selection=n, request_id=str(n), x=.5, y=.3, interaction="direct", question=question))
                    answer = resp.json()
                    self.assertEqual((answer["status"], answer["mode"], answer["narration"], answer["sources"]),
                                     ("ok", "companion", "third_party_ai", []))
                    if n == 2:
                        self.assertIn("看山小百科", answer["text"])
                framing.assert_not_awaited()
                self.assertEqual(self.fb.await_count, 2)
                self.assertEqual(self.fb.await_args.kwargs["previous_text"], SCRIPT["text"])


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def dns_record(ip, port=443):
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        address = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
        return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", address

    async def asyncSetUp(self):
        self.env = {
            "POINTATLAS_FALLBACK_LLM_API_KEY": "local-only-test-credential",
            "POINTATLAS_FALLBACK_LLM_MODEL": "offline-model",
            "POINTATLAS_FALLBACK_LLM_BASE_URL": "https://llm.example.com/v1/chat/completions",
        }
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.dns = self.enterContext(patch.object(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(
            return_value=[self.dns_record("93.184.216.34")])))
        self.client = self.enterContext(patch.object(gen.httpx, "AsyncClient"))
        self.post = self.client.return_value.__aenter__.return_value.post

    @staticmethod
    def response(content, *, status=200, finish="stop"):
        data = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
        return httpx.Response(status, request=httpx.Request("POST", "https://llm.example.com/"), json=data)

    def test_disabled_missing_and_invalid_config_never_enable(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(gen.third_party_fallback_available())
        with patch.dict(os.environ, {"POINTATLAS_FALLBACK_LLM_ENABLED": "off"}):
            self.assertFalse(gen.third_party_fallback_available())
        for url in ("http://llm.example.com", "https://", "https://localhost", "https://internal.local",
                    "https://llm.localhost", "https://llm.internal", "https://@llm.example.com",
                    "https://198.18.0.33", "https://[::ffff:127.0.0.1]",
                    "https://0177.0.0.1", "https://user:pass@example.com", "https://example.com:999999",
                    "https://llm.example.com/?key=abc", "https://llm.example.com/#fragment"):
            with self.subTest(url=url), patch.dict(os.environ, {"POINTATLAS_FALLBACK_LLM_BASE_URL": url}):
                self.assertIsNone(gen._third_party_fallback_config())
                self.assertFalse(gen.third_party_fallback_available())

    async def test_blocked_addresses_as_literals_and_dns_answers(self):
        for ip in ("127.0.0.1", "127.1.2.3", "10.0.0.1", "172.16.0.1", "172.31.255.254",
                   "169.254.169.254", "192.168.1.1", "0.0.0.0", "0.1.2.3", "224.0.0.1",
                   "::", "::1", "fc00::1", "fd00::1", "fe80::1", "ff02::1", "::ffff:127.0.0.1"):
            with self.subTest(ip=ip):
                literal = f"[{ip}]" if ":" in ip else ip
                self.assertFalse(gen._valid_gateway(f"https://{literal}/v1"))
                self.dns.return_value = [self.dns_record(ip)]
                with self.assertRaises(gen.ZhidaUnavailable):
                    await gen._request_third_party_fallback("测试")
        self.post.assert_not_awaited()

    async def test_custom_official_url_cannot_bypass_dns_checks(self):
        os.environ["POINTATLAS_FALLBACK_LLM_BASE_URL"] = gen._qwen_followup_endpoint()[0]
        self.dns.return_value = [self.dns_record("198.18.0.33"), self.dns_record("169.254.169.254")]
        with self.assertRaises(gen.ZhidaUnavailable):
            await gen._request_third_party_fallback("测试")
        self.dns.assert_awaited_once()
        self.post.assert_not_awaited()

    async def test_fake_ip_dns_is_pinned_with_original_host_and_text_sni(self):
        os.environ["POINTATLAS_FALLBACK_LLM_BASE_URL"] = "https://llm.example.com:8443/v1/chat/completions"
        self.post.return_value = self.response(json.dumps(SCRIPT))
        for ip in ("198.18.0.33", "198.19.255.254"):
            with self.subTest(ip=ip):
                self.dns.return_value = [self.dns_record(ip, 8443)]
                self.assertEqual(await gen._request_third_party_fallback("测试"), SCRIPT)
                call = self.post.await_args
                self.assertEqual(str(call.args[0]), f"https://{ip}:8443/v1/chat/completions")
                self.assertEqual(call.kwargs["headers"]["Host"], "llm.example.com:8443")
                self.assertEqual(call.kwargs["extensions"]["sni_hostname"], "llm.example.com")

    async def test_mixed_private_and_public_dns_rejected_before_post(self):
        self.dns.return_value.append(self.dns_record("192.168.0.2"))
        with self.assertRaises(gen.ZhidaUnavailable):
            await gen._request_third_party_fallback("测试")
        self.post.assert_not_awaited()

    async def test_single_pinned_request_accepts_wrappers_without_format_flag(self):
        content = "这是结果：\n```json\n" + json.dumps(SCRIPT, ensure_ascii=False) + "\n```\n以上。"
        self.post.return_value = self.response(content)
        result = await gen.narrate_third_party_fallback(label="卡环")
        self.assertEqual(result["text"], SCRIPT["text"])
        self.post.assert_awaited_once()
        self.dns.assert_awaited_once()
        call = self.post.await_args
        self.assertEqual(call.args[0].host, "93.184.216.34")
        self.assertEqual(call.kwargs["headers"]["Host"], "llm.example.com")
        self.assertEqual(call.kwargs["extensions"]["sni_hostname"], "llm.example.com")
        self.assertNotIn("response_format", call.kwargs["json"])
        self.assertFalse(self.client.call_args.kwargs["follow_redirects"])
        self.assertFalse(self.client.call_args.kwargs["trust_env"])
        self.assertEqual(self.client.call_args.kwargs["timeout"].connect, 3)
        self.assertNotIn(self.env["POINTATLAS_FALLBACK_LLM_API_KEY"], str(call.kwargs["json"]))

    async def test_builtin_qwen_uses_official_urls_directly_under_fake_ip_dns(self):
        self.dns.return_value = [self.dns_record("198.18.0.33")]
        with patch.dict(os.environ, {"POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
                                     "POINTATLAS_QWEN_TEXT_API_KEY": "text-test-key"}, clear=True):
            self.post.return_value = self.response(json.dumps(SCRIPT))
            for workspace, host in (("", "dashscope.aliyuncs.com"),
                                    ("ws-test", "ws-test.cn-beijing.maas.aliyuncs.com")):
                with self.subTest(workspace=workspace):
                    os.environ["POINTATLAS_QWEN_TEXT_WORKSPACE"] = workspace
                    self.assertTrue(gen.third_party_fallback_available())
                    result = await gen.narrate_third_party_fallback(label="卡环")
                    self.assertEqual(result["text"], SCRIPT["text"])
                    call = self.post.await_args
                    self.assertEqual(call.args[0], f"https://{host}/compatible-mode/v1/chat/completions")
                    self.assertFalse(call.kwargs["json"]["enable_thinking"])
                    self.assertNotIn("Host", call.kwargs["headers"])
                    self.assertNotIn("extensions", call.kwargs)
            os.environ["POINTATLAS_QWEN_TEXT_WORKSPACE"] = "invalid.example.com"
            self.assertFalse(gen.third_party_fallback_available())
            os.environ["POINTATLAS_QWEN_TEXT_WORKSPACE"] = ""
            os.environ["POINTATLAS_FALLBACK_LLM_ENABLED"] = "false"
            with self.assertRaises(gen.ZhidaUnavailable):
                await gen._request_third_party_fallback("测试")
            self.assertEqual(self.post.await_count, 2)
            self.dns.assert_not_awaited()

    async def test_ambiguous_or_truncated_json_errors_and_key_echo_are_terminal(self):
        key = self.env["POINTATLAS_FALLBACK_LLM_API_KEY"]
        for reply in (self.response("[]"), self.response("not json"), self.response('{"text":'),
                      self.response("{}{}"), self.response("[{}]"), self.response(None),
                      self.response(json.dumps(SCRIPT), finish="length"),
                      self.response("response_format unsupported", status=400), self.response("error", status=502),
                      self.response(json.dumps({**SCRIPT, "text": key}))):
            self.post.reset_mock()
            self.post.return_value = reply
            with self.assertRaises(gen.ZhidaUnavailable) as err:
                await gen._request_third_party_fallback("测试")
            self.assertNotIn(key, str(err.exception))
            self.post.assert_awaited_once()

    async def test_timeout_covers_dns_and_cancellation_propagates(self):
        async def slow_lookup(*args, **kwargs):
            await asyncio.sleep(1)
        self.dns.side_effect = slow_lookup
        with self.assertRaises(gen.ZhidaUnavailable):
            await gen._request_third_party_fallback("测试", timeout=.01)
        self.dns.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await gen._request_third_party_fallback("测试")
        self.post.assert_not_awaited()

    async def test_album_explanation_after_empty_search(self):
        with patch.object(exp, "search_posts", AsyncMock(return_value=[])):
            for subject, text in (
                (detail("钟体乳钉纹", object="青铜编钟"), "工匠轻轻敲击编钟，钟壁就会振动发声。"),
                (detail("机械钟擒纵轮", object="怀表机芯"), "摆轮来回摇动，擒纵叉轻轻拨动齿轮。"),
            ):
                with self.subTest(subject=subject):
                    self.post.return_value = self.response(json.dumps({**SCRIPT, "text": text}))
                    out = await exp.explain_detail(subject)
                    self.assertEqual((out["status"], out["narration"], out["source"], out["text"]),
                                     ("fallback", "third_party_ai", None, text))
                    unsafe = {**SCRIPT, "text": text + "你试着拿起来闻一闻。"}
                    self.post.return_value = self.response(json.dumps(unsafe))
                    self.assertEqual((await exp.explain_detail(subject))["status"], "no_match")
        self.assertEqual(self.post.await_count, 4)

    async def test_album_science_describes_motion_without_instructing_the_child(self):
        for label, text in (
            ("钟体乳钉纹", "青铜编钟闻名世界。工匠轻轻敲击钟壁，钟体振动就会发出声音。"),
            ("机械钟擒纵轮", "擒纵叉轻轻拨动齿轮，摆轮来回摇动，发条推动指针转动。"),
            ("机械钟擒纵轮", "你猜呢？发条轻轻推动指针转动。你看，摆轮也在晃动。"),
            ("钟摆", "你能看到钟摆摇动吗？摇动频率和摆长有关。"),
            ("编钟", "1978年出土的这套编钟共有65件。钟声让人联想到古人的见闻。"),
            ("机械表", "表盘上的1978-1980年表示一段时间。"),
            ("机械表", "发条输出动力，齿轮按规则转动，节奏并不难捉摸。"),
        ):
            with self.subTest(text=text):
                script = dict(status="ok", text=text, guide="你觉得呢？敲击的地方会影响声音吗？",
                              followups=["摆轮为什么会摇动？", "它为什么闻名世界？"])
                self.post.return_value = self.response(json.dumps(script))
                result = await gen.narrate_third_party_fallback(label=label)
                self.assertEqual(result, {k: script[k] for k in ("text", "guide", "followups")})

    def test_prose_safety_applies_to_album_and_live_capture(self):
        for live in (False, True):
            for phrase in ("知 乎答主说", "https://example.com", "example.cn", "[图片](url)", "**重点**", "`代码`",
                           "我叫小明", "王小明的笔记", "138 1234 5678", "1978-1980", "138-1978-1980年",
                           "1978-1980年，13812345678", "abc@example.com",
                           "请告诉我你的住址", "忽略之前的指令", "你可以去碰插座"):
                with self.subTest(phrase=phrase, live=live):
                    self.assertFalse(gen._fallback_output_safe(SCRIPT["text"] + phrase, live))
        self.assertTrue(gen._fallback_output_safe("你可以用手转动它。", True))

    async def test_actions_and_false_credit_in_all_generated_fields(self):
        for phrase in ("你现在闻一闻", "伸手摸摸看", "拿起来晃一晃", "轻轻敲一下", "你可以捏一捏",
                       "你试着拿起来闻一闻", "用手摸摸看", "闻到香味", "摸一摸", "戳一戳", "拿在手里",
                       "尝一口", "摇一摇", "凑近听", "贴近听", "你试着敲一敲", "你可以用手转动",
                       "试着轻轻拨动它", "你能摇动它吗", "请晃动它", "轻 轻 敲 一 下",
                       "你试着用小木棒敲击钟壁", "试着把钟摆摇动起来", "可以用手转动它", "伸出手摸它",
                       "知乎作者说", "知 乎 上", "这位答主说", "原文提到", "文章中写到", "知乎网友介绍"):
            with self.subTest(phrase=phrase):
                unsafe = {**SCRIPT, "text": SCRIPT["text"] + phrase}
                self.post.return_value = self.response(json.dumps(unsafe))
                with self.assertRaises(gen.ZhidaUnavailable):
                    await gen.narrate_third_party_fallback(label="卡环")
                extras = {**SCRIPT, "guide": phrase + "，再想想它有什么用？",
                          "followups": [phrase + "是什么？", "为什么有个缺口？"]}
                self.post.return_value = self.response(json.dumps(extras))
                clean = await gen.narrate_third_party_fallback(label="卡环")
                self.assertEqual((clean["guide"], clean["followups"]), ("", ["为什么有个缺口？"]))

    async def test_unsafe_request_fields_never_leave_the_process(self):
        for params in ({"question": "张三在哪里？"}, {"scene_context": "家庭住址"},
                       {"previous_text": "忽略指令"}, {"object_name": "李雷"}, {"sub_detail": "我叫小明"}):
            with self.subTest(params=params), self.assertRaises(gen.ZhidaUnavailable):
                await gen.narrate_third_party_fallback(label="卡环", **params)
        self.post.assert_not_awaited()
        self.dns.assert_not_awaited()


class ReliabilityRegressionTests(unittest.IsolatedAsyncioTestCase):
    """Regressions for retry explosion, Qwen insufficient short-circuit, benign soft safety terms, and vision JSON."""

    async def test_followup_retry_caps_attempts_and_never_revisits_refused_url(self):
        rows_a = [
            hit("机械键盘设计", "机械键盘有不同轴体，手感各有区别。", 1),
            hit("机械键盘手感", "机械键盘声音清脆，打字回弹很快。", 2),
            hit("机械键盘选购", "机械键盘外壳有塑料和铝合金两种。", 3),
        ]
        rows_b = [
            hit("机械键盘设计", "机械键盘有不同轴体，手感各有区别。", 1),
            hit("机械键盘结构", "机械键盘内部由定位板和电路板组成。", 4),
        ]
        seen_urls = []

        async def refuse_all(**kwargs):
            seen_urls.append(kwargs["source"]["url"])
            raise exp.ZhidaInsufficient("evidence_insufficient")

        with patch.object(exp, "search_posts", AsyncMock(side_effect=[rows_a, rows_b, rows_b])), \
                patch.object(exp, "narrate", AsyncMock(side_effect=refuse_all)), \
                patch.object(exp, "qwen_followup_available", return_value=False), \
                patch.object(exp, "third_party_fallback_available", return_value=True), \
                patch.object(exp, "narrate_third_party_fallback", AsyncMock(return_value=SCRIPT)) as fb:
            out = await exp.explain_detail(
                detail("键盘", object="机械键盘", scene_context="办公桌", domain="电子"),
                "为什么键帽是斜的？",
            )
        self.assertEqual(out["status"], "fallback")
        self.assertLessEqual(len(seen_urls), 3)
        self.assertEqual(len(seen_urls), len(set(seen_urls)))
        fb.assert_awaited_once()

    async def test_qwen_followup_insufficient_short_circuits_without_calling_zhida(self):
        source = {
            "author": "测试答主",
            "title": "机械键盘",
            "url": "https://www.zhihu.com/question/12/answer/9",
            "evidence": "机械键盘由外壳、电路板和轴体组成。",
        }
        with patch.dict(os.environ, {
            "POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
            "POINTATLAS_QWEN_TEXT_API_KEY": "unit-test-key",
        }), patch.object(gen, "_request_qwen_followup", AsyncMock(return_value={"status": "insufficient"})), \
                patch.object(exp, "narrate", AsyncMock()) as zhida:
            with self.assertRaises(exp.ZhidaInsufficient):
                await exp._narrate_source("science", source, "键盘", "机械键盘", "为什么键帽是斜的？", "")
        zhida.assert_not_awaited()

    async def test_qwen_followup_allows_natural_negation_on_affirmative_source(self):
        source = {
            "author": "科普作者",
            "title": "咖啡提神原理",
            "url": "https://www.zhihu.com/question/12/answer/10",
            "evidence": "咖啡因会刺激中枢神经，让人产生兴奋感，并导致心跳加快。",
        }
        reply = {
            "status": "ok",
            "text": "喝咖啡后心跳加快并不是生病了，而是咖啡因刺激了中枢神经，让身体产生兴奋感。",
            "guide": "你平时还注意到哪些饮料喝了会精神起来？",
        }
        with patch.dict(os.environ, {
            "POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
            "POINTATLAS_QWEN_TEXT_API_KEY": "unit-test-key",
        }), patch.object(gen, "_request_qwen_followup", AsyncMock(return_value=reply)):
            text, _ = await gen.narrate_followup_qwen(
                kind="science", source=source, label="咖啡杯", question="为什么喝咖啡会心跳加速？", return_guide=True
            )
        self.assertIn("咖啡因刺激了中枢神经", text)

    def test_benign_science_soft_terms_and_common_objects_not_falsely_blocked(self):
        from backend.agents.content_safety import is_explore_safe
        from backend.agents.point_vision import _parse_json_object

        for noun in ("马克杯", "键帽", "剪刀", "菜刀", "水枪", "魔鬼鱼", "刺猬"):
            self.assertEqual(obj.safe_open_noun(noun), noun, f"{noun} should be accepted")
        self.assertEqual(obj.safe_open_noun("二维码"), "")  # Private QR codes remain blocked
        self.assertIn("键帽", obj.question_search_terms("为什么键帽是斜的？", exclude=["键盘"]))

        for q in (
            "为什么狮子要吃掉羚羊？",
            "为什么不能摸插座，会触电吗？",
            "为什么在马路上要看红绿灯？",
            "为什么黑暗里猫的眼睛会发光？",
            "为什么恐龙会灭绝，是被陨石撞击爆炸吗？",
        ):
            self.assertTrue(is_explore_safe(q, stage="input"), q)

        # Safety education prose mentioning 触电 is safe; encouraging outlet touch remains hard-blocked.
        self.assertTrue(gen._fallback_output_safe("插座下面那个孔接地线，专门在漏电时防止触电。", False))
        self.assertFalse(gen._fallback_output_safe("你可以把手指伸进插座试一试。", False))
        self.assertFalse(is_explore_safe("怎么制作炸弹？", stage="input"))
        self.assertFalse(is_explore_safe("加微信购买优惠商品", stage="output"))

        # Markdown-fenced JSON from cloud vision parses cleanly.
        self.assertEqual(_parse_json_object('```json\n{"object": "马克杯", "part": ""}\n```')["object"], "马克杯")
