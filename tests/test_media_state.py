"""R04：媒体状态单一判定——只有对应本次合格成品的状态才是 ready。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import media_state, scheduler
from backend.agents import video_qa


class _OneFrameCap:
    def __init__(self, opened=True):
        self._opened = opened
        self._read = False

    def isOpened(self):
        return self._opened

    def get(self, prop):
        return 12

    def read(self):
        if self._read:
            return False, None
        self._read = True
        return True, object()

    def release(self):
        pass


class TestMediaState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self._patch = mock.patch.object(scheduler, "OUTPUT_DIR", self.out)
        self._patch.start()
        # 当前内容版本隔离：媒体状态测试不应读到其它测试留下的同名页缓存。
        self._cache = mock.patch.object(scheduler.cache, "get",
                                        return_value=None)
        self._cache.start()
        self._cap = mock.patch("cv2.VideoCapture",
                               return_value=_OneFrameCap())
        self._cap.start()
        self.video = self.out / "p1_video.mp4"
        self.video.write_bytes(b"x" * 4096)
        self.sig = media_state.file_sig(self.video)

    def tearDown(self):
        self._cap.stop()
        self._cache.stop()
        self._patch.stop()
        self.tmp.cleanup()

    def _verdict(self, publish=True, **kw):
        data = {"ok": True, "file_sig": self.sig, "attempts": 1,
                "revision": "rev-test", "render_id": "r1"}
        data.update(kw)
        video_qa.save_verdict(self.out, "p1", data)
        if publish and data.get("ok") and not data.get("skipped"):
            # F05/B01：ready 必须同时有绑定当前文件摘要与内容版本的发布记录。
            media_state.mark_published(
                self.video, "p1", qa_sig=data.get("file_sig"),
                revision=data.get("revision", ""),
                render_id=data.get("render_id", ""))

    def test_playable_without_qa_is_verification_required(self):
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["qa_status"], "missing")
        # 内部状态保留候选文件用于补检，但对外快照绝不能给 video_path/url
        snap = media_state.media_snapshot("p1")
        self.assertFalse(snap["video_ready"])
        self.assertIsNone(snap["video_path"])
        self.assertIsNone(snap["video_url"])

    def test_qa_failed_is_retryable_until_budget(self):
        self._verdict(ok=False, attempts=1)
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["retryable"])

    def test_qa_failed_exhausted_is_unsupported(self):
        self._verdict(ok=False, attempts=3)
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "unsupported")
        self.assertFalse(st["retryable"])

    def test_qa_skipped_is_not_passed(self):
        self._verdict(skipped=True)
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["qa_status"], "skipped")

    def test_stale_qa_record_is_not_ready(self):
        self._verdict(file_sig="old-file")
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["qa_status"], "stale")

    def test_matching_qa_is_ready(self):
        self._verdict()
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "ready")
        self.assertEqual(st["qa_status"], "passed")
        self.assertEqual(Path(st["path"]).name, "p1_video.mp4")

    def test_qa_disabled_is_ready_but_marked_disabled(self):
        self._verdict(qa_status="disabled")
        with mock.patch.object(video_qa, "enabled", return_value=False):
            st = media_state.video_state("p1")
        self.assertEqual(st["state"], "ready")
        self.assertEqual(st["qa_status"], "disabled")

    def test_disabled_record_needs_recheck_when_qa_reenabled(self):
        self._verdict(qa_status="disabled")
        with mock.patch.object(video_qa, "enabled", return_value=True):
            st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["qa_status"], "disabled")

    def test_qa_without_publish_record_is_not_ready(self):
        """B01：有同版本合格 QA、但缺发布记录 → 可补检，不能直接 ready。"""
        self._verdict(publish=False)
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["reason_code"], "verification_required")

    def test_unpublished_legacy_video_is_not_public(self):
        self.assertFalse(media_state.is_published_video(self.video))
        media_state.mark_published(self.video, "p1", qa_sig=self.sig)
        self.assertTrue(media_state.is_published_video(self.video))

    def test_staging_and_rejected_are_never_published(self):
        for sub in (media_state.STAGING, media_state.REJECTED):
            p = self.out / sub / "p1_video.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * 4096)
            self.assertFalse(media_state.is_published_video(p))

    def test_done_failed_with_exhausted_budget_is_unsupported(self):
        """F09：内存旧 failed 不能覆盖已耗尽的持久预算。"""
        from backend.agents import video_prefetch
        for _ in range(3):
            media_state.reserve_video_attempt("p9", 3)
        video_prefetch._done["p9"] = "failed"
        video_prefetch._done_reason["p9"] = "generation_failed"
        try:
            st = media_state.video_state("p9")
        finally:
            video_prefetch._done.pop("p9", None)
            video_prefetch._done_reason.pop("p9", None)
        self.assertEqual(st["state"], "unsupported")
        self.assertFalse(st["retryable"])
        self.assertEqual(st["reason_code"], "budget_exhausted")

    def test_restart_with_exhausted_budget_is_unsupported(self):
        """F09：重启后没有内存终态，预算耗尽仍是明确终态而不是 idle。"""
        for _ in range(3):
            media_state.reserve_video_attempt("p10", 3)
        st = media_state.video_state("p10")
        self.assertEqual(st["state"], "unsupported")
        self.assertFalse(st["retryable"])

    def test_qa_file_is_content_bound(self):
        self._verdict()
        # 替换成另一条同长度但内容不同的视频：旧判定不得继续 ready
        self.video.write_bytes(b"y" * 4096)
        st = media_state.video_state("p1")
        self.assertEqual(st["state"], "verification_required")
        self.assertEqual(st["qa_status"], "stale")


if __name__ == "__main__":
    unittest.main()
