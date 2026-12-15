"""R06/R07：可重试失败、显式重试、补检与预算持久化。

原缺陷：
  - 首次质量失败被写成 unsupported，之后 POST / wait=1 都不再生成；
  - 有可播 MP4、无质检记录、无任务时永久报 verifying，没有恢复路径。
"""
import asyncio
import os
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from backend import media_state, scheduler as sched_mod
from backend.agents import retrieval, video_prefetch, video_qa

_VIDEO_BYTES = b"x" * 4096


def _reset_prefetch():
    """清空队列模块的全局状态，避免测试之间互相串任务。"""
    video_prefetch._stop.set()
    with video_prefetch._lock:
        video_prefetch._queue.clear()
        video_prefetch._done.clear()
        video_prefetch._done_reason.clear()
        video_prefetch._epoch.clear()
        video_prefetch._running = None
        video_prefetch._running_kind = ""
    video_prefetch._stop.clear()


class TestPrefetchEnabled(unittest.TestCase):
    def test_pointatlas_prefixed_switch_disables_prefetch(self):
        with mock.patch.dict(os.environ, {
                "POINTATLAS_VIDEO_PREFETCH": "0", "VIDEO_PREFETCH": "1"}, clear=True):
            self.assertFalse(video_prefetch.enabled())

    def test_default_is_off_and_explicit_opt_in_still_works(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(video_prefetch.enabled())
        with mock.patch.dict(os.environ, {"VIDEO_PREFETCH": "1"}, clear=True):
            self.assertTrue(video_prefetch.enabled())


class VideoPrefetchTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.out = Path(self._tmp.name)
        self._out_patch = mock.patch.object(sched_mod, "OUTPUT_DIR", self.out)
        self._out_patch.start()
        _reset_prefetch()

    def tearDown(self):
        _reset_prefetch()
        self._out_patch.stop()
        self._tmp.cleanup()

    def _wait_idle(self, page_id: str, timeout: float = 5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if (video_prefetch.activity(page_id) is None
                    and video_prefetch.done_state(page_id) is not None):
                return
            time.sleep(0.01)
        self.fail(f"后台任务未在 {timeout}s 内结束：{page_id}")

    def _failed_video(self, page_id: str, attempts: int = 1):
        """可播文件 + 不合格质检记录：状态应为 failed/retryable。"""
        p = self.out / f"{page_id}_video.mp4"
        p.write_bytes(_VIDEO_BYTES)
        video_qa.save_verdict(self.out, page_id, {
            "ok": False, "attempts": attempts,
            "reason": "画面与原页差异过大，已改用轻动效"})
        with mock.patch.object(media_state, "playable", return_value=True):
            return media_state.video_state(page_id)

    def test_failed_qa_blocks_auto_retry_but_allows_explicit_post(self):
        st = self._failed_video("p1", attempts=1)
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["retryable"])

        fake = mock.AsyncMock(return_value={
            "degraded": True, "reason_code": "qa_failed", "retryable": True})
        with mock.patch.object(sched_mod.Scheduler, "page_video", fake), \
             mock.patch.object(retrieval.ContentCache, "get",
                               return_value=object()), \
             mock.patch.object(media_state, "playable", return_value=True):
            # 自动预取不得反复烧卡
            self.assertEqual(video_prefetch.submit("p1"), "failed")
            self.assertEqual(fake.call_count, 0)
            # 用户显式 POST 才允许下一次尝试
            self.assertEqual(
                video_prefetch.submit("p1", allow_retry=True), "queued")
            self._wait_idle("p1")

        self.assertEqual(fake.call_count, 1)

    def test_missing_page_content_is_retryable_not_unsupported(self):
        fake = mock.AsyncMock()
        with mock.patch.object(sched_mod.Scheduler, "page_video", fake), \
             mock.patch.object(retrieval.ContentCache, "get",
                               return_value=None):
            self.assertEqual(
                video_prefetch.submit("p9", allow_retry=True), "queued")
            self._wait_idle("p9")

        st = media_state.video_state("p9")
        self.assertEqual(st["state"], "failed", "缺档案是暂时失败，不是终态")
        self.assertTrue(st["retryable"])
        self.assertEqual(st["reason_code"], "page_cache_missing")
        fake.assert_not_called()

    def test_duplicate_submit_starts_only_one_task(self):
        gate = threading.Event()
        started = threading.Event()

        async def slow(_page_id):
            started.set()
            gate.wait(5)
            return {"degraded": True, "reason_code": "generation_failed",
                    "retryable": True}

        fake = mock.AsyncMock(side_effect=slow)
        try:
            with mock.patch.object(sched_mod.Scheduler, "page_video", fake), \
                 mock.patch.object(retrieval.ContentCache, "get",
                                   return_value=object()):
                self.assertEqual(
                    video_prefetch.submit("p2", allow_retry=True), "queued")
                self.assertTrue(started.wait(5), "任务未启动")
                self.assertEqual(
                    video_prefetch.submit("p2", allow_retry=True), "running")
                self.assertEqual(len(video_prefetch.pending()), 1,
                                 "同页并发提交不得产生第二个任务")
        finally:
            gate.set()
        self._wait_idle("p2", timeout=5)
        self.assertEqual(fake.call_count, 1)

    def test_verification_required_runs_check_not_render(self):
        pid = "p3"
        p = self.out / f"{pid}_video.mp4"
        p.write_bytes(_VIDEO_BYTES)
        # B01：只对“来源明确属于当前 revision、只缺发布凭证”的候选补检。
        content = retrieval.PageContent(page_id=pid, story="s",
                                        content_revision="revX")
        sig = media_state.file_sig(p)
        video_qa.save_verdict(self.out, pid, {
            "ok": True, "file_sig": sig, "attempts": 1, "revision": "revX"})
        gate = threading.Event()
        started = threading.Event()

        async def verify(_page_id, _content):
            started.set()
            gate.wait(5)
            video_qa.save_verdict(self.out, pid, {
                "ok": True, "file_sig": sig, "attempts": 1,
                "revision": "revX", "render_id": "rX"})
            media_state.mark_published(p, pid, qa_sig=sig,
                                       revision="revX", render_id="rX")
            return {"video_path": str(p), "qa_status": "passed", "cached": True}

        fake = mock.AsyncMock(side_effect=verify)
        try:
            with mock.patch.object(sched_mod.Scheduler,
                                   "_verify_existing_video", fake), \
                 mock.patch.object(retrieval.ContentCache, "get",
                                   return_value=content), \
                 mock.patch.object(media_state, "playable", return_value=True):
                with mock.patch("backend.agents.video_router."
                                "generate_page_video") as gen:
                    self.assertEqual(video_prefetch.submit(pid), "queued")
                    self.assertTrue(started.wait(5), "补检任务未启动")
                    self.assertEqual(video_prefetch.activity(pid), "verifying")
                    self.assertEqual(
                        media_state.video_state(pid)["state"], "verifying",
                        "补检运行中只能是 verifying")
                    gate.set()
                    self._wait_idle(pid)
                gen.assert_not_called()
        finally:
            gate.set()

        with mock.patch.object(media_state, "playable", return_value=True):
            self.assertEqual(media_state.video_state(pid)["state"], "ready")
        self.assertEqual(video_prefetch.done_state(pid), "ready",
                         "补检成功不能被 worker 自身的 running 状态误判为失败")

    def test_forget_discards_done_state(self):
        """F03：regen 后旧队列终态必须作废，不能挡住新内容。"""
        video_prefetch._done["p8"] = "failed"
        video_prefetch._done_reason["p8"] = "generation_failed"
        video_prefetch.forget("p8")
        self.assertIsNone(video_prefetch.done_state("p8"))
        self.assertEqual(video_prefetch.done_reason("p8"), "")

    def test_budget_write_failure_blocks_generation(self):
        """F09：预算写盘失败必须抛错，不能“打印后照常生成”。"""
        with mock.patch.object(media_state.os, "replace",
                               side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                media_state.reserve_video_attempt("p7", 3)
        self.assertEqual(media_state.load_video_attempts("p7"), 0)

    def test_worker_identity_cleared_on_idle_exit(self):
        """F10：空闲退出必须在锁内注销 worker 身份，否则入队任务没人消费。"""
        video_prefetch._queue.clear()
        video_prefetch._stop.clear()
        video_prefetch._worker = threading.current_thread()
        video_prefetch._loop()
        self.assertIsNone(video_prefetch._worker)

    def test_attempt_budget_persists_and_can_be_reset(self):
        self.assertEqual(media_state.reserve_video_attempt("p4", 3), 1)
        self.assertEqual(media_state.reserve_video_attempt("p4", 3), 2)
        # 新实例只读同一份磁盘记录：模拟服务重启后预算不归零
        self.assertEqual(media_state.load_video_attempts("p4"), 2)
        self.assertEqual(media_state.reserve_video_attempt("p4", 3), 3)
        self.assertIsNone(media_state.reserve_video_attempt("p4", 3))
        media_state.reset_video_attempts("p4")
        self.assertEqual(media_state.load_video_attempts("p4"), 0)

        # 旧数据只有 QA 记录里的 attempts：同样计入预算
        video_qa.save_verdict(self.out, "p5",
                              {"ok": False, "attempts": 3})
        self.assertIsNone(media_state.reserve_video_attempt("p5", 3))

    def test_wait_route_uses_queue_instead_of_second_generation(self):
        """wait=1 只等待队列里的同一个任务，不直接另起生成。"""
        from backend import main as backend_main

        snap = {
            "page_id": "p6", "state": "failed", "pending": False,
            "video_ready": False, "video_path": None, "video_url": None,
            "video_index": [], "qa_status": "failed", "retryable": True,
            "attempts": 1, "max_attempts": 3, "reason": "上次失败",
            "reason_code": "qa_failed", "audio_ready": False,
            "audio_path": None, "audio_url": None,
        }
        fake_submit = mock.Mock(return_value="queued")
        direct = mock.AsyncMock()
        with mock.patch.object(media_state, "media_snapshot",
                               return_value=snap), \
             mock.patch.object(video_prefetch, "submit", fake_submit), \
             mock.patch.object(video_prefetch, "activity",
                               return_value=None), \
             mock.patch.object(video_prefetch, "done_state",
                               return_value="failed"), \
             mock.patch.object(sched_mod.Scheduler, "page_video", direct):
            res = asyncio.run(backend_main.page_video("p6", wait=True))

        self.assertEqual(res["state"], "failed")
        fake_submit.assert_called_once_with(
            "p6", video_prefetch.PRIORITY_FOREGROUND, allow_retry=True)
        direct.assert_not_called()


if __name__ == "__main__":
    unittest.main()
