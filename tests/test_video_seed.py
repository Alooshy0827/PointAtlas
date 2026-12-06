"""视频 seed 可复现：同页图 + 同提示词必须得到同一个 seed。"""
import tempfile
import unittest
from pathlib import Path

from backend.agents import video_comfy


class TestStableSeed(unittest.TestCase):
    def test_same_input_same_seed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.jpg"
            p.write_bytes(b"fake-jpeg-bytes")
            a = video_comfy.stable_seed(p, "小和尚站起身")
            self.assertEqual(a, video_comfy.stable_seed(p, "小和尚站起身"))
            self.assertLess(a, 2 ** 31)

    def test_prompt_or_image_changes_seed(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = Path(d) / "a.jpg"
            p2 = Path(d) / "b.jpg"
            p1.write_bytes(b"one")
            p2.write_bytes(b"two")
            self.assertNotEqual(video_comfy.stable_seed(p1, "x"),
                                video_comfy.stable_seed(p2, "x"))
            self.assertNotEqual(video_comfy.stable_seed(p1, "x"),
                                video_comfy.stable_seed(p1, "y"))

    def test_missing_file_still_stable(self):
        seed = video_comfy.stable_seed("no-such.jpg", "p")
        self.assertEqual(seed, video_comfy.stable_seed("no-such.jpg", "p"))


if __name__ == "__main__":
    unittest.main()
