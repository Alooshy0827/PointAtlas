"""水印过滤：样本页的参赛声明不能进入故事/问答正文。"""
import unittest

from backend.agents import watermark


class TestWatermark(unittest.TestCase):
    def test_sample_watermark_removed(self):
        raw = ("小满和花花一起搭城堡。\n"
               "仅供第二届北京市大学生绘本创作大赛使用，请勿外传\n"
               "搭得高高的，还不倒。")
        clean = watermark.clean_text(raw)
        self.assertIn("小满和花花一起搭城堡", clean)
        self.assertIn("搭得高高的", clean)
        self.assertNotIn("仅供", clean)
        self.assertNotIn("请勿外传", clean)

    def test_watermark_phrase_removed_but_rest_kept(self):
        raw = "小满说：请勿外传我的秘密。"
        clean = watermark.clean_text(raw)
        self.assertIn("小满说", clean)
        self.assertIn("我的秘密", clean)
        self.assertNotIn("请勿外传", clean)

    def test_ocr_half_line_watermark_removed(self):
        # 真机 OCR 把水印切成半行：没有“使用/外传”结尾，也要按整行丢掉。
        rows = [
            {"text": "小满、花花只好在家里玩。", "box": [0, 0, 1, 1]},
            {"text": "仅供第二届北京市大学生”人工智能+创亲", "box": [0, 0, 1, 1]},
            {"text": "参赛使用，请勿外", "box": [0, 0, 1, 1]},
            {"text": "纸书智伴“赛题参赛使用，请勿外传", "box": [0, 0, 1, 1]},
        ]
        kept = watermark.filter_rows(rows)
        self.assertEqual([r["text"] for r in kept], ["小满、花花只好在家里玩。"])
        raw = "\n".join(r["text"] for r in rows)
        clean = watermark.clean_text(raw)
        self.assertNotIn("仅供", clean)
        self.assertNotIn("参赛", clean)
        self.assertIn("小满、花花只好在家里玩", clean)


        rows = [
            {"text": "小满在画画", "box": [1, 2, 3, 4]},
            {"text": "版权所有 请勿复制", "box": [5, 6, 7, 8]},
        ]
        kept = watermark.filter_rows(rows)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["box"], [1, 2, 3, 4])

    def test_blank_is_not_watermark(self):
        self.assertFalse(watermark.is_watermark(""))
        self.assertFalse(watermark.is_watermark("……"))


if __name__ == "__main__":
    unittest.main()
