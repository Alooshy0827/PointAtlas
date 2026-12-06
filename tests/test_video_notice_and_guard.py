"""AI 视频端点标注 / 同页生成互斥 / 回放脱敏 的回归测试。

这些是为 2026-11-13 下午修复补的细粒度契约，确保：
1. 视频端点（/api/page/{id}/video 与 /api/scene）都返回 AI 生成标注；
2. 同一 page_id 不允许并发各跑一遍生成、互相覆盖 {pid}_video.mp4；
3. 全链路回放落盘报告里儿童 ASR 原文（query）被脱敏。
"""
import asyncio
import unittest

from backend.scheduler import Scheduler, AI_NOTICE, _PAGE_VIDEO_INFLIGHT, _video_degraded
from tools import full_chain_replay as fcr


class TestVideoAiNotice(unittest.TestCase):
    def test_degraded_includes_ai_notice(self):
        d = _video_degraded("p1", "测试原因")
        self.assertIn("ai_notice", d)
        self.assertEqual(d["ai_notice"], AI_NOTICE)

    def test_in_progress_guard_returns_notice(self):
        # 模拟“同页正在生成”，page_video 应直接返回 in_progress，不触发生成
        pid = "guard_test_page"
        _PAGE_VIDEO_INFLIGHT.add(pid)
        try:
            res = asyncio.run(_call_page_video(pid))
        finally:
            _PAGE_VIDEO_INFLIGHT.discard(pid)
        self.assertTrue(res.get("in_progress"))
        self.assertIn("ai_notice", res)
        self.assertEqual(res["ai_notice"], AI_NOTICE)
        self.assertIsNone(res.get("video_path"))


async def _call_page_video(pid):
    s = Scheduler()
    return await s.page_video(pid)


class TestFullChainReplayRedaction(unittest.TestCase):
    def test_query_is_redacted_in_brief(self):
        body = {"page_id": "x", "query": "孩子说出的一句隐私语音原文",
                "answer": "这是公开答案"}
        out = fcr.brief(body)
        self.assertIn("[已脱敏", out)
        self.assertNotIn("孩子说出的一句隐私语音原文", out)
        # 非隐私字段不受影响
        self.assertIn("这是公开答案", out)


if __name__ == "__main__":
    unittest.main()
