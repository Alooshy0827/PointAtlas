"""OCR 文字锚点的归一化与离线指读。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class TestTextAnchors(unittest.TestCase):
    def test_text_anchors_normalized(self):
        from backend.agents.orchestrator import _text_anchors
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.png"
            Image.new("RGB", (100, 200), "white").save(p)
            rows = [{"text": "你好世界",
                     "box": [(10, 20), (90, 20), (90, 40), (10, 40)]}]
            anchors = _text_anchors(rows, str(p))
        self.assertEqual(len(anchors), 1)
        a = anchors[0]
        self.assertEqual(a["kind"], "text")
        self.assertEqual(a["name"], "你好世界")
        self.assertAlmostEqual(a["bbox"][0], 0.1, places=3)
        self.assertAlmostEqual(a["bbox"][1], 0.1, places=3)
        self.assertAlmostEqual(a["bbox"][2], 0.8, places=3)
        self.assertAlmostEqual(a["bbox"][3], 0.1, places=3)

    def test_touch_text_anchor_reads_line(self):
        from backend.agents import retrieval
        anchor = {"name": "你好世界", "desc": "你好世界", "kind": "text",
                  "bbox": [0.1, 0.1, 0.8, 0.1]}
        content = SimpleNamespace(objects=[anchor], scene="")
        res = retrieval.recognize_touch(content, 0.5, 0.15, name="你好世界")
        self.assertTrue(res["matched"])
        self.assertEqual(res["kind"], "text")
        self.assertEqual(res["description"], "你好世界")


if __name__ == "__main__":
    unittest.main()