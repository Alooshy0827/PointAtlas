"""E01：能力层失败 / VLM 降级都不得把空页档案标成「已就绪」。

主循环在 S1/S2 每秒重试 _request_page()，成功后由 _on_page() 重新置位，
因此不上报 page_ready 不会僵死，却能避免空页触发 page.new / 讲空故事。
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from app import main as main_mod
from app import page


def _stub() -> SimpleNamespace:
    return SimpleNamespace(
        _page_pending=True, _prev_page_id=None, _page_epoch=0,
        page_id="OLD", objects=[{"name": "旧锚点"}], story="旧故事",
        open_question="旧问题", story_audio="old.wav",
        _page_ready_once=True, _page_same_once=True,
        page_store=page.PageStore(),
        _voice_hint=lambda *a, **k: None,
    )


class TestFallbackPage(unittest.TestCase):
    def test_fallback_clears_content_without_marking_ready(self):
        stub = _stub()
        main_mod.App._fallback_page(stub)
        self.assertFalse(stub._page_ready_once)
        self.assertFalse(stub._page_pending)
        self.assertEqual(stub.page_id, "")
        self.assertEqual(stub.objects, [])
        self.assertEqual(stub.story, "")
        self.assertEqual(stub.open_question, "")
        self.assertIsNone(stub.story_audio)
        self.assertFalse(stub._page_same_once)

    def test_degraded_and_fallback_share_one_gate(self):
        degraded = _stub()
        failed = _stub()
        main_mod.App._on_page(degraded, {
            "page_id": "p1", "degraded": True,
            "content": {"objects": [{"name": "错锚点"}], "story": "降级故事"},
        })
        main_mod.App._fallback_page(failed)
        self.assertEqual(degraded._page_ready_once, failed._page_ready_once)
        self.assertEqual(degraded.objects, failed.objects)
        self.assertEqual(degraded.page_id, failed.page_id)
        self.assertEqual(degraded.story, failed.story)

    def test_retry_success_restores_ready(self):
        stub = _stub()
        main_mod.App._fallback_page(stub)
        self.assertFalse(stub._page_ready_once)
        main_mod.App._on_page(stub, {
            "page_id": "new", "content": {"objects": [], "story": "新故事"},
        })
        self.assertTrue(stub._page_ready_once)
        self.assertEqual(stub.story, "新故事")


if __name__ == "__main__":
    unittest.main()
