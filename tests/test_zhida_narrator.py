"""Isolated tests for source constraints and the authenticated Zhida subprocess."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import zhida_narrator as gen


SOURCE = {"author": "阿禾", "title": "松果", "url": "https://zhi.hu/not-sent",
          "evidence": "去年冬天，我在树林里捡到了一枚松果，表面盖着薄霜。"}
BASE = dict(kind="story", label="松果", source=SOURCE)
SCI = {"author": "小游", "evidence": "蜂巢的材料是蜂蜡。"}


class NarratorTests(unittest.IsolatedAsyncioTestCase):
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
            self.assertEqual(await gen._request("test query"), {"status":"insufficient"})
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
            task = asyncio.create_task(gen._request("query"))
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
                await gen._request("query")


if __name__ == "__main__":
    unittest.main()
