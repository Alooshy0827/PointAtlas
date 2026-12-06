"""异步结果世代校验：换页后旧页的 touch/qa/page/scene 结果必须作废。"""
import queue
import unittest

from app import main as main_mod


def _bare_app(epoch: int):
    """跳过重型 __init__，只装 _drain_results 走 touch/page 分支所需的属性。"""
    app = main_mod.App.__new__(main_mod.App)
    app._results = queue.Queue()
    app._inflight = 0
    app.pending_since = None
    app._page_epoch = epoch
    app.page_id = "CURRENT"
    # R02 页面请求生命周期字段：过期结果释放执行槽时会用到。
    app._page_inflight = False
    app._page_next = None
    app._page_last_snapshot = None
    app._page_snapshot_version = -1
    app._page_pending = False
    app.answer_audio = None
    app.answer_text = ""
    app._answer_received = False
    app._answer_started = False
    app._answer_no_audio_t = None
    return app


class TestAsyncEpoch(unittest.TestCase):
    def test_stale_touch_discarded(self):
        app = _bare_app(epoch=5)
        app._results.put(("touch", {"description": "旧页答案", "audio_path": None}, 4))
        app._drain_results(0.0)
        self.assertEqual(app.answer_text, "")
        self.assertFalse(app._answer_received)

    def test_current_touch_accepted(self):
        app = _bare_app(epoch=5)
        app._results.put(("touch", {"description": "新页答案", "audio_path": None}, 5))
        app._drain_results(0.0)
        self.assertEqual(app.answer_text, "新页答案")
        self.assertTrue(app._answer_received)

    def test_stale_page_does_not_overwrite_page_id(self):
        app = _bare_app(epoch=5)
        app._results.put(("page", {"page_id": "OLD", "content": {}}, 4))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "CURRENT")

    def test_stale_qa_exception_does_not_clobber_answer(self):
        app = _bare_app(epoch=5)
        app.answer_audio = "keep.wav"
        app._results.put(("qa", RuntimeError("旧页问答失败"), 4))
        app._drain_results(0.0)
        self.assertEqual(app.answer_audio, "keep.wav")


if __name__ == "__main__":
    unittest.main()