"""R02：页面请求生命周期——任何完成顺序下只应用最新页面的结果。

用裸 App（跳过重型 __init__）和手动结果队列，不依赖 sleep/线程。
"""
import queue
import unittest
from pathlib import Path
from unittest import mock

from app import main as main_mod
from app import page


class _Backend:
    mode = "http"

    def process_page_full(self, path, book_id=""):
        return {"page_id": path, "content": {"objects": [], "story": path}}


class _Store:
    def __init__(self):
        self.items = {}
        self.puts = []

    def get(self, key):
        return self.items.get(key)

    def put(self, profile):
        self.items[profile.page_id] = profile
        self.puts.append(profile)


def _next_snap(app):
    app._snap_n += 1
    return f"snap{app._snap_n}.jpg"


def _bare_app():
    app = main_mod.App.__new__(main_mod.App)
    app._page_epoch = 0
    app._page_inflight = False
    app._page_next = None
    app._page_last_snapshot = None
    app._page_snapshot_version = -1
    app._page_pending = False
    app._prev_page_id = None
    app.page_id = ""
    app.objects = []
    app.story = ""
    app.open_question = ""
    app.story_audio = None
    app.book_session = "live:test"
    app._page_ready_once = False
    app._page_same_once = False
    app._results = queue.Queue()
    app._inflight = 0
    app.pending_since = None
    app.fail_t = 0.0
    app._page_retry_t = 0.0
    app.obs = None
    app.backend = _Backend()
    app.page_store = _Store()
    app.submitted = []
    app._snap_n = 0
    app.page_tracker = mock.Mock()
    app.page_tracker.snapshot.return_value = "img"
    app._capture_page_snapshot = lambda: _next_snap(app)
    app._submit = lambda kind, fn, *a, **kw: app.submitted.append(
        (kind, fn, a, app._page_epoch))
    return app


def _page_result(page_id, story=""):
    return {"page_id": page_id, "content": {"objects": [], "story": story}}


