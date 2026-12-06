"""画风一致性：风格圣经幂等、调色对齐不跑偏、视频对齐不丢帧。"""
import tempfile
import unittest
from pathlib import Path

from backend.agents import style_bible, style_transfer


class StyleBibleTest(unittest.TestCase):
    def test_apply_adds_marker_once(self):
        out = style_bible.apply("小和尚挑水")
        self.assertIn("小和尚挑水", out)
        self.assertIn(style_bible.STYLE_VERSION, out)
        self.assertEqual(out, style_bible.apply(out))

    def test_apply_empty_prompt_has_no_leading_comma(self):
        out = style_bible.apply("")
        self.assertTrue(out.startswith("画风："))
        self.assertNotIn("，画风", out)

    def test_marker_prevents_duplicate_when_called_twice(self):
        once = style_bible.apply("翻页")
        twice = style_bible.apply(once)
        self.assertEqual(once.count(style_bible.STYLE_VERSION), 1)
        self.assertEqual(twice.count(style_bible.STYLE_VERSION), 1)


class StyleTransferTest(unittest.TestCase):
    def setUp(self):
        try:
            import cv2  # noqa: F401
            import numpy  # noqa: F401
        except Exception as exc:  # 离线环境缺依赖时跳过
            self.skipTest(f"缺 cv2/numpy：{exc}")

    def test_transfer_frame_pulls_mean_toward_reference(self):
        import cv2
        import numpy as np

        ref = np.full((32, 32, 3), (90, 140, 200), dtype=np.uint8)   # BGR 暖米色
        frame = np.full((32, 32, 3), (20, 220, 40), dtype=np.uint8)  # 偏绿
        ref_lab = cv2.cvtColor(ref, cv2.COLOR_BGR2LAB).astype(np.float32)
        px = ref_lab.reshape(-1, 3)
        mean, std = px.mean(axis=0), px.std(axis=0) + 1e-6

        out = style_transfer._transfer_frame(frame, mean, std, alpha=1.0)
        self.assertEqual(out.shape, frame.shape)
        self.assertLess(
            float(np.abs(out.astype(float) - ref.astype(float)).mean()),
            float(np.abs(frame.astype(float) - ref.astype(float)).mean()))

    def test_align_video_keeps_frame_count(self):
        import cv2
        import numpy as np

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            ref = td / "ref.png"
            cv2.imwrite(str(ref), np.full((64, 64, 3), (90, 140, 200), np.uint8))
            src = td / "src.mp4"
            writer = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"mp4v"),
                                     16, (64, 64))
            for _ in range(4):
                writer.write(np.full((64, 64, 3), (20, 220, 40), np.uint8))
            writer.release()

            out = style_transfer.align_video(src, ref, src, alpha=0.6)
            cap = cv2.VideoCapture(out)
            n = 0
            while cap.read()[0]:
                n += 1
            cap.release()
            self.assertEqual(n, 4)

    def test_disabled_returns_original(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"STYLE_ALIGN": "0"}):
            self.assertFalse(style_transfer.enabled())
            self.assertEqual(style_transfer.align_video("nope.mp4", "nope.png"),
                             "nope.mp4")


if __name__ == "__main__":
    unittest.main()
