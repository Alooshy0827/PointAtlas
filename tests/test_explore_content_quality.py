"""Regression cases for the public sample gallery, including non-gallery subjects."""
import unittest
from unittest.mock import patch

from backend.agents import zhida_narrator as z


def source(evidence):
    return dict(author="作者甲", title="建筑与生活", evidence=evidence,
                url="https://www.zhihu.com/question/1/answer/2")


class QuizQuality(unittest.IsolatedAsyncioTestCase):
    async def test_main_role_does_not_prove_original_purpose(self):
        evidence = "正脊兽和垂脊兽的作用主要是屋顶结构，在承担屋瓦重量的同时，脊兽可以保护瓦钉。"
        model = dict(available=True, correct="承担屋瓦重量", distractors=["吓跑小贼", "遮风挡雨"],
                     explanation="脊兽在承担屋瓦重量的同时，可以保护瓦钉。")
        with patch.object(z, "qwen_followup_available", return_value=True), \
                patch.object(z, "_request_qwen_followup") as ask:
            for stem in ("古建屋脊上的小兽，最先是为了干啥？", "屋脊兽唯一的作用是什么？",
                         "所有脊兽一定能做什么？", "小汽车的主要用途是什么？", "一千年前屋脊兽有什么作用？"):
                with self.subTest(stem=stem):
                    ask.return_value = dict(model, question=stem)
                    quiz = await z.generate_zhihu_quiz(label="脊兽", source=source(evidence))
                    self.assertNotEqual((quiz or {}).get("question"), stem)
                    self.assertFalse(z._quiz_supported(stem, model["correct"], model["explanation"], evidence))
            ask.return_value = dict(model, question="脊兽在保护瓦钉的同时还做什么？",
                                    explanation="脊兽最先是为了承担屋瓦重量，也能保护瓦钉。")
            quiz = await z.generate_zhihu_quiz(label="脊兽", source=source(evidence))
            self.assertNotIn("最先", (quiz or {}).get("explanation", ""))
            self.assertFalse(z._quiz_supported(ask.return_value["question"], model["correct"],
                                               ask.return_value["explanation"], evidence))

    async def test_temporal_fact_must_belong_to_the_answer_sentence(self):
        model = dict(available=True, question="海边的灯塔最初用来做什么？", correct="指引船只",
                     distractors=["储存淡水", "晒干海带"], explanation="海边的灯塔最初用来指引船只。")
        with patch.object(z, "qwen_followup_available", return_value=True), \
                patch.object(z, "_request_qwen_followup", return_value=model):
            quiz = await z.generate_zhihu_quiz(label="灯塔", source=source("海边的灯塔最初用来指引船只。灯光能传得很远。"))
            self.assertEqual(quiz["question"], model["question"])
            for statement in ("海边的灯塔用来指引船只。港口最初只停小船。",
                              "海边的灯塔用来指引船只，港口最初只停小船。"):
                self.assertIsNone(await z.generate_zhihu_quiz(label="灯塔", source=source(statement)))

    async def test_structured_reading_does_not_call_model_or_change_source(self):
        text = "水池里长着荷花，山坡上长着松树，河边长着柳树。"
        with patch.object(z, "qwen_followup_available", return_value=True), \
                patch.object(z, "_request_qwen_followup") as ask:
            quiz = await z.generate_zhihu_quiz(label="植物", source=source(text))
            ask.assert_not_awaited()
            self.assertIn(quiz["options"][quiz["answer_index"]], text)
            self.assertEqual(quiz["source_url"], source(text)["url"])
            self.assertEqual(quiz["source_title"], source(text)["title"])

    async def test_short_reading_questions_can_be_verified_without_a_provider(self):
        for text in ("正脊上安放吻兽或望兽，垂脊上安放垂兽，戗脊上安放戗兽。",
                     "从外观上看，猫咪鼻子由三部分构成，分别是人中、鼻镜和鼻孔。",
                     "月球任务需要现代化的航天服，让航天员能够在外面漫步、拍照和开展科学研究。",
                     "这款产品的提把内面为弧面，与弯曲的食指贴合，顶部平面给拇指按压。",
                     "以前售票员用日期机售票，卖一张票大约需要3分钟。",
                     "昆虫的身体分成三部分，分别是头部、胸部和腹部。"):
            with self.subTest(text=text), patch.object(z, "qwen_followup_available", return_value=False):
                quiz = await z.generate_zhihu_quiz(label="细节", source=source(text))
                self.assertIsNotNone(quiz)
                self.assertEqual(len(set(quiz["options"])), 3)
                correct = quiz["options"][quiz["answer_index"]]
                self.assertIn(correct, text)
                self.assertEqual(quiz["question"].split("？")[1].replace("（　）", correct), quiz["explanation"])
                self.assertIn(quiz["explanation"].rstrip("。"), text)
                self.assertEqual(quiz["source_author"], "作者甲")

    async def test_no_quiz_from_a_guess_or_private_data(self):
        with patch.object(z, "qwen_followup_available", return_value=False):
            for text in ("这种材料可能是木头，具体还要再核实一下。",
                         "有人问：这种材料是木头，还是别的东西？",
                         "我的手机号是13800001234，身体分为头部、胸部和腹部。"):
                self.assertIsNone(await z.generate_zhihu_quiz(label="物品", source=source(text)))


class GuideQuality(unittest.IsolatedAsyncioTestCase):
    async def test_no_new_claim_in_the_guide(self):
        with patch.object(z, "qwen_followup_available", return_value=True), \
                patch.object(z, "_request_qwen_followup") as ask:
            for label, text, draft in (
                ("鼻孔", "鼻子的外部包括人中、鼻镜和鼻孔。", "猫的鼻孔是最精密的空气调度站，你注意过气流控制吗？"),
                ("标题", "以前用日期机卖票。", "票头标题得和调度记录严丝合缝对上。你猜印错了还能坐车吗？"),
                ("杯柄", "在这件作品上，杯柄顶部有5度倾斜。", "你照片中的这个杯柄为什么倾斜了5度呢？"),
                ("车轮", "车轮的外面装着轮胎。", "为什么车轮一定能防止打滑呢？"),
            ):
                ask.return_value = {"guide": draft}
                _, guide = await z.generate_companion_framing(label=label, spoken_text=text)
                self.assertNotEqual(guide, draft)
            ask.return_value = {"guide": "你还想了解车轮的哪个细节？"}
            _, guide = await z.generate_companion_framing(label="车轮", spoken_text="车轮的外面装着轮胎。")
            self.assertEqual(guide, ask.return_value["guide"])
