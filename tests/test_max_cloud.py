"""Max 试用模式的云端调用：wan2.6 请求参数/额度，dpsk VLM 优先与回退。"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from backend import max_trial
from backend.agents import video_cloud, vlm_story


def _reset() -> None:
    max_trial._enabled = False
    max_trial._enabled_at = 0.0
    max_trial._videos_done = 0
    max_trial._video_busy = False


class _Resp:
    def __init__(self, data: dict, status: int = 200):
        self._data = data
        self.status_code = status
        self.text = repr(data)

    def json(self):
        return self._data


class TestMaxVideoPayload(unittest.TestCase):
    def test_seconds_capped_and_flags_off(self):
        with mock.patch.dict(os.environ, {"MAX_VIDEO_SECONDS": "15",
                                          "MAX_VIDEO_RESOLUTION": "1080p",
                                          "MAX_VIDEO_MODEL": "wan2.6-i2v-flash"},
                             clear=False):
            payload = video_cloud._max_payload(
                "小兔子抬头", "data:image/jpeg;base64,AAA", negative="手")
        self.assertEqual(payload["model"], "wan2.6-i2v-flash")
        self.assertEqual(payload["parameters"]["duration"], 5)
        self.assertEqual(payload["parameters"]["resolution"], "1080P")
        self.assertFalse(payload["parameters"]["prompt_extend"])
        self.assertFalse(payload["parameters"]["watermark"])
        self.assertEqual(payload["parameters"]["negative_prompt"], "手")
        self.assertEqual(payload["input"]["img_url"], "data:image/jpeg;base64,AAA")


class TestMaxVideoGenerate(unittest.TestCase):
    def setUp(self):
        _reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.img = Path(self.tmp.name) / "p.jpg"
        self.img.write_bytes(b"fake-jpeg")
        self.dest = Path(self.tmp.name) / "out.mp4"
        self.env = mock.patch.dict(
            os.environ, {"MAX_API_KEY": "sk-test",
                         "MAX_API_BASE": "https://x.test",
                         "MAX_VIDEO_MODEL": "wan2.6-i2v-flash"},
            clear=False)
        self.env.start()
        max_trial.set_enabled(True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        _reset()

    def test_submit_url_params_and_quota(self):
        post = mock.Mock(return_value=_Resp({"output": {"task_id": "t1"}}))
        with mock.patch.object(video_cloud.httpx, "post", post), \
                mock.patch.object(video_cloud, "_poll", return_value=self.dest):
            out = video_cloud._generate_max(self.img, "p", self.dest,
                                            timeout=10, interval=1)
        self.assertEqual(Path(out), self.dest)
        url = post.call_args.args[0]
        self.assertEqual(url, "https://x.test/api/v1/services/aigc/"
                              "video-generation/video-synthesis")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["parameters"]["duration"], 5)
        self.assertEqual(max_trial.video_left(), 0, "提交成功必须扣掉唯一额度")

    def test_rejected_submit_does_not_burn_quota(self):
        post = mock.Mock(return_value=_Resp({"message": "bad"}, status=400))
        with mock.patch.object(video_cloud.httpx, "post", post):
            with self.assertRaises(RuntimeError):
                video_cloud._generate_max(self.img, "p", self.dest,
                                          timeout=10, interval=1)
        self.assertEqual(max_trial.video_left(), 1)

    def test_second_video_blocked_before_http(self):
        post = mock.Mock(return_value=_Resp({"output": {"task_id": "t1"}}))
        with mock.patch.object(video_cloud.httpx, "post", post), \
                mock.patch.object(video_cloud, "_poll", return_value=self.dest):
            video_cloud._generate_max(self.img, "p", self.dest,
                                      timeout=10, interval=1)
        post.reset_mock()
        with self.assertRaises(max_trial.VideoQuotaExhausted):
            video_cloud._generate_max(self.img, "p", self.dest,
                                      timeout=10, interval=1)
        post.assert_not_called()

    def test_cloud_status_reports_max(self):
        st = video_cloud.cloud_status()
        self.assertEqual(st["provider"], "max")
        self.assertTrue(st["configured"])


class TestMaxVlmRouting(unittest.TestCase):
    def setUp(self):
        _reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.img = Path(self.tmp.name) / "page.jpg"
        Image.new("RGB", (64, 96), (240, 240, 230)).save(self.img)
        self.env = mock.patch.dict(
            os.environ, {"MAX_API_KEY": "sk-test",
                         "MAX_API_BASE": "https://x.test"}, clear=False)
        self.env.start()
        max_trial.set_enabled(True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        _reset()

    def test_cloud_first_when_max_on(self):
        async def cloud(b64, system=None):
            return {"scene": "草地", "characters": [{"name": "小兔子", "desc": "白兔"}],
                    "objects": [], "action": "吃胡萝卜", "emotion": "开心"}

        async def local(*a, **k):
            raise AssertionError("Max 模式下不应先走本地 VLM")

        with mock.patch.object(vlm_story, "_call_max_vlm", cloud), \
                mock.patch.object(vlm_story, "_call_ollama_vlm", local):
            data = asyncio.run(vlm_story.vlm_understand_page(self.img))
        self.assertEqual(data["vision_model_route"], "max_cloud")
        self.assertEqual(data["characters"][0]["name"], "小兔子")

    def test_cloud_failure_falls_back_to_local(self):
        async def cloud(b64, system=None):
            raise RuntimeError("network down")

        async def local(b64, system=None, model=None):
            return {"scene": "草地", "characters": [{"name": "小兔子", "desc": "白兔"}],
                    "objects": [], "action": "吃胡萝卜", "emotion": "开心"}

        with mock.patch.object(vlm_story, "_call_max_vlm", cloud), \
                mock.patch.object(vlm_story, "_call_ollama_vlm", local):
            data = asyncio.run(vlm_story.vlm_understand_page(self.img))
        self.assertIn("local", data["vision_model_route"])
        self.assertEqual(data["characters"][0]["name"], "小兔子")


if __name__ == "__main__":
    unittest.main()