class TestPageRequestLifecycle(unittest.TestCase):
    def setUp(self):
        self._hash = mock.patch.object(
            main_mod.page, "hash_image_file", return_value=None)
        self._hash.start()

    def tearDown(self):
        self._hash.stop()

    def test_old_result_expired_and_latest_page_dispatched(self):
        app = _bare_app()
        app._request_page()
        self.assertTrue(app._page_inflight)
        self.assertEqual(app.submitted[0][2], ("snap1.jpg", "live:test"))
        self.assertEqual(app.submitted[0][3], 0)

        # 物理翻页到 C：先登记版本，再把 C 快照排进待处理
        app._note_page_change()
        app._request_page()
        self.assertEqual(app._page_epoch, 1)
        self.assertEqual(app._page_next, ("snap2.jpg", 1))

        # B（旧请求）完成：必须作废，但不能卡住执行槽
        app._results.put(("page", _page_result("B"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "")
        self.assertTrue(app._page_inflight)
        self.assertEqual(app.submitted[-1][2], ("snap2.jpg", "live:test"))
        self.assertEqual(app.submitted[-1][3], 1)

        # C 完成：应用
        app._results.put(("page", _page_result("C"), 1))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "C")
        self.assertFalse(app._page_inflight)
        self.assertFalse(app._page_pending)

    def test_degraded_page_does_not_become_interactive(self):
        app = _bare_app()
        app._request_page()
        bad = _page_result("D", story="降级故事")
        bad["degraded"] = True
        bad["content"]["objects"] = [{"name": "妇", "bbox": [0, 0, 1, 1]}]
        app._results.put(("page", bad, 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "")
        self.assertEqual(app.objects, [])
        self.assertFalse(app._page_ready_once)
        self.assertFalse(app._page_pending)
        self.assertEqual(app.page_store.puts, [])

        app._results.put(("page", _page_result("D", story="清晰故事"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "D")
        self.assertTrue(app._page_ready_once)

    def test_same_page_retry_does_not_turn_new_into_page_same(self):
        app = _bare_app()
        app._on_page(_page_result("N", story="新页"))
        self.assertFalse(app._page_same_once)
        app._page_ready_once = False
        app._page_same_once = False
        app._on_page(_page_result("N", story="新页"))
        self.assertFalse(app._page_same_once)
        app._page_ready_once = False
        app._apply_profile(page.PageProfile(page_id="N", story="新页"))
        self.assertFalse(app._page_same_once)
        self.assertTrue(app._page_ready_once)

    def test_only_latest_pending_snapshot_survives(self):
        app = _bare_app()
        app._request_page()                     # B: snap1
        app._note_page_change()
        app._request_page()                     # C: snap2（排队）
        app._note_page_change()
        app._request_page()                     # D: snap3（覆盖 C）
        self.assertEqual(app._page_next, ("snap3.jpg", 2))

        app._results.put(("page", _page_result("B"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.submitted[-1][2], ("snap3.jpg", "live:test"))
        self.assertEqual(app.submitted[-1][3], 2)

        app._results.put(("page", _page_result("D"), 2))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "D")

    def test_expired_exception_does_not_clear_accepted_page(self):
        app = _bare_app()
        app._request_page()                     # B
        app._note_page_change()
        app._request_page()                     # C 排队
        # B 异常先到：释放槽并派发 C
        app._results.put(("page", RuntimeError("old"), 0))
        app._drain_results(0.0)
        # C 正常完成
        app._results.put(("page", _page_result("C", "C-story"), 1))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "C")
        # 旧的 B 异常再次到达：不得清掉已接受的 C，也不得触发旧页 fallback
        app._results.put(("page", RuntimeError("old-again"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "C")
        self.assertEqual(app.story, "C-story")

    def test_cache_hit_applies_current_page_while_old_request_runs(self):
        app = _bare_app()
        app.page_store.items["H"] = page.PageProfile(
            page_id="C_cache", story="cached")
        app._request_page()                     # B
        app._note_page_change()
        app._request_page()                     # C 排队
        with mock.patch.object(main_mod.page, "hash_image_file",
                               return_value="H"):
            # B 过期 -> 派发 C -> 本地缓存命中，立即应用 C
            app._results.put(("page", _page_result("B"), 0))
            app._drain_results(0.0)
        self.assertEqual(app.page_id, "C_cache")
        self.assertFalse(app._page_inflight)
        self.assertFalse(app._page_pending)
        # 旧 B 再来也不能覆盖缓存页
        app._results.put(("page", _page_result("B"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "C_cache")

    def test_page_change_clears_old_page_id_and_content(self):
        app = _bare_app()
        app.page_id = "OLD"
        app.objects = [{"name": "x"}]
        app.story = "old story"
        app._note_page_change()
        self.assertEqual(app.page_id, "")
        self.assertEqual(app.objects, [])
        self.assertEqual(app.story, "")

    def test_a_to_b_to_a_stale_result_cannot_win(self):
        app = _bare_app()
        app._request_page()                     # A epoch 0
        app._results.put(("page", _page_result("A", "old-A"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.story, "old-A")

        app._note_page_change()                 # B epoch 1
        app._request_page()
        app._results.put(("page", _page_result("B", "B-story"), 1))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "B")

        app._note_page_change()                 # A epoch 2
        app._request_page()
        # 第一次 A 的旧结果（epoch 0）不得通过；第二次 A（epoch 2）有效
        app._results.put(("page", _page_result("A", "stale-A"), 0))
        app._results.put(("page", _page_result("A", "new-A"), 2))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "A")
        self.assertEqual(app.story, "new-A")

    def test_book_found_in_s0_starts_new_page_identity(self):
        """F02：S0 发现书 = 新会话，必须作废上一轮快照，不能复用 A 识别 B。"""
        from app import state
        app = _bare_app()
        app._read_since = None
        app._lesson_on = False
        app._page_last_snapshot = "A.jpg"
        app._page_snapshot_version = 0
        app._page_epoch = 0
        app._request_page = mock.Mock()
        tr = state.Transition(state.State.S0, state.State.S1, "book.found",
                              [state.Action("visual.corners")], 1.0)
        app._handle_actions([tr], 1.0)
        self.assertEqual(app._page_epoch, 1)
        self.assertIsNone(app._page_last_snapshot)
        self.assertEqual(app._page_snapshot_version, -1)
        app._request_page.assert_called_once()

    def test_book_found_does_not_reuse_snapshot_for_new_book(self):
        """F02 端到端（裸生命周期）：读 A → 回 S0 → 放 B，提交的必须是 B 快照。"""
        from app import state
        app = _bare_app()
        app._read_since = None
        app._lesson_on = False
        app._request_page()                     # A
        self.assertEqual(app.submitted[0][2], ("snap1.jpg", "live:test"))
        app._results.put(("page", _page_result("A"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "A")

        # S0 发现新书：登记新版本后重新拍照
        tr = state.Transition(state.State.S0, state.State.S1, "book.found",
                              [state.Action("visual.corners")], 2.0)
        app._handle_actions([tr], 2.0)
        # 新书 = 新会话：页请求必须带上新的 book_session（隔离上一本的前情/角色）
        book_call = app.submitted[-1][2]
        self.assertEqual(book_call[0], "snap2.jpg")
        self.assertTrue(book_call[1].startswith("live:"))
        self.assertNotEqual(book_call[1], "live:test")
        self.assertEqual(app.submitted[-1][3], 1)
        # A 的迟到结果（epoch 0）不得覆盖 B
        app._results.put(("page", _page_result("A", "stale-A"), 0))
        app._drain_results(0.0)
        self.assertEqual(app.page_id, "")


class TestSnapshotFreshness(unittest.TestCase):
    """B02：新会话只提交本会话观测到的帧，不拿 tracker 的旧 last_warped。"""

    def test_capture_prefers_current_observation(self):
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from app import main as main_mod

        app = _bare_app()
        import time as _time
        app._last_frame_t = _time.perf_counter()
        app._session_t0 = app._last_frame_t - 1.0
        fresh = np.ones((4, 4, 3), dtype=np.uint8)
        old = np.zeros((4, 4, 3), dtype=np.uint8)
        app.obs = SimpleNamespace(found=True, occluded=False, blurry=False,
                                  warped=fresh)
        app.page_tracker.snapshot = mock.Mock(return_value=old)
        app.page_tracker.last_warped_t = 5.0
        saved = {}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(main_mod, "CACHE", Path(d)), \
                mock.patch.object(main_mod.page, "save_image",
                                  side_effect=lambda img, p: saved.update(img=img)):
            path = main_mod.App._capture_page_snapshot(app)
        self.assertIsNotNone(path)
        self.assertIs(saved["img"], fresh, "首图必须来自当前观测，不是旧稳定帧")

    def test_capture_waits_instead_of_reusing_stale_frame(self):
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from app import main as main_mod

        app = _bare_app()
        import time as _time
        app._session_t0 = _time.perf_counter()
        app._last_frame_t = 0.0          # 当前帧已过期
        app.obs = SimpleNamespace(found=True, occluded=False, blurry=False,
                                  warped=np.ones((4, 4, 3), dtype=np.uint8))
        app.page_tracker.snapshot = mock.Mock(
            return_value=np.zeros((4, 4, 3), dtype=np.uint8))
        app.page_tracker.last_warped_t = 5.0
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(main_mod, "CACHE", Path(d)):
            self.assertIsNone(
                main_mod.App._capture_page_snapshot(app))


class TestBackendClientPathContract(unittest.TestCase):
    """F01：快照返回 str，HTTP 客户端边界必须接受 str 与 Path。"""

    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class _Http:
        def __init__(self):
            self.posts = []

        def post(self, url, **kw):
            self.posts.append(kw)
            return TestBackendClientPathContract._Resp(
                {"page_id": "pA", "content": {}})

        def get(self, url, **kw):
            return TestBackendClientPathContract._Resp(
                {"audio_ready": True, "audio_path": None})

    def _client(self):
        from app.backend_client import BackendClient
        c = BackendClient.__new__(BackendClient)
        c.mode = "http"
        c._httpx = self._Http()
        return c

    def test_str_path_uploads_with_correct_filename(self):
        import tempfile
        c = self._client()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page_A.jpg"
            p.write_bytes(b"jpg")
            res = c.process_page_full(str(p))
        self.assertEqual(res["page_id"], "pA")
        name, fh, mime = c._httpx.posts[0]["files"]["image"]
        self.assertEqual(name, "page_A.jpg")
        self.assertEqual(mime, "image/jpeg")

    def test_path_path_still_works(self):
        import tempfile
        c = self._client()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page_B.jpg"
            p.write_bytes(b"jpg")
            c.process_page_full(p)
        name = c._httpx.posts[0]["files"]["image"][0]
        self.assertEqual(name, "page_B.jpg")


if __name__ == "__main__":
    unittest.main()
