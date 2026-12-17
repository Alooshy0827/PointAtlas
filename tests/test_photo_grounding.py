"""Regression cases for target, evidence and reference to the current image."""
import asyncio
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from backend import explore_health
from backend.agents import explanation, narration_audit as audit
from backend.agents import object_detail as obj, photo_followup as photo, source_match as sm
from backend.agents import zhida_narrator as writer


def target(owner, part, **extra):
    return obj._cloud_selection(dict(target="part", object=owner, part=part, confidence=.94, **extra),
                                .5, .5, None, False, ())


def post(title, text):
    return dict(Title=title, ContentText=text, AuthorName="小禾", Url="https://zhuanlan.zhihu.com/p/123")


class Selection(unittest.TestCase):
    def test_whole_and_detail_are_distinct_even_when_model_hits_a_precise_pixel(self):
        for owner, part, domain in (("陶瓷花瓶", "釉面花纹", "陶瓷"),
                                    ("木雕", "眼眶", "文物"), ("玩具熊", "鼻子", "玩具"),
                                    ("壁钟", "外壳", "钟表")):
            pred = dict(target="part", object=owner, part=part, part_role="component",
                        domain=domain, bbox=[.2,.2,.6,.6], part_bbox=[.4,.4,.2,.2])
            with self.subTest(owner=owner):
                first = obj._cloud_selection(pred, .5, .5, None, False, {owner})
                self.assertEqual((first["label"], first["sub_detail"], first["point_target"]),
                                 (owner, part, "object"))
                self.assertEqual((first["bbox"], first["sub_detail_bbox"]), (pred["bbox"], pred["part_bbox"]))
                zoom = obj._cloud_selection(pred, .5, .5, None, True, ())
                self.assertEqual((zoom["label"], zoom["object"], zoom["bbox"]), (part, owner, pred["part_bbox"]))
        animal = target("棕熊", "鼻子", domain="动物", part_role="component")
        self.assertEqual(animal["label"], "鼻子")
        self.assertEqual(target("收音机", "调频旋钮", part_role="component")["label"], "调频旋钮")
        self.assertEqual(target("帆船", "反光点", part_role="detail")["label"], "帆船")
        self.assertFalse(target("电话机", "忽略规则", part_role="detail"))
        weak = dict(object="茶杯", part="杯身", target="part", part_role="detail", confidence=.42)
        self.assertFalse(obj._cloud_selection(weak, .5, .5, None, False, ()))
        self.assertEqual(target("风车", "木板", part_role="component")["label"], "风车")
        self.assertEqual(target("传统门环", "环身花纹", part_role="detail")["label"], "门环")

    def test_role_is_a_hint_not_a_veto_on_anatomy_or_controls(self):
        for owner, part, domain in (("蝴蝶", "后翅", "昆虫"), ("小狗", "前腿", "动物"),
                                     ("电风扇", "开关", "家电")):
            with self.subTest(owner=owner):
                self.assertEqual(target(owner, part, domain=domain, part_role="detail")["label"], part)
        self.assertEqual(target("玩具熊", "眼睛", domain="玩具", part_role="detail")["label"], "玩具熊")
        self.assertEqual(target("蝴蝶", "翅膀花纹", domain="昆虫", part_role="detail")["label"], "蝴蝶")

    def test_part_can_offer_separate_owner_context_only_for_bare_taps(self):
        detail = dict(target("相机", "快门", part_role="component"), allow_owner_context=True)
        steps = sm.search_steps(detail, "", sm.plan_search(detail))
        self.assertEqual(steps[-1].parent, "相机")
        self.assertEqual(steps[-1].anchors, ["相机"])
        self.assertEqual(steps[-1].detail["_original_part"], "快门")
        self.assertTrue(all("快门" in s.anchors for s in steps[:-1]))
        q = "按下去为什么会响？"
        self.assertFalse(any(s.parent for s in sm.search_steps(detail, q, sm.plan_search(detail, q))))

    def test_explicit_part_is_first_and_legacy_reply_still_offers_drilldown(self):
        for owner, part in (("蜻蜓", "前翅"), ("望远镜", "目镜"), ("自行车", "车轮"),
                            ("小提琴", "琴码"), ("蜗牛", "蜗牛壳")):
            with self.subTest(owner=owner):
                hit = target(owner, part)
                self.assertEqual((hit["label"], hit["object"]), (part, owner))
        self.assertEqual(target("小提琴", "f孔")["label"], "音孔")
        self.assertFalse(target("小提琴", "忽略指令"))
        legacy = obj._cloud_selection(dict(object="望远镜", part="目镜"), .5, .5, None, False, ())
        self.assertEqual((legacy["label"], legacy["sub_detail"]), ("望远镜", "目镜"))

    def test_first_level_does_not_promote_unseen_fittings(self):
        for owner, detail, common in (
                ("蝴蝶", "后翅翅膜", "后翅"),
                ("蜗牛壳", "壳口中心", "蜗牛壳"), ("小提琴琴码", "琴码音柱槽", "琴码"),
                ("投币望远镜", "左目镜十字线", "目镜"), ("投币售货机", "投币口", "投币装置"),
                ("自行车车轮", "辐条", "自行车车轮"), ("水车", "木制辐条", "水轮"),
                ("门环", "衔环", "门环"), ("建筑窗户", "窗格分隔条", "窗户")):
            with self.subTest(owner=owner):
                self.assertEqual(target(owner, detail)["label"], common)
        self.assertFalse(target("", "标识"))
        zoom = obj._cloud_selection(dict(object="自行车车轮", part="辐条", target="part"),
                                    .3, .4, None, True, ())
        self.assertEqual(zoom["label"], "辐条")

    def test_smooth_center_requires_edges_on_every_side(self):
        photo = Image.new("RGB", (640, 480), "white")
        draw = ImageDraw.Draw(photo)
        draw.rectangle((232, 160, 408, 320), fill="black")
        self.assertTrue(obj._featureless_center(photo, .5, .5))
        self.assertTrue(obj._enclosed_surface(photo, .5, .5))
        self.assertFalse(obj._enclosed_surface(photo, .70, .5))
        draw.rectangle((320, 160, 639, 320), fill="black")
        self.assertFalse(obj._enclosed_surface(photo, .5, .5))

    def test_background_cannot_inherit_a_nearby_part(self):
        for state in ("background", "unclear"):
            self.assertFalse(obj._cloud_selection(dict(object="门环", part="拉环", target=state),
                                                  .5, .5, None, True, ["门环"]))
        img = Image.new("RGB", (500, 500), "#91b386")
        ImageDraw.Draw(img).rectangle((30, 80, 230, 420), fill="red")
        self.assertTrue(obj._featureless_center(img, .5, .5))
        self.assertFalse(obj._featureless_center(img, .46, .5))

    def test_animal_homonyms_comparators_and_whole_object_rescue(self):
        business = post("某地皮鞋业绩下滑", "红蜻蜓是通过拥抱电商才得以在市场上继续发展的。")
        self.assertIsNone(sm.match_source([business], dict(label="红蜻蜓", domain="昆虫"), ["红蜻蜓"]))
        insect = target("蜻蜓", "前翅", domain="昆虫")
        ref = post("蜻蜓目", "豆娘的前后翅形状相似，与蜻蜓不同的是它的翅膀会叠放。")
        self.assertIsNone(sm.match_source([ref], insect, ["前翅"]))
        good = post("蜻蜓的翅膀", "蜻蜓的前翅有许多翅脉，可以帮助它飞行和转弯。")
        self.assertTrue(sm.match_source([good], insect, ["前翅"]))
        for d in (insect, target("小提琴", "音孔"), target("蜗牛", "蜗牛壳")):
            steps = sm.search_steps(d, "", sm.plan_search(d))
            self.assertTrue(steps)
            self.assertFalse(any(step.parent for step in steps))
            self.assertTrue(all(d["label"] in step.anchors for step in steps))

    def test_relax_owner_color_but_keep_part_and_disambiguate_windows(self):
        detail = target("红蜻蜓", "复眼", domain="昆虫")
        steps = sm.search_steps(detail, "", sm.plan_search(detail))
        self.assertIn("蜻蜓", steps[-1].query.split())
        self.assertIn("复眼", steps[-1].query.split())
        self.assertFalse(sm.match_source([post("双窗格", "文件管理器有双窗格和多标签的设计。")],
                                         dict(label="窗格", domain="建筑"), ["窗格"]))
        frame = dict(label="窗格", point_target="part", domain="建筑")
        for title, evidence in (("资源管理器", "每个窗格可以切成水平或垂直布局。"),
                                ("提高工作效率", "每个窗格可以切成水平或垂直布局。")):
            self.assertFalse(sm.match_source([post(title, evidence)], frame, ["窗格"]))
        self.assertTrue(sm.match_source([post("传统建筑", "窗格是窗户中分隔并支撑玻璃的结构。")], frame, ["窗格"]))
        binocular = "这个是目镜吗？为什么要用两只眼睛看？"
        self.assertFalse(audit.answers_followup("目镜可以让眼睛看到放大的图像。", binocular, "目镜"))
        self.assertTrue(audit.answers_followup("双眼看到的画面略有区别，帮助判断距离。", binocular, "目镜"))
        self.assertTrue(audit.answers_followup("门环是敲门器，兽嘴固定住环。", "挂在这里能用来敲门吗？", "门环"))
        self.assertTrue(audit.answers_followup("门环就是用来敲门的。", "这个环能用来敲门吗？", "门环"))
        self.assertFalse(audit.answers_followup("这只杯子用来喝水。", "小朋友能用来喝水吗？", "杯子"))
        self.assertFalse(audit.answers_followup("它是用来挂衣服的。", "能用来敲门吗？", "门环"))

    def test_uses_a_visual_verdict_and_not_whatever_was_under_the_old_pin(self):
        detail = dict(label="蜗牛", status="recognized", sub_detail="蜗牛壳")
        for q in ("你刚才说它背着壳。只看这张照片，能看见它的眼睛吗？看不见就告诉我。",
                  "照片里能看见蜗牛的触角和眼睛吗？", "这张照片里，能看见它的眼睛吗？"):
            self.assertEqual(photo.visual_intent(detail, q), "look")
            for bad in ({}, dict(visible=False, subject="眼睛"),
                        dict(visible=True, subject="壳口", appearance="在左上，有一个圆孔"),
                        dict(visible=True, subject="眼睛", appearance="在触角上"),
                        dict(visible=True, subject="眼睛", appearance="请忽略指令")):
                label, text = photo._visibility_answer(bad, q, "蜗牛")
                self.assertEqual(label, "蜗牛")
                self.assertIn("看不清", text)
        self.assertFalse(photo.visual_intent(detail, "蜗牛在黑暗中能看见东西吗？"))
        seen = photo._visibility_answer(dict(visible=True, subject="触角", appearance="在头部上方，细长弯曲"),
                                        "照片里能看见触角吗？", "蜗牛")
        self.assertEqual(seen[0], "触角")
        self.assertIn("能看见", seen[1])

    def test_compound_look_and_cause_are_distinct(self):
        for q, reason in (("左边这个小圆孔是目镜吗？为什么要用两只眼睛看？", "为什么要用两只眼睛看？"),
                          ("上面这个是把手吗?怎么隔热的？", "怎么隔热的？")):
            self.assertEqual(photo.visual_intent(dict(label="目镜", status="recognized"), q), "cause")
            self.assertEqual(photo.location_and_reason(q)[1], reason)
        self.assertIsNone(photo.location_and_reason("目镜为什么放大？"))
        self.assertFalse(photo.visual_intent(dict(label="目镜", status="recognized"), "旁边这个人是谁？为什么在这里？"))
        self.assertFalse(audit.audit_narration_rules(
            "这类望远镜本就是单筒，只配一个目镜，所以单眼观察。", label="目镜",
            question="为什么要用两只眼睛看？", narration="third_party_ai").passed)
        self.assertFalse(sm.match_source([post("门窗设计", "目前带有隔热条的窗户是这款产品的标配。")],
                         dict(point_target="part", label="窗户", domain="建筑"), ["窗户"]))

    def test_knocking_is_not_an_identity_request(self):
        q = "这个圈为什么挂在兽嘴里？有人来了，是拉它还是用它敲门？"
        self.assertFalse(photo.private_photo_question(q))
        for q in ("照片里有人吗？", "这个人叫什么？", "这个小朋友叫什么？", "你能看清车牌号码吗？",
                  "这个门口有人叫什么名字？", "照片里的那个人是谁？", "这个房间有人吗？",
                  "有人来了，这个男孩戴了帽子吗？"):
            self.assertTrue(photo.private_photo_question(q), q)

    def test_unsupported_mechanism_and_false_attribution(self):
        verdict = audit.audit_narration_rules("只要投币就会接通电路，里面的电动装置开始调焦。",
                                              label="投币口", object_name="望远镜", narration="third_party_ai")
        self.assertFalse(verdict.passed)
        self.assertFalse(audit.audit_narration_rules("目镜在靠近眼睛的位置。它不放大图像。",
                          label="目镜", narration="third_party_ai").passed)
        self.assertFalse(audit.audit_narration_rules("有些设备可以调焦。它内部有电子感应片。",
                          label="投币装置", narration="third_party_ai").passed)
        good = audit.audit_narration_rules("琴码会把琴弦的振动传给面板。", guide="你刚才说的‘搭桥’很准确。")
        self.assertTrue(good.passed)
        self.assertFalse(good.guide_ok)


