"""Max 试用额度、开关与状态。"""
from __future__ import annotations

import os
import unittest
from unittest import mock

from backend import max_trial


def _reset() -> None:
    max_trial._enabled = False
    max_trial._enabled_at = 0.0
    max_trial._videos_done = 0
    max_trial._video_busy = False


class TestMaxTrialState(unittest.TestCase):
    def setUp(self):
        _reset()
        self.env = mock.patch.dict(
            os.environ,
            {"MAX_API_KEY": "sk-test", "MAX_API_BASE": "https://x.test/"},
            clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        _reset()

    def test_default_off(self):
        self.assertFalse(max_trial.is_on())
        self.assertEqual(max_trial.video_left(), 1)

    def test_enable_without_key_reports_reason(self):
        with mock.patch.dict(os.environ, {"MAX_API_KEY": ""}, clear=False), \
                mock.patch.object(max_trial, "DEEPSEEK_API_KEY", ""):
            res = max_trial.set_enabled(True)
        self.assertFalse(res["enabled"])
        self.assertIn("MAX_API_KEY", res["reason"])

    def test_enable_and_quota_is_one_video(self):
        res = max_trial.set_enabled(True)
        self.assertTrue(res["enabled"])
        self.assertEqual(res["video_left"], 1)

        max_trial.begin_video()
        self.assertEqual(max_trial.video_left(), 0, "在生成中的那条也要占额度")
        max_trial.finish_video(True)
        self.assertEqual(max_trial.video_left(), 0)
        with self.assertRaises(max_trial.VideoQuotaExhausted):
            max_trial.begin_video()

    def test_failed_submit_does_not_burn_quota(self):
        max_trial.set_enabled(True)
        max_trial.begin_video()
        max_trial.finish_video(False)
        self.assertEqual(max_trial.video_left(), 1)
        max_trial.begin_video()          # 还能再来一次
        max_trial.finish_video(True)

    def test_seconds_capped_at_five(self):
        with mock.patch.dict(os.environ, {"MAX_VIDEO_SECONDS": "12"}, clear=False):
            self.assertEqual(max_trial.video_seconds(), 5)
        with mock.patch.dict(os.environ, {"MAX_VIDEO_SECONDS": "3"}, clear=False):
            self.assertEqual(max_trial.video_seconds(), 3)

    def test_status_never_leaks_key(self):
        max_trial.set_enabled(True)
        text = repr(max_trial.status())
        self.assertNotIn("sk-test", text)
        self.assertEqual(max_trial.status()["video_limit"], 1)


if __name__ == "__main__":
    unittest.main()
