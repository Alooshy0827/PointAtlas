"""R04：HTTP 状态与直链都必须服从统一的媒体发布状态。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import media_state, scheduler
from backend.agents import video_qa
from backend.main import app


class _OneFrameCap:
    def __init__(self):
        self._read = False

    def isOpened(self):
        return True

    def get(self, prop):
        return 12

    def read(self):
        if self._read:
            return False, None
        self._read = True
        return True, object()

    def release(self):
        pass


class TestVideoPublication(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        self.client = TestClient(app)
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self._out = mock.patch.object(scheduler, "OUTPUT_DIR", self.out)
        self._out.start()
        self._cap = mock.patch(
            "cv2.VideoCapture", side_effect=lambda *a, **k: _OneFrameCap())
        self._cap.start()
        self.video = self.out / "p1_video.mp4"
        self.video.write_bytes(b"x" * 4096)
        self.sig = media_state.file_sig(self.video)

    def tearDown(self):
        self._cap.stop()
        self._out.stop()
        self.tmp.cleanup()

    def test_unverified_video_not_ready_in_both_status_apis(self):
        r1 = self.client.get("/api/status/p1").json()
        r2 = self.client.get("/api/page/p1/video/status").json()
        self.assertFalse(r1["video_ready"])
        self.assertIsNone(r1["video_path"])
        self.assertEqual(r1["video_state"], "verification_required")
        self.assertEqual(r2["state"], "verification_required")
        self.assertNotIn("url", r2)

    def test_published_verified_video_is_ready(self):
        video_qa.save_verdict(
            self.out, "p1", {"ok": True, "file_sig": self.sig, "attempts": 1,
                             "revision": "rev-test", "render_id": "r-test"})
        media_state.mark_published(self.video, "p1", qa_sig=self.sig,
                                   revision="rev-test", render_id="r-test")
        r1 = self.client.get("/api/status/p1").json()
        r2 = self.client.get("/api/page/p1/video/status").json()
        self.assertTrue(r1["video_ready"])
        self.assertTrue(r1["video_path"].endswith("p1_video.mp4"))
        self.assertEqual(r2["state"], "ready")
        self.assertEqual(r2["url"], "/outputs/p1_video.mp4")

    def test_failed_verdict_is_not_ready(self):
        video_qa.save_verdict(
            self.out, "p1",
            {"ok": False, "file_sig": self.sig, "attempts": 1,
             "reason": "角色被重画"})
        r1 = self.client.get("/api/status/p1").json()
        self.assertFalse(r1["video_ready"])
        self.assertIsNone(r1["video_path"])
        self.assertIn(r1["video_state"], ("failed", "unsupported"))

    def test_unpublished_video_direct_url_is_denied(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.main import _SafeOutputs
        sub = FastAPI()
        sub.mount("/outputs", _SafeOutputs(directory=str(self.out)))
        client = TestClient(sub)
        self.assertEqual(
            client.get("/outputs/p1_video.mp4").status_code, 404)
        # 发布后才允许直链
        video_qa.save_verdict(
            self.out, "p1", {"ok": True, "file_sig": self.sig, "attempts": 1})
        media_state.mark_published(self.video, "p1", qa_sig=self.sig)
        r = client.get("/outputs/p1_video.mp4")
        self.assertIn(r.status_code, (200, 206))

    def test_staging_and_rejected_direct_url_is_denied(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.main import _SafeOutputs
        sub = FastAPI()
        sub.mount("/outputs", _SafeOutputs(directory=str(self.out)))
        client = TestClient(sub)
        for name in (media_state.STAGING, media_state.REJECTED):
            p = self.out / name / "p1_video.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * 4096)
            self.assertEqual(
                client.get(f"/outputs/{name}/p1_video.mp4").status_code, 404)


if __name__ == "__main__":
    unittest.main()
