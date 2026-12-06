"""多页拼接：失败时不留下半截成片（前端会按存在的 mp4 直接播放）。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import story_video


class TestStitchAtomic(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.td, ignore_errors=True))
        self.clips = []
        for i in range(2):
            p = self.td / f"c{i}.mp4"
            p.write_bytes(b"vid")
            self.clips.append({"video": str(p)})
        self.dest = self.td / "story.mp4"

    def test_success_writes_via_part_then_commits(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen["dest"] = cmd[-1]
            Path(cmd[-1]).write_bytes(b"stitched")

        with mock.patch.object(story_video, "_ffmpeg", return_value="ffmpeg"), \
                mock.patch.object(story_video, "duration_of", return_value=5.0), \
                mock.patch.object(story_video.subprocess, "run", side_effect=fake_run):
            total = story_video.stitch(self.clips, self.dest)
        self.assertEqual(total, 5.0)
        self.assertEqual(self.dest.read_bytes(), b"stitched")
        self.assertTrue(seen["dest"].endswith(".part.mp4"))
        self.assertFalse(self.dest.with_name(self.dest.stem + ".part.mp4").exists())

    def test_failure_leaves_no_partial_output(self):
        with mock.patch.object(story_video, "_ffmpeg", return_value="ffmpeg"), \
                mock.patch.object(story_video, "duration_of", return_value=5.0), \
                mock.patch.object(story_video.subprocess, "run",
                                   side_effect=RuntimeError("ffmpeg died")):
            with self.assertRaises(RuntimeError):
                story_video.stitch(self.clips, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.dest.with_name(self.dest.stem + ".part.mp4").exists())


if __name__ == "__main__":
    unittest.main()
