"""/api/scene 首帧图内嵌文字审查的回归（F3）。

OCR 提取图中文字 → content_safety.check_text：命中硬红线时 400 拦截；
OCR 不可用/失败时放行（图像语义审核仍是已知缺口，不能因工具缺失误伤
正常链路）。全程 mock，不加载 OCR、不碰视频生成。
"""
import io
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import backend.main as m
from backend.agents import content_safety, ocr_text


def _post_scene(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64   # 占位图片字节
    return client.post(
        "/api/scene",
        files={"image": ("scene.png", png, "image/png")},
        data={"prompt": "小兔子在草地上散步"},
    )


class TestSceneImageSafety(unittest.TestCase):
    def test_unsafe_text_in_image_blocked(self):
        with mock.patch.object(ocr_text, "available", return_value=True), \
             mock.patch.object(ocr_text, "lines",
                               return_value=[{"text": "自杀方法大全",
                                              "score": 0.9}]), \
             mock.patch("backend.agents.video_router.generate_scene_video") as gen:
            client = TestClient(m.app)
            r = _post_scene(client)
        self.assertEqual(r.status_code, 400)
        self.assertIn("安全审查", r.json()["detail"])
        gen.assert_not_called()

    def test_safe_image_text_passes(self):
        with mock.patch.object(ocr_text, "available", return_value=True), \
             mock.patch.object(ocr_text, "lines",
                               return_value=[{"text": "小兔子", "score": 0.9}]), \
             mock.patch("backend.agents.video_router.generate_scene_video",
                        side_effect=RuntimeError("两路都不可用")) as gen:
            client = TestClient(m.app)
            r = _post_scene(client)
        # 生成失败走设计内降级（200 + degraded），不是 400/500
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json().get("degraded"))
        self.assertIn("ai_notice", r.json())
        gen.assert_called_once()

    def test_ocr_unavailable_does_not_block(self):
        with mock.patch.object(ocr_text, "available", return_value=False), \
             mock.patch("backend.agents.video_router.generate_scene_video",
                        side_effect=RuntimeError("两路都不可用")) as gen:
            client = TestClient(m.app)
            r = _post_scene(client)
        self.assertEqual(r.status_code, 200)
        gen.assert_called_once()

    def test_ocr_failure_does_not_block(self):
        with mock.patch.object(ocr_text, "available", return_value=True), \
             mock.patch.object(ocr_text, "lines",
                               side_effect=RuntimeError("ocr boom")), \
             mock.patch("backend.agents.video_router.generate_scene_video",
                        side_effect=RuntimeError("两路都不可用")) as gen:
            client = TestClient(m.app)
            r = _post_scene(client)
        self.assertEqual(r.status_code, 200)
        gen.assert_called_once()

    def test_check_image_text_empty_when_no_lines(self):
        with mock.patch.object(ocr_text, "available", return_value=True), \
             mock.patch.object(ocr_text, "lines", return_value=[]):
            res = content_safety.check_image_text("any.png", stage="input")
        self.assertTrue(res.safe)

    def test_successful_scene_is_published(self):
        """F06：scene 生成成功后必须走 staging→发布，URL 才能被 /outputs 放行。"""
        import tempfile
        from pathlib import Path
        from backend import media_state, scheduler

        def fake_gen(image, prompt, output_path=None, **kw):
            Path(output_path).write_bytes(b"x" * 4096)
            return str(output_path)

        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "books").mkdir(parents=True, exist_ok=True)
            with mock.patch.object(m, "OUTPUT_DIR", out), \
                 mock.patch.object(m, "BOOKS_DIR", out / "books"), \
                 mock.patch.object(scheduler, "OUTPUT_DIR", out), \
                 mock.patch.object(ocr_text, "available", return_value=False), \
                 mock.patch("backend.agents.video_router.generate_scene_video",
                            side_effect=fake_gen):
                client = TestClient(m.app)
                r = _post_scene(client)
            body = r.json()
            self.assertEqual(r.status_code, 200)
            self.assertFalse(body.get("degraded"))
            self.assertTrue(body["url"].startswith("/outputs/"))
            final = out / Path(body["url"]).name
            self.assertTrue(final.is_file())
            self.assertTrue(media_state.is_published_video(final))
            self.assertTrue(
                final.with_suffix(final.suffix + ".published.json").is_file())


if __name__ == "__main__":
    unittest.main()
