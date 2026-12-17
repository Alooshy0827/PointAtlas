"""Isolated tests for source constraints and the authenticated Zhida subprocess."""
import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import zhida_narrator as gen


SOURCE = {"author": "阿禾", "title": "松果", "url": "https://zhi.hu/not-sent",
          "evidence": "去年冬天，我在树林里捡到了一枚松果，表面盖着薄霜。"}
BASE = dict(kind="story", label="松果", source=SOURCE)
SCI = {"author": "小游", "evidence": "蜂巢的材料是蜂蜡。"}


class GroundedQwenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from backend.agents import explanation
        self.exp = explanation
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_QWEN_TEXT_API_KEY": "test-key"}, clear=True))
        self.cli = self.enterContext(patch.object(gen, "_request_via_cli", side_effect=AssertionError("Zhida CLI")))
        self.http = self.enterContext(patch.object(gen, "api_answer", side_effect=AssertionError("Zhida HTTP")))
        self.source = dict(author="小游", title="蜂巢的材料", url="https://zhuanlan.zhihu.com/p/11",
                           evidence="蜜蜂建造蜂巢时，用的是自己分泌的蜂蜡。蜂蜡可以被塑造成不同形状。")

    def tearDown(self):
        self.cli.assert_not_awaited()
        self.http.assert_not_awaited()

    async def test_default_first_telling_and_perspective_use_verified_passage_only(self):
        self.assertEqual(gen.narration_provider(), "qwen")
        response = dict(status="ok", text="蜜蜂用自己分泌的蜂蜡建造蜂巢。", quote=self.source["evidence"][:19],
                        author="伪造署名", url="https://outside.invalid/")
        with patch.object(gen, "_request_qwen_followup", return_value=response) as model:
            first = await self.exp._audited_source("science", self.source, "蜂巢", "蜂巢", "", "")
            second = await self.exp.explain_perspective(dict(self.source, author="阿禾"), "蜂巢")
        for out, author in [(first, "小游"), (second, "阿禾")]:
            self.assertEqual((out["status"], out["narration"]), ("matched", "qwen"))
            self.assertEqual(out["source"]["author"], author)
            self.assertIn(author, out["text"])
            self.assertNotIn("伪造署名", out["text"])
            self.assertEqual(out["source"]["url"], self.source["url"])
            self.assertTrue(out["source"]["source_md5"])
        self.assertEqual(model.await_count, 2)
        for call in model.await_args_list:
            prompt = call.args[0]
            self.assertIn(self.source["evidence"], prompt)
            self.assertNotIn(self.source["url"], prompt)
            self.assertNotIn(self.source["author"], prompt)

    async def test_first_telling_does_not_ascribe_visual_qualifiers_to_the_author(self):
        label = "野生蜂巢"
        with patch.object(gen, "_request_qwen_followup", return_value=dict(
            status="ok", text="野生蜂巢用蜂蜡建造。", quote=self.source["evidence"]
        )) as model:
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "unverified_visual_claim"):
                await gen.narrate(kind="science", label=label, source=self.source)
        self.assertNotIn(label, model.await_args.args[0])

    async def test_explicit_provider_is_required_for_all_zhida_transports(self):
        os.environ["POINTATLAS_NARRATION_PROVIDER"] = "zhida-typo"
        self.assertEqual(gen.narration_provider(), "qwen")
        os.environ["POINTATLAS_FOLLOWUP_PROVIDER"] = "zhida"
        out = await self.exp._narrate_source("science", self.source, "蜂巢", "", "", "")
        self.assertEqual(out["narration"], "excerpt")

    async def test_failure_never_changes_provider_or_promotes_an_unverified_quote(self):
        for failure in (TimeoutError(), gen.ZhidaUnavailable("qwen_unavailable"),
                        dict(status="ok", text="蜂巢来自外星球。", quote="蜂巢来自外星球")):
            with self.subTest(failure=failure):
                answer = AsyncMock(side_effect=failure) if isinstance(failure, Exception) else AsyncMock(return_value=failure)
                with patch.object(gen, "_request_qwen_followup", answer):
                    out = await self.exp._narrate_source("science", self.source, "蜂巢", "蜂巢", "", "")
                self.assertEqual(out["narration"], "excerpt")
                self.assertIn(self.source["evidence"], out["text"])
                self.assertNotIn("外星球", out["text"])

    async def test_missing_text_configuration_does_not_consume_other_credentials(self):
        os.environ.clear()
        os.environ["POINTATLAS_BAILIAN_TTS_API_KEY"] = "speech-only"
        with patch.object(gen, "_request_qwen_followup") as model:
            out = await self.exp._narrate_source("science", self.source, "蜂巢", "蜂巢", "", "")
            self.assertEqual(out["narration"], "excerpt")
            model.assert_not_awaited()

    async def test_insufficient_passage_is_not_quoted_as_an_answer(self):
        with patch.object(gen, "_request_qwen_followup", return_value={"status":"insufficient"}):
            with self.assertRaises(gen.ZhidaInsufficient):
                await self.exp._narrate_source("science", self.source, "蜂巢", "蜂巢", "", "")


class NarratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_quiz_requires_a_supported_answer_and_distinct_choices(self):
        source = dict(author="阿禾", title="蜂巢的材料", url="https://zhuanlan.zhihu.com/p/11",
                      evidence="蜜蜂建造蜂巢时，用的是自己分泌的蜂蜡。蜂蜡可以被塑造成不同形状。")
        valid = dict(available=True, question="蜜蜂用什么材料建造蜂巢？", correct="A. 蜂蜡",
                     distractors=["B. 泥土", "C. 松果"], explanation="蜜蜂用自己分泌的蜂蜡建造蜂巢。")
        with patch.object(gen, "qwen_followup_available", return_value=True), \
             patch.object(gen, "_request_qwen_followup", return_value=valid) as model:
            result = await gen.generate_zhihu_quiz(label="蜂巢", source=source)
            self.assertEqual(result["options"][result["answer_index"]], "蜂蜡")
            self.assertEqual(result["source_author"], source["author"])
            for bad in (dict(available="false"), dict(correct="树脂", explanation="蜜蜂用树脂建造自己的蜂巢。"),
                        dict(distractors=["Ｂ．蜂蜡。", "C. 松果"]), dict(distractors=[None, "松果"]),
                        dict(explanation="一只蜜蜂每天能分泌500克蜂蜡。"),
                        dict(explanation="蜜蜂用自己分泌的蜂蜡建造蜂巢。蜂巢可以用作天气预报。")):
                with self.subTest(bad=bad):
                    model.return_value = {**valid, **bad}
                    self.assertIsNone(await gen.generate_zhihu_quiz(label="蜂巢", source=source))
            model.return_value = valid
            negative = dict(source, evidence="这种蜂建造蜂巢时用的不是蜂蜡，而是从树皮上刮下来的木纤维。")
            self.assertIsNone(await gen.generate_zhihu_quiz(label="蜂巢", source=negative))

    async def test_photo_observation_is_scoped_to_the_post(self):
        for label, title, evidence in (
                ("花朵", "可以分享你相册里的花吗？", "它长着羽状的复叶，花朵是明亮的鹅黄色。"),
                ("车轮", "晒晒你拍过的自行车照片", "这辆旧车的车轮上有几块红色贴纸。")):
            with self.subTest(label=label), patch.object(gen, "_request", AsyncMock(return_value={
                    "status": "ok", "text": evidence, "quote": evidence})) as request:
                spoken = await gen.narrate(kind="science", label=label,
                                           source=dict(author="阿禾", title=title, evidence=evidence))
                self.assertEqual(spoken, "知乎作者阿禾说的是原文里的那张照片。" + evidence)
                self.assertIn("仅限原文照片", request.await_args.args[0])

    async def test_photo_does_not_identify_the_readers_picture_or_an_entire_species(self):
        source = dict(author="阿禾", title="分享一下你拍的鸟类照片", evidence="它的翅膀上有两道白线。")
        for text in ("你照片里的鸟的翅膀上有两道白线。", "所有鸟的翅膀上都有两道白线。",
                     "这种鸟的翅膀上有两道白线。"):
            with self.subTest(text=text), patch.object(gen, "_request", AsyncMock(return_value={
                    "status": "ok", "text": text, "quote": source["evidence"]})):
                with self.assertRaises(gen.ZhidaUnavailable):
                    await gen.narrate(kind="science", label="翅膀", source=source)
        with patch.object(gen, "_request", AsyncMock()) as request:
            with self.assertRaises(gen.ZhidaInsufficient):
                await gen.narrate(kind="science", label="翅膀", source=source,
                                  question="我照片里的鸟翅膀上也有两道白线吗？")
            request.assert_not_awaited()

    async def test_photo_topic_does_not_override_general_science_or_a_first_person_memory(self):
        cases = (("science", "展示一下相册里的候鸟", "它是一种候鸟，通常会在秋天迁徙。", "知乎作者阿禾这样解释。"),
                 ("science", "蜂巢是怎样构成的", "蜂巢的材料是蜂蜡。", "知乎作者阿禾这样解释。"),
                 ("story", "你在相册里记下过什么？", "去年冬天，作者在树林里捡到了一枚松果。", "知乎作者阿禾写过这样一段经历。"))
        for kind, title, text, prefix in cases:
            evidence = text.replace("作者", "我")
            with self.subTest(title=title), patch.object(gen, "_request", AsyncMock(return_value={
                    "status": "ok", "text": text, "quote": evidence})):
                self.assertEqual(await gen.narrate(kind=kind, label="松果",
                                                   source=dict(author="阿禾", title=title, evidence=evidence)),
                                 prefix + text)

    async def test_country_example_is_attributed_to_the_named_article(self):
        source = {"author": "小游", "title": "中国载人航天飞行中的任务徽章 - 知乎",
                  "evidence": "我国第一次载人飞行任务的徽章轮廓被设计为火箭头部的形状。"}
        model = {"status": "ok", "quote": source["evidence"], "text": "徽章的轮廓是火箭头部的形状。"}
        with patch.object(gen, "_request", AsyncMock(return_value=model)):
            result = await gen.narrate(kind="science", label="徽章", source=source)
        self.assertIn("在《中国载人航天飞行中的任务徽章》里", result)

    async def test_retelling_uses_server_source_author(self):
        model = {"status":"ok", "quote":SOURCE["evidence"], "text":"去年冬天，作者在树林里捡到了一枚松果。"}
        with patch.object(gen, "_request", AsyncMock(return_value=model)) as request:
            spoken = await gen.narrate(**BASE, question="什么时候？", previous_text="这位作者捡到了一枚松果。")
        self.assertTrue(spoken.startswith("知乎作者阿禾"))
        self.assertIn("在树林里捡到", spoken)
        prompt = request.await_args.args[0]
        self.assertIn("什么时候", prompt)
        self.assertIn("上轮讲述", prompt)
        self.assertNotIn(SOURCE["url"], prompt)

    async def test_private_question_does_not_leave_server(self):
        with patch.object(gen, "_request", AsyncMock()) as request:
            for q in ("我叫李美美，它有什么用？", "我的手机号是 13812345678", "学校名称是青禾"):
                with self.assertRaises(gen.ZhidaInsufficient):
                    await gen.narrate(**BASE, question=q)
        request.assert_not_awaited()

    async def test_model_insufficient_is_distinct_from_invalid_output(self):
        with patch.object(gen, "_request", AsyncMock(return_value={"status":"insufficient"})):
            with self.assertRaises(gen.ZhidaInsufficient):
                await gen.narrate(**BASE)
        bad = ({"status":"ok","text":"松果可以在水里游泳。","quote":"水里的松果可以游泳。"},
               {"status":"ok","text":"突然，恐龙飞到月球吃饭了。","quote":SOURCE["evidence"]},
               {"status":"ok","text":"[原文](https://example.org/)，说的是松果。","quote":SOURCE["evidence"]})
        for result in bad:
            with patch.object(gen, "_request", AsyncMock(return_value=result)):
                with self.assertRaises(gen.ZhidaUnavailable):
                    await gen.narrate(**BASE)

    async def test_scope_of_actual_source_even_if_quote_shorter(self):
        evidence = "雨天，可能只有部分松果的鳞片会闭合。"
        model = {"status":"ok","quote":"松果的鳞片会闭合","text":"松果的鳞片会闭合。"}
        with patch.object(gen, "_request", AsyncMock(return_value=model)):
            with self.assertRaises(gen.ZhidaUnavailable):
                await gen.narrate(source={"author":"小游","evidence":evidence},kind="science",label="松果")

    async def test_quotes_cannot_clip_a_negative_into_an_affirmative_claim(self):
        negative = "叶脉不能让断开的树叶继续生长。"
        affirmative = "叶脉能让断开的树叶继续生长。"
        separate_fact = "叶脉能够输送养分。"
        cases = ((negative, "能让断开的树叶继续生长", affirmative, False),
                 (negative, "能让断开的树叶继续生长", affirmative + negative, False),
                 (negative, negative, negative, True),
                 (negative + separate_fact, separate_fact, separate_fact, True))
        for evidence, quote, text, accepted in cases:
            response = {"status": "ok", "text": text, "quote": quote}
            with self.subTest(text=text), patch.object(gen, "_request", AsyncMock(return_value=response)):
                request = gen.narrate(source={"author": "小游", "evidence": evidence}, kind="science", label="叶脉")
                if accepted:
                    self.assertIn(text, await request)
                else:
                    with self.assertRaisesRegex(gen.ZhidaUnavailable, "lost_negation"):
                        await request

    async def test_false_last_conclusion_removed_and_attribution_appears_once(self):
        text = "作者讲到，蜂巢是用蜂蜡做成的。原来，蜂蜡一直来自小白兔。"
        with patch.object(gen, "_request", AsyncMock(return_value={"status":"ok","text":text,"quote":SCI["evidence"]})):
            result = await gen.narrate(kind="science", label="蜂巢", source=SCI)
        self.assertEqual(result, "知乎作者小游这样解释。蜂巢是用蜂蜡做成的。")

    async def test_specific_measurement_stays_tied_to_named_design(self):
        source = dict(author="阿禾", title="设计作品《郁香杯》", evidence="杯柄顶部与水平面有5度倾斜。")
        model = {"status": "ok", "text": "杯柄顶部倾斜了5度。", "quote": source["evidence"]}
        with patch.object(gen, "_request", AsyncMock(return_value=model)):
            spoken = await gen.narrate(kind="science", label="杯柄", source=source)
        self.assertIn("《郁香杯》", spoken)
        self.assertIn("在这件作品上，杯柄", spoken)

    async def test_a_generic_helmet_does_not_gain_an_unsupported_function(self):
        source = dict(author="小江", evidence="头盔的作用是保护头部。")
        bad = {"status": "ok", "text": "头盔能够保护头部并且提供氧气。", "quote": source["evidence"]}
        with patch.object(gen, "_request", AsyncMock(return_value=bad)):
            with self.assertRaises(gen.ZhidaUnavailable):
                await gen.narrate(kind="science", label="头盔", source=source)
        good = dict(bad, text="头盔用来保护头部。")
        with patch.object(gen, "_request", AsyncMock(return_value=good)):
            self.assertIn("保护头部", await gen.narrate(kind="science",label="头盔",source=source))

    async def test_quoted_science_does_not_become_a_visual_assertion(self):
        model = {"status":"ok","quote":"飞船的舷窗能隔热", "text":"你指的头盔面罩和飞船的舷窗一样能隔热。"}
        with patch.object(gen, "_request", AsyncMock(return_value=model)):
            with self.assertRaises(gen.ZhidaUnavailable):
                await gen.narrate(kind="science",label="面罩",source={"author":"阿禾","evidence":model["quote"]})

    async def test_cli_response_and_arguments(self):
        raw = json.dumps({"model":gen.MODEL,"choices":[{"message":{"content":'```json\n{"status":"insufficient"}\n```'}}]}).encode()
        proc = AsyncMock(returncode=0)
        proc.communicate.return_value=(raw,None)
        with patch.object(gen, "cli_path", return_value="/server/zhihu-cli"), patch.object(
                asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
            self.assertEqual(await gen._request("test query", provider="zhida"), {"status":"insufficient"})
        self.assertEqual(spawn.await_args.args[:4], ("/server/zhihu-cli","answer","--model",gen.MODEL))
        self.assertEqual(spawn.await_args.args[-2:], ("--query","test query"))

    async def test_cancel_kills_process_and_does_not_retry(self):
        waiting = asyncio.Event()
        async def pending():
            waiting.set()
            await asyncio.Future()
        proc = AsyncMock(returncode=None)
        from unittest.mock import Mock
        proc.kill = Mock()
        proc.communicate.side_effect = pending
        with patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
            task = asyncio.create_task(gen._request("query", provider="zhida"))
            await waiting.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()
        spawn.assert_awaited_once()

    async def test_cli_errors_are_not_returned_to_browser(self):
        proc = AsyncMock(returncode=1)
        proc.communicate.return_value = (b'debug-message-with-sensitive-information',None)
        with patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)):
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "^provider_unavailable$"):
                await gen._request("query", provider="zhida")

    async def test_preserves_multi_sentence_child_friendly_paraphrase(self):
        evidence = (
            "Cosphere Coffee Cup 是一款创意咖啡杯设计，它的造型形态为半球形形态，"
            "而且还是不锈钢材料设计创意应用，在杯子固定稳定性方面，其采用了隐藏式压舱物设计，能够使杯子迅速恢复平衡"
        )
        script = (
            "有一种叫 Cosphere Coffee Cup 的咖啡杯，杯子造型是半球形的，用的是不锈钢材料。"
            "它藏着一种压舱物设计，能让杯子很快恢复平衡，所以放起来比较稳。"
        )
        with patch.object(gen, "_request", AsyncMock(return_value={"status": "ok", "text": script, "quote": evidence})):
            out = await gen.narrate(kind="science", label="咖啡杯", source={"author": "品索设计", "evidence": evidence})
        self.assertIn("不锈钢材料", out)
        self.assertIn("压舱物设计", out)
        self.assertIn("比较稳", out)

    async def test_qwen_followup_and_explicit_zhida_first_telling_keep_attribution(self):
        import os
        from backend.agents import explanation as exp
        source = {
            "author": "品索设计",
            "title": "咖啡杯设计",
            "url": "https://zhuanlan.zhihu.com/p/88",
            "evidence": "这款半球形不锈钢咖啡杯藏着压舱物设计，碰歪后能够迅速恢复平衡。",
        }
        with patch.dict(os.environ, {
            "POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
            "POINTATLAS_QWEN_TEXT_API_KEY": "unit-test-key",
        }), patch.object(
            gen, "_request_qwen_followup",
            AsyncMock(return_value={"status": "ok", "text": "因为它底部藏着一个压舱物小重块，碰歪了也能自己稳稳立起来。"}),
        ) as mock_qwen, patch.object(gen, "_request", AsyncMock()) as mock_zhida:
            # Follow-up uses Qwen hybrid narrator
            ans = await exp._narrate_source("science", source, "咖啡杯", "咖啡杯", "它为什么不容易倒？", "")
            self.assertEqual(ans["narration"], "qwen")
            self.assertIn("品索设计", ans["text"])
            self.assertIn("压舱物", ans["text"])
            mock_qwen.assert_awaited_once()
            mock_zhida.assert_not_awaited()

        # The operator can explicitly select the legacy narrator.
        with patch.dict(os.environ, {
            "POINTATLAS_NARRATION_PROVIDER": "zhida",
            "POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
            "POINTATLAS_QWEN_TEXT_API_KEY": "unit-test-key",
        }), patch.object(gen, "cli_available", return_value=True), patch.object(
            gen, "_request_qwen_followup", AsyncMock()) as mock_qwen, patch.object(
            gen, "_request_via_cli",
            AsyncMock(return_value={"status": "ok", "text": "这款半球形不锈钢咖啡杯藏着压舱物设计，碰歪后能够迅速恢复平衡。",
                                    "quote": source["evidence"]}),
        ) as mock_zhida:
            first = await exp._narrate_source("science", source, "咖啡杯", "咖啡杯", "", "")
            self.assertEqual(first["narration"], "zhida")
            mock_zhida.assert_awaited_once()
            follow = await exp._narrate_source("science", source, "咖啡杯", "咖啡杯", "它为什么不容易倒？", "")
            self.assertEqual(follow["narration"], "zhida")
            self.assertEqual(mock_zhida.await_count, 2)
            mock_qwen.assert_not_awaited()

    async def test_companion_framing_returns_definition_intro_and_natural_guide(self):
        import os
        with patch.dict(os.environ, {
            "POINTATLAS_FOLLOWUP_PROVIDER": "qwen",
            "POINTATLAS_QWEN_TEXT_API_KEY": "unit-test-key",
        }), patch.object(
            gen, "_request_qwen_followup",
            AsyncMock(return_value={
                "status": "ok",
                "intro": "苹果是一种脆甜多汁的常见水果，咬一口清香又富含营养。",
                "guide": "你平时更喜欢吃脆脆的青苹果，还是甜滋滋的红苹果呀？",
            }),
        ):
            intro, guide = await gen.generate_companion_framing(
                label="苹果",
                spoken_text="知乎作者甜心爱吃小笼包这样解释。很久很久以前，新疆地区就已经有苹果了。",
                need_intro=True,
            )
            self.assertTrue(intro.startswith("这是苹果"))
            self.assertTrue(intro.endswith("。"))
            self.assertNotIn("「", guide)
            self.assertIn("苹果", guide)

        # Uploaded photo mode rejects physical-action nudges; live camera mode permits them
        smell_nudge = "杯底正托着热咖啡呢，你闻到那股暖暖的香味了吗？"
        self.assertEqual(gen._clean_dynamic_guide(smell_nudge, live_capture=False), "")
        self.assertEqual(gen._clean_dynamic_guide(smell_nudge, live_capture=True), smell_nudge)

    async def test_qwen_drops_unsupported_claims_and_keeps_source_scope(self):
        source = {"author": "阿禾", "title": "贝壳纹理",
                  "evidence": "有些贝壳里面有10层纹理，有时候光线斜照时会变亮。"}
        for claim in ("所有贝壳里面都有10层纹理，光线斜照时会变亮。",
                      "有些贝壳里面有1层纹理，有时候光线斜照时会变亮。"):
            with self.subTest(claim=claim), patch.object(gen, "_request_qwen_followup",
                    AsyncMock(return_value={"status": "ok", "text": claim})):
                with self.assertRaisesRegex(gen.ZhidaUnavailable, "unsupported_qwen_script"):
                    await gen.narrate_followup_qwen(kind="science", source=source, label="贝壳", question="几层？")
        self.assertEqual(gen._clean_dynamic_intro(
            "这是贝壳，它的壳能让它在火星上生活100年。", "贝壳", source["evidence"]), "")

    async def test_qwen_malformed_content_falls_back_without_attribute_error(self):
        import httpx
        import os
        original_client = httpx.AsyncClient
        upstream = httpx.MockTransport(lambda request: httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": None}}]
        }))
        with patch.dict(os.environ, {"POINTATLAS_QWEN_TEXT_API_KEY": "test-key"}), patch.object(
                gen.httpx, "AsyncClient", side_effect=lambda **kwargs: original_client(transport=upstream, **kwargs)):
            with self.assertRaisesRegex(gen.ZhidaUnavailable, "qwen_unavailable"):
                await gen._request_qwen_followup("测试")


if __name__ == "__main__":
    unittest.main()
