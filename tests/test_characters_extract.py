"""从 VLM objects 反推角色：真机缺口的回归网。

背景（2026-11-17 完整流程实跑）：官方赛题绘本《小满和花花搭积木》第 2 页，
VLM 在 objects 里给出「小满 / 穿红色衣服的小女孩」「花花 / 穿红色衣服的小女孩」，
`characters` 却是 `[]`，导致分角色配音、角色口吻问答、投影端自动点亮全部失效。

这里锁住三件事：
  1. 真角色抽得出来；
  2. 物品与 OCR 文字块**一个都不能**被当成角色（同页 19 个 object 里 16 个是文字块）；
  3. bbox 原样带过，VLM 没给就保持 None，不编造。
"""
from __future__ import annotations

import unittest

from backend.agents import characters as C

# 真实 VLM 输出（节选，字段与线上一致）
REAL_OBJECTS = [
    {"name": "小满", "desc": "穿红色衣服的小女孩", "bbox": None},
    {"name": "花花", "desc": "穿红色衣服的小女孩", "bbox": None},
    {"name": "积木城堡", "desc": "用积木搭成的城堡",
     "bbox": [0.698, 0.24, 0.192, 0.125]},
    {"name": "滴答滴答下雨了，", "desc": "滴答滴答下雨了，",
     "bbox": [0.0734, 0.1047, 0.1703, 0.0578]},
    {"name": "三块、", "desc": "三块、", "bbox": [0.6148, 0.1219, 0.0461, 0.0437]},
    {"name": "小满、花花只好在家里玩。", "desc": "小满、花花只好在家里玩。",
     "bbox": [0.0734, 0.1719, 0.2109, 0.0406]},
    {"name": "仅供第二届北京市大学生”人工智能+”创新大赛", "desc": "",
     "bbox": [0.0648, 0.2406, 0.3469, 0.1922]},
    {"name": "汉字源流", "desc": "", "bbox": [0.1672, 0.9531, 0.0422, 0.0266]},
    {"name": "阅读指导|数一数，每幅小图中的城堡是用几块积木搭成的？", "desc": "",
     "bbox": [0.6367, 0.9516, 0.25, 0.0266]},
    {"name": "五块，", "desc": "五块，", "bbox": [0.5422, 0.7219, 0.0492, 0.0469]},
]

REAL_TEXT = ("滴答滴答下雨了，小满、花花只好在家里玩。"
             "“我们一起搭城堡，搭高高，还不倒。”"
             "积木城堡没有倒。")


