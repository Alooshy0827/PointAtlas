"""C05/C06：最终成片索引与交互动作（定位/当前帧/点击）。"""
import unittest

from backend import interaction
from backend.agents import video_targets
from backend.agents.retrieval import PageContent


def _index():
    contents = {
        "p1": PageContent(
            page_id="p1", story="小兔子在森林里。",
            objects=[{"name": "小兔子", "bbox": [0.2, 0.2, 0.2, 0.2]}],
            text_spans=[{"text": "森林", "bbox": [0.5, 0.6, 0.2, 0.1]}],
        ),
        "p2": PageContent(
            page_id="p2", story="小兔子回家了。",
            objects=[{"name": "小兔子", "bbox": [0.1, 0.1, 0.15, 0.15]}],
            text_spans=[],
        ),
    }
    plan = {"shots": []}
    timeline = [
        {"shot_id": "s1", "page_id": "p1", "source_page_ids": ["p1"],
         "start_ms": 0, "end_ms": 5000, "narration": "小兔子在森林里。",
         "entities": ["小兔子"], "texts": ["森林"], "kind": "body"},
        {"shot_id": "s2", "page_id": "p2", "source_page_ids": ["p2"],
         "start_ms": 5000, "end_ms": 9000, "narration": "小兔子回家了。",
         "entities": ["小兔子"], "texts": [], "kind": "body"},
    ]
    return video_targets.build("b1", plan, contents, timeline,
                               render_id="r1", asset_sha256="sha1")


class TestVideoTargets(unittest.TestCase):
    def test_index_binds_render_and_asset(self):
        idx = _index()
        self.assertEqual(idx["render_id"], "r1")
        self.assertEqual(idx["asset_sha256"], "sha1")
        self.assertEqual(len(idx["scenes"]), 2)
        self.assertEqual(len(idx["entities"]), 1)
        ent = idx["entities"][0]
        self.assertEqual(ent["name"], "小兔子")
        self.assertEqual(len(ent["visible"]), 2)
        self.assertTrue(idx["texts"])


class TestInteraction(unittest.TestCase):
    def setUp(self):
        self.index = _index()

    def test_locate_entity_seeks_and_highlights(self):
        res = interaction.respond(self.index, "小兔子在哪里？", language="zh")
        self.assertIn("小兔子", res["answer"])
        kinds = [a["type"] for a in res["actions"]]
        self.assertIn("seek", kinds)
        self.assertIn("highlight_entity", kinds)
        self.assertEqual(res["resume_policy"], "locate_and_highlight")

    def test_find_text_uses_real_text_box(self):
        res = interaction.respond(self.index, "查找“森林”", language="zh")
        self.assertIn("森林", res["answer"])
        hl = [a for a in res["actions"] if a["type"] == "highlight_text"][0]
        self.assertEqual(hl["box_xywh_norm"], [0.5, 0.6, 0.2, 0.1])

    def test_current_frame_does_not_seek(self):
        res = interaction.respond(self.index, "这一帧有什么？",
                                  frame_time_ms=6000, language="zh")
        self.assertIn("小兔子", res["answer"])
        self.assertFalse(any(a["type"] == "seek" for a in res["actions"]))

    def test_playback_command(self):
        res = interaction.respond(self.index, "暂停", language="zh")
        self.assertEqual(res["actions"], [{"type": "pause"}])

    def test_touch_inside_returns_entity(self):
        # 第二段小兔子 bbox 在左上 0.1~0.25；点中点应命中
        res = interaction.touch(self.index, 6000, [0.18, 0.18])
        self.assertTrue(res["matched"])
        self.assertEqual(res["entity_id"], "ent:小兔子")

    def test_touch_outside_is_not_matched(self):
        res = interaction.touch(self.index, 6000, [0.9, 0.9])
        self.assertFalse(res["matched"])

    def test_not_found_does_not_fake_target(self):
        res = interaction.respond(self.index, "找到大象", language="zh")
        self.assertFalse(res["actions"])
        self.assertIn("没有找到", res["answer"])


if __name__ == "__main__":
    unittest.main()
