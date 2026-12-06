"""指物命中：角色与物体在同一套"最小面积包含"规则里竞争。

真机实测（2026-11-17，官方赛题绘本《小满和花花搭积木》第 2 页）：
VLM 给「积木城堡」的框覆盖了整整左半页（归一化面积 0.167），把两个主角
都框了进去；「小满」的精确框只存在于 `characters`（面积 0.061）。旧实现
只遍历 `objects`，于是孩子明明指着小满，系统答"这是积木城堡"，连带
分角色配音也永远路由不到小满的音色。

这里锁住三件事：
  1. 角色框更紧时，角色赢；
  2. 物体框更紧时，物体仍然赢（不能因为加了角色就把正常指物全抢走）；
  3. 命中角色时 kind="character"，投影端靠它路由音色。
"""
from __future__ import annotations

import unittest

from backend.agents import retrieval
from backend.agents.retrieval import PageContent


def _page(objects, characters=()):
    return PageContent(page_id="p", text="", story="", objects=list(objects),
                       characters=list(characters))


class TestCharacterTouch(unittest.TestCase):
    def test_character_wins_when_box_is_tighter(self):
        # 实测数据：城堡粗框覆盖左半页，小满的框只在她身上
        castle = {"name": "积木城堡", "desc": "用积木搭的城堡",
                  "bbox": [0.0, 0.32, 0.52, 0.32], "kind": "object"}
        xiaoman = {"name": "小满", "desc": "穿红色衣服的小女孩",
                   "bbox": [0.10, 0.37, 0.21, 0.29]}
        page = _page([castle], [xiaoman])
        got = retrieval.recognize_touch(page, 0.205, 0.515)
        self.assertTrue(got["matched"])
        self.assertEqual("小满", got["object"])
        self.assertEqual("character", got["kind"])

    def test_object_still_wins_when_tighter(self):
        """指在城堡右侧、角色框之外：仍应命中城堡。"""
        castle = {"name": "积木城堡", "desc": "用积木搭的城堡",
                  "bbox": [0.60, 0.30, 0.18, 0.20], "kind": "object"}
        xiaoman = {"name": "小满", "desc": "穿红色衣服的小女孩",
                   "bbox": [0.05, 0.35, 0.15, 0.28]}
        page = _page([castle], [xiaoman])
        got = retrieval.recognize_touch(page, 0.69, 0.40)
        self.assertEqual("积木城堡", got["object"])
        self.assertEqual("object", got["kind"])

    def test_character_without_bbox_is_ignored(self):
        """VLM 没给角色坐标时不能凭名字抢命中。"""
        castle = {"name": "积木城堡", "desc": "用积木搭的城堡",
                  "bbox": [0.0, 0.32, 0.52, 0.32], "kind": "object"}
        page = _page([castle], [{"name": "小满", "desc": "小女孩", "bbox": None}])
        got = retrieval.recognize_touch(page, 0.2, 0.5)
        self.assertEqual("积木城堡", got["object"])

    def test_anchor_name_can_be_a_character(self):
        """投影端已选中角色名时，anchor 分支要能直接返回它。"""
        page = _page([], [{"name": "花花", "desc": "穿红衣服的小女孩",
                           "bbox": [0.3, 0.3, 0.2, 0.3]}])
        got = retrieval.recognize_touch(page, 0.4, 0.45, name="花花")
        self.assertTrue(got["matched"])
        self.assertEqual("花花", got["object"])

    def test_old_page_without_characters_attr(self):
        """老档案（无 characters 属性）不能崩。"""
        page = _page([{"name": "小鱼", "desc": "一条小鱼",
                       "bbox": [0.1, 0.1, 0.2, 0.2]}])
        page.characters = []
        got = retrieval.recognize_touch(page, 0.2, 0.2)
        self.assertEqual("小鱼", got["object"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
