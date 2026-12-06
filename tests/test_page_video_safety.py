"""被安全拦截的页 / 不安全动作提示词不得生成视频（与 /api/scene 同口径）。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import scheduler
from backend.agents.retrieval import PageContent


class TestPageVideoSafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sched = scheduler.Scheduler()
        # 本类验证安全拦截与缓存行为，与试镜筛选无关：关掉以免增加生成调用次数
        self._scr = mock.patch.dict(os.environ, {"VIDEO_SCREENING": "0"})
        self._scr.start()

    def tearDown(self):
        self._scr.stop()

    async def test_blocked_page_skips_video(self):
        content = PageContent(page_id="blocked1", text="色情原文",
                              safety={"book": {"safe": False}})
        with mock.patch.object(scheduler.cache, "get", return_value=content), \
             mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                               new=mock.AsyncMock()) as prompt, \
             mock.patch("backend.agents.video_router.generate_page_video") as gen:
            res = await self.sched.page_video("blocked1")
        self.assertTrue(res["degraded"])
        self.assertIsNone(res["video_path"])
        prompt.assert_not_called()
        gen.assert_not_called()

    async def test_unsafe_motion_prompt_skips_video(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            content = PageContent(page_id="p1", text="小和尚挑水",
                                  image_path=str(src),
                                  safety={"book": {"safe": True}})
            with mock.patch.object(scheduler, "OUTPUT_DIR", out_dir), \
                 mock.patch.object(scheduler.cache, "get", return_value=content), \
                 mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                                   new=mock.AsyncMock(return_value="色情画面")), \
                 mock.patch("backend.agents.video_router.generate_page_video") as gen:
                res = await self.sched.page_video("p1")
        self.assertTrue(res["degraded"])
        self.assertIsNone(res["video_path"])
        gen.assert_not_called()

    async def test_safe_page_generates_video(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            content = PageContent(page_id="p2", text="小和尚挑水",
                                  image_path=str(src),
                                  safety={"book": {"safe": True}})

            def fake_gen(image, prompt, audio, out, *a, **kw):
                Path(out).write_bytes(b"x" * 4096)
                return str(out)

            with mock.patch.object(scheduler, "OUTPUT_DIR", out_dir), \
                 mock.patch.object(scheduler.cache, "get", return_value=content), \
                 mock.patch.object(scheduler.cache, "put"), \
                 mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                                   new=mock.AsyncMock(return_value="小和尚抬手打招呼")), \
                 mock.patch("backend.agents.video_router.generate_page_video",
                            side_effect=fake_gen) as gen, \
                 mock.patch("backend.agents.video_qa.check",
                            return_value={"ok": True, "drift": 1.0,
                                          "motion": 0.5}), \
                 mock.patch.object(scheduler.video_index, "build",
                                   new=mock.AsyncMock(return_value=[])):
                res = await self.sched.page_video("p2")
        self.assertFalse(res.get("degraded", False))
        gen.assert_called_once()

    async def test_old_cache_without_book_key_not_blocked(self):
        # 旧缓存没有 safety.book：按未拦截处理，不能误判成 blocked。
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            content = PageContent(page_id="p3", text="小和尚挑水",
                                  image_path=str(src), safety={})

            def fake_gen(image, prompt, audio, out, *a, **kw):
                Path(out).write_bytes(b"x" * 4096)
                return str(out)

            with mock.patch.object(scheduler, "OUTPUT_DIR", out_dir), \
                 mock.patch.object(scheduler.cache, "get", return_value=content), \
                 mock.patch.object(scheduler.cache, "put"), \
                 mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                                   new=mock.AsyncMock(return_value="小和尚抬手")), \
                 mock.patch("backend.agents.video_router.generate_page_video",
                            side_effect=fake_gen) as gen, \
                 mock.patch("backend.agents.video_qa.check",
                            return_value={"ok": True, "drift": 1.0,
                                          "motion": 0.5}), \
                 mock.patch.object(scheduler.video_index, "build",
                                   new=mock.AsyncMock(return_value=[])):
                res = await self.sched.page_video("p3")
        self.assertFalse(res.get("degraded", False))
        gen.assert_called_once()


if __name__ == "__main__":
    unittest.main()