"""page_video() 缓存命中必须校验 mp4 可播，0 字节/半截文件不能算已生成。

旧实现只看 `out.exists()`，0 字节/半截 mp4 也会回 cached=True + url，
前端拿到无法播放的视频且永远不会重跑。这里锁住两件事：
  1. _video_playable 便宜、失败不抛异常；
  2. page_video 只有可播才命中缓存，不可播继续走正常生成路径。
全程用桩，不真正解码视频、不调用外部服务。
"""
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from backend import scheduler
from backend import media_state
from backend.agents import video_qa
from backend.agents.retrieval import PageContent


class _FakeCap:
    """cv2.VideoCapture 的最小桩：可控 isOpened / 帧数 / 首帧读取。"""

    def __init__(self, opened=True, frame_count=12, first_ok=True):
        self._opened = opened
        self._frame_count = frame_count
        self._first_ok = first_ok
        self.released = False

    def isOpened(self):
        return self._opened

    def get(self, prop):
        return float(self._frame_count)

    def read(self):
        return (True, object()) if self._first_ok else (False, None)

    def release(self):
        self.released = True


class TestVideoPlayable(unittest.TestCase):
    """_video_playable：只读首帧的轻量校验，任何失败都返回 False 而不抛。"""

    def _call_with_cap(self, cap, size=4096):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "clip.mp4"
            p.write_bytes(b"0" * size)
            with mock.patch("cv2.VideoCapture", return_value=cap):
                return scheduler._video_playable(p)

    def test_missing_file_is_not_playable(self):
        self.assertFalse(scheduler._video_playable(Path("/no/such/clip.mp4")))

    def test_tiny_file_rejected_before_opening_cv2(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "clip.mp4"
            p.write_bytes(b"x")  # < 1KB
            with mock.patch("cv2.VideoCapture") as vc:
                self.assertFalse(scheduler._video_playable(p))
            vc.assert_not_called()

    def test_cap_cannot_open(self):
        self.assertFalse(self._call_with_cap(_FakeCap(opened=False)))

    def test_zero_frame_count(self):
        self.assertFalse(self._call_with_cap(_FakeCap(frame_count=0)))

    def test_first_frame_unreadable(self):
        self.assertFalse(self._call_with_cap(_FakeCap(first_ok=False)))

    def test_valid_video_is_playable_and_released(self):
        cap = _FakeCap(opened=True, frame_count=12, first_ok=True)
        self.assertTrue(self._call_with_cap(cap))
        self.assertTrue(cap.released)

    def test_exception_is_swallowed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "clip.mp4"
            p.write_bytes(b"0" * 4096)
            with mock.patch("cv2.VideoCapture",
                            side_effect=RuntimeError("decode boom")):
                self.assertFalse(scheduler._video_playable(p))


class TestPageVideoCache(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sched = scheduler.Scheduler()

    async def _exercise(self, page_id, corrupt_bytes, *, cap=None, qa=False,
                        check=None):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            content = PageContent(page_id=page_id, text="小和尚挑水",
                                  image_path=str(src),
                                  content_revision="rev-test",
                                  safety={"book": {"safe": True}})
            out = out_dir / f"{page_id}_video.mp4"
            if corrupt_bytes is not None:
                out.write_bytes(corrupt_bytes)  # 文件存在，但内容坏
            if qa:
                sig = media_state.file_sig(out)
                video_qa.save_verdict(
                    out_dir, page_id,
                    {"ok": True, "file_sig": sig, "attempts": 1,
                     "revision": "rev-test", "render_id": "r-test"})
                # F05/B01：合格 QA 还要有同一内容版本的发布记录才是真正 ready。
                media_state.mark_published(
                    out, page_id, qa_sig=sig, revision="rev-test",
                    render_id="r-test")
            gen = mock.patch(
                "backend.agents.video_router.generate_page_video",
                return_value=str(out))
            with ExitStack() as stack:
                stack.enter_context(
                    mock.patch.object(scheduler, "OUTPUT_DIR", out_dir))
                # 本类验证缓存可播性契约，与试镜筛选无关：关掉以免增加生成调用
                stack.enter_context(
                    mock.patch.dict(os.environ, {"VIDEO_SCREENING": "0"}))
                stack.enter_context(mock.patch.object(
                    scheduler.cache, "get", return_value=content))
                stack.enter_context(mock.patch.object(scheduler.cache, "put"))
                stack.enter_context(mock.patch.object(
                    scheduler.vlm_story, "generate_motion_prompt",
                    new=mock.AsyncMock(return_value="小和尚抬手打招呼")))
                gen_mock = stack.enter_context(gen)
                stack.enter_context(mock.patch.object(
                    scheduler.video_index, "build",
                    new=mock.AsyncMock(return_value=[])))
                if cap is not None:
                    stack.enter_context(
                        mock.patch("cv2.VideoCapture", return_value=cap))
                if check is not None:
                    stack.enter_context(mock.patch.object(
                        video_qa, "check", return_value=check))
                res = await self.sched.page_video(page_id)
            return res, gen_mock

    async def test_zero_byte_cache_regenerates_instead_of_hit(self):
        # 0 字节 mp4：真实 _video_playable 仅凭大小就判不可播（不碰 cv2）。
        # 生成桩仍返回 0 字节文件：R04 要求它不得发布，只能降级。
        res, gen = await self._exercise("pbad", b"")
        self.assertFalse(res["cached"])
        self.assertTrue(res.get("degraded", False))
        gen.assert_called_once()

    async def test_playable_cache_short_circuits_generation(self):
        res, gen = await self._exercise(
            "pok", b"0" * 4096, qa=True,
            cap=_FakeCap(opened=True, frame_count=12, first_ok=True))
        self.assertTrue(res["cached"])
        gen.assert_not_called()

    async def test_playable_cache_without_qa_regenerates(self):
        # B01：旧缓存没有 QA/发布凭证，来源未知，不能补检贴标签，必须重新生成。
        res, gen = await self._exercise(
            "pnoqa", b"0" * 4096,
            cap=_FakeCap(opened=True, frame_count=12, first_ok=True),
            check={"ok": True, "drift": 1.0, "motion": 0.5})
        self.assertFalse(res["cached"])
        gen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
