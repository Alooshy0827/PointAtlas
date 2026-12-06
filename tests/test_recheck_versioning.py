"""F03：异步视频任务必须绑定页面内容版本。

regen/重新处理会换 `content_revision`；旧任务无论何时完成，都不能把旧故事
写回缓存、不能发布旧视频、不能覆盖新版本状态。
"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from backend import media_state, scheduler as sched_mod
from backend.agents import page_motion, page_text_clean, seed_bank, video_qa
from backend.agents.retrieval import PageContent


def _make_page(path: Path):
    img = np.full((800, 640, 3), 240, dtype=np.uint8)
    cv2.imwrite(str(path), img)


def _content(rev: str, story: str) -> PageContent:
    return PageContent(page_id="pX", text="正文", story=story,
                       image_path=str(_PAGE), content_revision=rev)


_PAGE = None


class StaleVideoTaskTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        global _PAGE
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name)
        _PAGE = self.out / "page.jpg"
        _make_page(_PAGE)
        self.old = _content("revOLD", "OLD STORY")
        self.new = _content("revNEW", "NEW STORY")
        self._patches = [
            mock.patch.object(sched_mod, "OUTPUT_DIR", self.out),
            mock.patch.object(sched_mod, "_screening_on", return_value=False),
            mock.patch.object(page_motion, "enabled", return_value=False),
            mock.patch.object(page_text_clean, "enabled", return_value=False),
            mock.patch.object(video_qa, "enabled", return_value=True),
            mock.patch.object(seed_bank, "record"),
            mock.patch.object(sched_mod.vlm_story, "generate_motion_prompt",
                              new=mock.AsyncMock(return_value="小和尚挥手")),
            mock.patch.object(sched_mod.video_index, "build",
                              new=mock.AsyncMock(return_value=[])),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    async def test_stale_task_cannot_publish_or_write_cache(self):
        calls = {"get": 0}

        def cache_get(_pid):
            calls["get"] += 1
            # 第一次是本任务启动时的快照；之后模拟 regen 已换成新内容。
            return self.old if calls["get"] == 1 else self.new

        def fake_generate(image, prompt, audio, output_path, prefer=None, **kw):
            Path(output_path).write_bytes(b"x" * 4096)
            return str(output_path)

        put = mock.Mock()
        with mock.patch.object(sched_mod.cache, "get", side_effect=cache_get), \
             mock.patch.object(sched_mod.cache, "put", put), \
             mock.patch("backend.agents.video_router.generate_page_video",
                        side_effect=fake_generate), \
             mock.patch.object(video_qa, "check",
                               return_value={"ok": True, "drift": 1.0,
                                             "motion": 1.0}), \
             mock.patch.object(video_qa, "save_verdict"):
            res = await sched_mod.Scheduler()._page_video_run("pX")

        self.assertTrue(res.get("degraded"))
        self.assertEqual(res.get("reason_code"), "stale_content")
        put.assert_not_called()
        self.assertFalse((self.out / "pX_video.mp4").exists(),
                         "旧版本视频不得发布到公共成品路径")
        self.assertTrue(list((self.out / "_rejected").glob("*.mp4")),
                        "旧版本样片应移入私有拒绝区留证，而不是直接删除")

    async def test_stale_verify_does_not_publish_existing_file(self):
        candidate = self.out / "pX_video.mp4"
        candidate.write_bytes(b"x" * 4096)
        with mock.patch.object(sched_mod.cache, "get",
                               return_value=self.new), \
             mock.patch.object(video_qa, "check") as check:
            res = await sched_mod.Scheduler()._verify_existing_video(
                "pX", self.old)

        self.assertTrue(res.get("degraded"))
        self.assertEqual(res.get("reason_code"), "stale_content")
        check.assert_not_called()
        self.assertFalse(
            (self.out / "pX_video.mp4.published.json").exists())


if __name__ == "__main__":
    unittest.main()