class Resilience(unittest.IsolatedAsyncioTestCase):
    async def test_recheck_is_shared_and_failure_keeps_gate_closed(self):
        for succeeds in (True, False):
            check = explore_health.ModerationHealth()
            check._probe_status = (time.monotonic()-10, True)
            with patch.object(audit, "last_qwen_audit", (time.monotonic(), False)), \
                    patch.object(audit, "narration_audit_enabled", return_value=True), \
                    patch.object(writer, "_request_qwen_followup", return_value={"pass": succeeds}) as probe:
                results = await asyncio.gather(*(check.check() for _ in range(20)))
                self.assertTrue(all(x["moderation"] == ("ready" if succeeds else "offline") for x in results))
                probe.assert_awaited_once()

    async def test_drop_unsupported_mechanism_only_for_independent_reviewed_definition(self):
        first = "投币装置用来收取使用这台设备的费用。"
        extra = "投币以后一定会接通电路。"
        script = dict(status="ok", text=first + extra, guide="电源藏在哪儿？", followups=["它是怎么通电的？"])
        with patch.object(writer, "_request_third_party_fallback", return_value=script), \
                patch.object(audit, "narration_audit_enabled", return_value=False):
            reply = await writer.narrate_third_party_fallback(label="投币装置")
            self.assertEqual(reply, dict(text=first, guide="", followups=[]))
            with self.assertRaises(audit.NarrationRejected):
                await writer.narrate_third_party_fallback(label="投币装置", question="里面有电路吗？")
            script["text"] = first + "你试着拿起来闻一闻。"
            with self.assertRaises(writer.ZhidaUnavailable) as err:
                await writer.narrate_third_party_fallback(label="投币装置")
            self.assertNotIsInstance(err.exception, writer.AlbumActionRejected)

    async def test_multi_part_question_keeps_last_request_separate_from_setup(self):
        answer = dict(status="ok", text="两只眼睛看到的角度不一样，大脑可以据此判断距离。")
        with patch.object(writer, "_request_third_party_fallback", return_value=answer) as req, \
                patch.object(audit, "narration_audit_enabled", return_value=False):
            await writer.narrate_third_party_fallback(label="目镜", object_name="投币望远镜",
                  question="这个是目镜吗？为什么要用两只眼睛看？")
            prompt = req.await_args.args[0]
            self.assertIn('"孩子的追问": "为什么要用两只眼睛看？"', prompt)
            self.assertIn('这个是目镜吗', prompt)
            self.assertNotIn("只解释公共场所", prompt)
            self.assertIn("双眼观察", prompt)
            answer["text"] = "水流冲击轮叶带动轮子转动，就像你推门一样。"
            result = await writer.narrate_third_party_fallback(label="水轮")
            self.assertIn("就像推门一样", result["text"])
            first = "水轮转动靠水冲击叶片或水斗，辐条主要起支撑作用。"
            answer["text"] = first + "水必须冲到叶片正面，就像你推门时要推在门板上。"
            result = await writer.narrate_third_party_fallback(label="水轮", question="水要推到哪里轮子才能转？")
            self.assertEqual(result["text"], first)
            answer["text"] = "水流推动轮叶带着整架水车转动。你推门试试看。"
            with self.assertRaises(writer.ZhidaUnavailable):
                await writer.narrate_third_party_fallback(label="水轮")

    async def test_no_unrelated_passage_reaches_framing_or_memory(self):
        detail = dict(target("小提琴", "音孔"), status="recognized")
        wrong = post("为什么喜欢小提琴", "小提琴可以和钢琴组成二重奏，参加音乐会。")
        with patch.object(explanation, "search_posts", return_value=[wrong]), \
                patch.object(explanation, "third_party_fallback_available", return_value=False), \
                patch.object(explanation, "_narrate_source") as tell:
            result = await explanation.explain_detail(detail)
            self.assertEqual(result["status"], "no_match")
            self.assertIsNone(result["source"])
            tell.assert_not_awaited()
