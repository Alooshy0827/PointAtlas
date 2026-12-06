"""视频时间轴索引：抽帧时间、caption 与检索上下文。"""
import unittest
from unittest import mock

from backend.agents import retrieval, video_index


class TestSampleTimes(unittest.TestCase):
    def test_first_and_last_frames_are_kept(self):
        """5 秒视频取 4 帧：首尾各一帧，中间均匀，末帧才能回答“最后”。"""
        times = video_index.sample_times(100, 20.0, 4)
        self.assertAlmostEqual(times[0], 0.2, places=2)
        self.assertAlmostEqual(times[-1], 4.8, places=2)
        self.assertAlmostEqual(times[1], 1.88, places=2)
        self.assertAlmostEqual(times[2], 3.12, places=2)

    def test_short_video_uses_available_frames(self):
        self.assertEqual(len(video_index.sample_times(2, 20.0, 4)), 2)

    def test_zero_fps_falls_back(self):
        self.assertEqual(len(video_index.sample_times(10, 0, 4)), 4)

    def test_single_frame_is_midpoint(self):
        self.assertEqual(video_index.sample_times(100, 20.0, 1), [2.5])


class TestBuild(unittest.IsolatedAsyncioTestCase):
    async def test_builds_captions_and_skips_failures(self):
        frames = [{"t": 0.5, "frame": "a.jpg"},
                  {"t": 1.5, "frame": "b.jpg"}]

        async def caption(path):
            if path == "b.jpg":
                raise RuntimeError("vlm down")
            return "小和尚扶起乌龟"

        with mock.patch.object(video_index, "_extract_frames",
                               return_value=frames), \
                mock.patch.object(video_index.vlm_story, "describe_video_frame",
                                  side_effect=caption):
            index = await video_index.build("v.mp4", "p1", max_frames=4)
        self.assertEqual(len(index), 1)
        self.assertEqual(index[0]["t"], 0.5)
        self.assertIn("扶起", index[0]["caption"])

    async def test_returns_empty_when_video_unreadable(self):
        with mock.patch.object(video_index, "_extract_frames",
                               return_value=[]):
            self.assertEqual(await video_index.build("v.mp4", "p1"), [])


class TestTimelineQuestion(unittest.TestCase):
    def test_video_timeline_in_context(self):
        content = retrieval.PageContent(
            page_id="p1", text="小和尚和乌龟",
            story="小和尚看见乌龟翻倒。",
            video_index=[
                {"t": 0.5, "caption": "小和尚蹲下"},
                {"t": 2.0, "caption": "小和尚把乌龟扶起来"},
            ])
        ctx = retrieval.retrieve_for_query(content, "视频里最后发生了什么")
        self.assertIn("视频时间线", ctx)
        self.assertIn("2.0s", ctx)
        self.assertIn("扶起来", ctx)

    def test_timeline_text_formats(self):
        text = video_index.timeline_text([
            {"t": 1.0, "caption": "小和尚笑了"},
            {"t": 2.5, "caption": ""},
        ])
        self.assertEqual(text, "1.0s：小和尚笑了")


if __name__ == "__main__":
    unittest.main()
