"""视频路由：MiniMax 工作流结构、降级顺序、云未配置报错、云下载原子性。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import video_cloud, video_comfy, video_router


class TestMiniMaxWorkflow(unittest.TestCase):
    def test_structure(self):
        wf = video_comfy.build_minimax_workflow("page.jpg", "小女孩在草地上", seed=42)
        self.assertEqual(wf["7"]["class_type"], "MiniMaxH3ReferenceToVideo")
        # Autogrow 输入在 API 格式里是 "父节点.子名"，不是 UI 里的 ref_image_1
        self.assertEqual(wf["7"]["inputs"]["ref_images.ref_image_0"], ["1", 0])
        self.assertNotIn("ref_image_1", wf["7"]["inputs"])
        self.assertEqual(wf["12"]["inputs"]["latent_image"], ["7", 1])
        self.assertEqual(wf["2"]["inputs"]["unet_name"], video_comfy.MM_UNET)
        self.assertEqual(wf["10"]["inputs"]["noise_seed"], 42)
        # 分辨率必须 16 对齐
        self.assertEqual(wf["7"]["inputs"]["width"] % 16, 0)
        self.assertEqual(wf["7"]["inputs"]["height"] % 16, 0)

    def test_length_on_grid(self):
        # 节点 length 步长 17、最小 5：任意输入都要落到 5 + 17k
        for asked in (5, 8, 22, 100, 124, 500, 9999):
            wf = video_comfy.build_minimax_workflow("p.jpg", "p", length=asked)
            ln = wf["7"]["inputs"]["length"]
            self.assertEqual((ln - 5) % 17, 0, (asked, ln))
            self.assertGreaterEqual(ln, 5)
            self.assertLessEqual(ln, 3600)

    def test_registry(self):
        self.assertIn("wan", video_comfy.COMFY_MODELS)
        self.assertIn("minimax", video_comfy.COMFY_MODELS)


class TestRouteOrder(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(video_router._route_order(), ["local", "cloud"])
        with mock.patch.dict(os.environ, {"VIDEO_ROUTE": "cloud"}, clear=True):
            self.assertEqual(video_router._route_order(), ["cloud", "local"])
        with mock.patch.dict(os.environ, {"VIDEO_ROUTE": "local"}, clear=True):
            self.assertEqual(video_router._route_order(), ["local", "cloud"])

    def test_legacy_kenburns_route_is_ignored(self):
        """旧配置 VIDEO_ROUTE=kenburns 不再生成运镜视频，按 local → cloud 处理。"""
        with mock.patch.dict(os.environ, {"VIDEO_ROUTE": "kenburns"}, clear=True):
            self.assertEqual(video_router._route_order(), ["local", "cloud"])


class TestFallback(unittest.TestCase):
    def test_all_routes_unavailable_raises(self):
        """两路都不可用时不生成视频，调用方只保留 TTS 音频。"""
        with mock.patch.dict(os.environ, {"VIDEO_CLOUD_PROVIDER": "none",
                                          "VIDEO_COMFY_AUTOSTART": "0"},
                             clear=False):
            with self.assertRaises(RuntimeError) as ctx:
                video_router.generate_page_video(
                    Path("x.jpg"), "p", None, Path("out.mp4"))
        self.assertIn("只保留 TTS 音频", str(ctx.exception))

    def test_cloud_not_configured(self):
        with mock.patch.dict(os.environ, {"VIDEO_CLOUD_PROVIDER": "none"}, clear=False):
            self.assertFalse(video_cloud.cloud_status()["configured"])
            with self.assertRaises(video_cloud.CloudNotConfigured):
                video_cloud.generate_cloud_video("x.jpg", "p")


class _FakeResp:
    def __init__(self, chunks, fail=False):
        self._chunks = chunks
        self._fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_bytes(self):
        for chunk in self._chunks:
            yield chunk
        if self._fail:
            raise RuntimeError("connection reset")


class TestCloudDownload(unittest.TestCase):
    def test_success_commits_file_without_leftover_part(self):
        dest = Path(tempfile.mkdtemp()) / "v.mp4"
        with mock.patch.object(video_cloud.httpx, "stream",
                               return_value=_FakeResp([b"abc", b"def"])):
            out = video_cloud._download("http://x/v.mp4", dest)
        self.assertEqual(out.read_bytes(), b"abcdef")
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_interrupted_download_leaves_no_partial_mp4(self):
        """断网/超时时不能留下半截 mp4：目标文件保持原样（或不存在）。"""
        dest = Path(tempfile.mkdtemp()) / "v.mp4"
        with mock.patch.object(video_cloud.httpx, "stream",
                               return_value=_FakeResp([b"half"], fail=True)):
            with self.assertRaises(RuntimeError):
                video_cloud._download("http://x/v.mp4", dest)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_empty_body_is_rejected(self):
        dest = Path(tempfile.mkdtemp()) / "v.mp4"
        with mock.patch.object(video_cloud.httpx, "stream",
                               return_value=_FakeResp([])):
            with self.assertRaises(RuntimeError):
                video_cloud._download("http://x/v.mp4", dest)
        self.assertFalse(dest.exists())


class TestComfyDownload(unittest.TestCase):
    """ComfyUI 产物同样不能留半截文件（_find_video 只看 exists）。"""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.td, ignore_errors=True))
        self._patch = mock.patch.object(video_comfy, "COMFYUI_OUTPUT", self.td / "comfy_out")
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_local_file_copy(self):
        local = self.td / "comfy_out" / "a.mp4"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"vid")
        dest = self.td / "out" / "a.mp4"
        out = video_comfy._download_video({"filename": "a.mp4"}, dest)
        self.assertEqual(out.read_bytes(), b"vid")
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_http_empty_content_rejected(self):
        class _R:
            content = b""

            def raise_for_status(self):
                pass

        dest = self.td / "out" / "b.mp4"
        with mock.patch.object(video_comfy.httpx, "get", return_value=_R()):
            with self.assertRaises(RuntimeError):
                video_comfy._download_video({"filename": "b.mp4"}, dest)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_http_error_leaves_nothing(self):
        dest = self.td / "out" / "c.mp4"
        with mock.patch.object(video_comfy.httpx, "get",
                               side_effect=RuntimeError("conn")):
            with self.assertRaises(RuntimeError):
                video_comfy._download_video({"filename": "c.mp4"}, dest)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name(dest.name + ".part").exists())


if __name__ == "__main__":
    unittest.main()
