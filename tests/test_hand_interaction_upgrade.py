"""后端低置信度澄清与位置指代。"""
import unittest

from backend import interaction


class TestClarifyAndDeictic(unittest.TestCase):
    def _index(self):
        return {
            "scenes": [],
            "entities": [{
                "entity_id": "e1", "name": "小猫", "aliases": [],
                "visible": [{"shot_id": "s1", "start_ms": 0, "end_ms": 10000,
                             "bbox_xywh_norm": [0.2, 0.2, 0.2, 0.2]}]}],
            "texts": [
                {"text": "积木城堡", "start_ms": 1000, "end_ms": 5000,
                 "bbox_xywh_norm": [0.1, 0.1, 0.2, 0.1]},
                {"text": "城堡", "start_ms": 1000, "end_ms": 5000,
                 "bbox_xywh_norm": [0.1, 0.1, 0.1, 0.1]},
            ],
        }

    def test_weak_text_match_asks_clarify(self):
        idx = self._index()
        mem = {}
        out = interaction.respond(idx, "高亮积木城堡没有倒",
                                  frame_time_ms=1000, language="zh",
                                  memory=mem)
        self.assertIn("clarify", out)
        self.assertEqual(len(out["clarify"]["options"]), 2)
        # 下一句“第一个”继续解析，不再重新猜
        out2 = interaction.respond(idx, "第一个", frame_time_ms=1000,
                                   language="zh", memory=mem)
        self.assertTrue(any(a.get("type") == "highlight_text"
                            for a in out2.get("actions") or []))

    def test_deictic_uses_point(self):
        idx = self._index()
        out = interaction.respond(idx, "这是什么？", frame_time_ms=1000,
                                  language="zh", memory={},
                                  point_xy=[0.3, 0.3])
        self.assertIn("小猫", out.get("answer", ""))
        self.assertTrue(any(a.get("type") == "highlight_entity"
                            for a in out.get("actions") or []))


if __name__ == "__main__":
    unittest.main()