class TestFromObjects(unittest.TestCase):
    def test_real_page_extracts_two_characters(self):
        got = C.from_objects(REAL_OBJECTS, text=REAL_TEXT)
        names = [c["name"] for c in got]
        self.assertEqual(["小满", "花花"], names)

    def test_never_mistakes_objects_or_ocr_blocks(self):
        """同页 16 个 OCR 文字块 + 积木城堡，必须一个都不算角色。"""
        got = C.from_objects(REAL_OBJECTS, text=REAL_TEXT)
        names = {c["name"] for c in got}
        for bad in ("积木城堡", "汉字源流", "三块、", "五块，",
                    "滴答滴答下雨了，", "小满、花花只好在家里玩。",
                    "仅供第二届北京市大学生”人工智能+”创新大赛",
                    "阅读指导|数一数，每幅小图中的城堡是用几块积木搭成的？"):
            self.assertNotIn(bad, names, f"误抽：{bad}")

    def test_bbox_passed_through_and_never_invented(self):
        objs = [{"name": "小鱼", "desc": "一条游动的小鱼",
                 "bbox": [0.1, 0.2, 0.05, 0.08]},
                {"name": "小熊", "desc": "一只站起来的小熊", "bbox": None}]
        got = {c["name"]: c["bbox"] for c in C.from_objects(objs)}
        self.assertEqual([0.1, 0.2, 0.05, 0.08], got["小鱼"])
        self.assertIsNone(got["小熊"], "VLM 没给 bbox 时不能编造坐标")

    def test_empty_and_malformed_input(self):
        self.assertEqual([], C.from_objects(None))
        self.assertEqual([], C.from_objects([]))
        self.assertEqual([], C.from_objects(["小满"]))          # 非 dict
        self.assertEqual([], C.from_objects([{"name": ""}]))

    def test_desc_absent_falls_back_to_story_action(self):
        """VLM 没给 desc 时，靠正文里的『名字 + 动作』仍能认出角色。"""
        objs = [{"name": "小满", "desc": "", "bbox": None},
                {"name": "积木", "desc": "", "bbox": None}]
        got = [c["name"] for c in C.from_objects(objs, text="小满说：我们搭城堡吧。")]
        self.assertIn("小满", got)
        self.assertNotIn("积木", got)

    def test_limit_respected(self):
        objs = [{"name": n, "desc": "穿红衣服的小女孩", "bbox": None}
                for n in ("小满", "花花", "小美", "小刚", "小丽")]
        self.assertEqual(4, len(C.from_objects(objs, limit=4)))

    def test_quantity_words_excluded(self):
        for name in ("三块、", "五块，", "七个", "2只", "十页"):
            with self.subTest(name=name):
                got = C.from_objects([{"name": name, "desc": name, "bbox": None}],
                                     text=name)
                self.assertEqual([], got)


class TestSanitize(unittest.TestCase):
    """VLM 直接把物品写进 characters 时，要能剔掉（真机实测「积木城堡」）。"""

    def test_real_vlm_characters_list(self):
        raw = [{"name": "小满", "desc": "穿红色衣服的小女孩"},
               {"name": "花花", "desc": "穿红色衣服的小女孩"},
               {"name": "积木城堡", "desc": "用积木搭的城堡"}]
        self.assertEqual(["小满", "花花"],
                         [c["name"] for c in C.sanitize(raw)])

    def test_names_that_look_like_objects_but_are_alive(self):
        """小花/小云/小石头 是常见人名，desc 有生命线索时必须保留。"""
        raw = [{"name": "小花", "desc": "一只黄色的小狗"},
               {"name": "小云", "desc": "穿蓝裙子的小女孩"},
               {"name": "小石头", "desc": "一个男孩"}]
        self.assertEqual(3, len(C.sanitize(raw)))

    def test_plain_objects_dropped(self):
        for name in ("红气球", "纸房子", "小木桥"):
            with self.subTest(name=name):
                self.assertEqual([], C.sanitize([{"name": name, "desc": ""}]))

    def test_accepts_plain_strings_and_dedupes(self):
        self.assertEqual(["小鱼"],
                         [c["name"] for c in C.sanitize(["小鱼", "小鱼"])])

    def test_limit(self):
        raw = [{"name": n, "desc": "穿红衣服的小女孩"}
               for n in ("小满", "花花", "小美")]
        self.assertEqual(2, len(C.sanitize(raw, limit=2)))


class TestMerge(unittest.TestCase):
    def test_dedupes_and_prefers_existing(self):
        existing = [{"name": "小满", "desc": "VLM 原名"}]
        extra = [{"name": "小满", "desc": "反推名"},
                 {"name": "花花", "desc": "穿红衣服的小女孩"}]
        out = C.merge(existing, extra)
        self.assertEqual(["小满", "花花"], [c["name"] for c in out])
        self.assertEqual("VLM 原名", out[0]["desc"], "同名应以已有序为准")

    def test_accepts_plain_strings(self):
        out = C.merge(["小鱼"], [{"name": "小和尚", "desc": ""}])
        self.assertEqual(["小鱼", "小和尚"], [c["name"] for c in out])

    def test_limit(self):
        out = C.merge([{"name": "a"}, {"name": "b"}],
                      [{"name": "c"}], limit=2)
        self.assertEqual(2, len(out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
