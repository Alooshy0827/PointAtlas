"""Offline checks for ambiguous parts and false product attribution."""
import unittest

from backend.agents.object_detail import _scene_context_for
from backend.agents.source_match import match_source, plan_search, search_steps


def post(title, text, number=30):
    return dict(Title=title, ContentText=text, AuthorName="日常观察",
                Url=f"https://zhuanlan.zhihu.com/p/{number}")


def select(detail, *posts, relaxed=False):
    _, anchors, focus = plan_search(detail, use_scene_context=not relaxed)
    return match_source(posts, detail, anchors, focus, use_scene_context=not relaxed)


class AmbiguousPartTests(unittest.TestCase):
    def test_scene_requires_one_compatible_object(self):
        self.assertEqual(_scene_context_for("机身", "", "天空", ["飞机"]), "飞机")
        self.assertEqual(_scene_context_for("机身", "", "相机", ["手机"]), "")
        self.assertEqual(_scene_context_for("椅背", "", "客厅", ["餐椅"]), "餐椅")
        self.assertEqual(_scene_context_for("椅背", "木椅", "办公椅", []), "")

    def test_phone_cannot_substitute_for_aircraft_even_on_retry(self):
        phone = post("手机的内部结构", "机身可以容纳电池和电路板。")
        plane = post("飞机的结构", "机身可以容纳乘客和货物。", 31)
        self.assertIsNone(select({"label": "机身"}, phone))
        for attrs in ({"scene_context": "飞机"}, {"object": "飞机"}, {"domain": "航空航天"}):
            detail = {"label": "机身", **attrs}
            with self.subTest(detail=detail):
                self.assertIsNone(select(detail, phone, relaxed=True))
                self.assertEqual(select(detail, phone, plane)[1]["url"], plane["Url"])
        self.assertIsNotNone(select({"label": "机身", "object": "手机"}, phone))
        explicit = post("结构原理", "手机的机身可以容纳电池和电路板。")
        self.assertIsNotNone(select({"label": "手机机身"}, explicit))
        self.assertIsNone(select({"label": "机身", "object": "手机"}, plane))

    def test_compound_and_parent_do_not_leak_other_domains(self):
        mixed = post("飞机与手机的比较", "手机机身可以容纳电池，飞机则大得多。")
        detail = {"label": "飞机机身"}
        steps = search_steps(detail, "", plan_search(detail))
        self.assertTrue(any(s.parent == "飞机" for s in steps))
        for step in steps:
            self.assertIsNone(match_source([mixed], step.detail, step.anchors, use_scene_context=step.scene))

    def test_keep_camera_and_general_explanations(self):
        camera = post("相机的结构", "相机的机身用来容纳感光元件。")
        self.assertIsNotNone(select({"label": "机身", "object": "相机"}, camera))
        for label, fact in (("机身", "机身主要用来固定和保护内部零件。"),
                            ("椅背", "椅背能支撑坐着的人的背部。"),
                            ("椅背", "椅背的弧度可以顺应人的背部曲线。")):
            with self.subTest(fact=fact):
                self.assertIsNotNone(select({"label": label}, post("生活中的结构", fact)))

    def test_model_features_need_more_than_a_chair_type(self):
        detail = {"label": "椅背", "object": "办公椅"}
        for title in ("办公椅单品讲解", "办公椅旗舰新品", "办公椅 KZ-807 结构"):
            self.assertIsNone(select(detail, post(title, "椅背可以跟随身体改变角度。")))
        self.assertIsNone(select(detail, post("办公椅的结构", "这款椅背可以随身体自动调节。")))
        general = post("办公椅的结构", "办公椅的椅背可以支撑人的背部。")
        self.assertIsNotNone(select(detail, general))
        self.assertIsNone(select({"label": "椅背", "scene_context": "木椅"}, general, relaxed=True))

    def test_discard_mismatched_continuation_only(self):
        detail = {"label": "椅背", "object": "木椅"}
        fact = "木椅的椅背可以支撑人的背部"
        mixed = post("木椅的结构", fact + "。这款办公椅还具有动态支撑功能。")
        self.assertEqual(select(detail, mixed)[1]["evidence"], fact)


if __name__ == "__main__":
    unittest.main()
