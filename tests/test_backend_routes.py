"""能力层路由必须存在（不触发任何模型加载）。"""
import unittest
from pathlib import Path

from backend.main import app


class TestRoutes(unittest.TestCase):
    def test_required_paths(self):
        paths = {r.path for r in app.routes}
        for p in [
            "/api/health",
            "/api/live",
            "/api/page",
            "/api/page/{page_id}/video",
            "/api/status/{page_id}",
            "/api/regen/{page_id}",
            "/api/touch",
            "/api/asr",
            "/api/qa",
            "/api/session/{session_id}/history",
            "/api/report",
            "/api/tts",
            "/api/voice/speed",
            "/api/scene",
            "/api/chat",
            "/api/recall",
            "/api/pinyin",
            "/api/models",
            "/api/resources",
            "/api/safety/rules",
            "/api/safety/check",
            "/api/book/stats",
            "/api/book/search",
            "/api/knowledge/stats",
            "/api/knowledge/search",
        ]:
            self.assertIn(p, paths)

    def test_live_sync_roundtrip(self):
        from fastapi.testclient import TestClient
        from backend import live
        client = TestClient(app)
        live.clear()
        r = client.post("/api/live", json={
            "state": "S4", "page_id": "page123",
            "content": {"story": "小熊在走路", "text": "小熊"},
        })
        self.assertEqual(r.status_code, 200)
        snap = client.get("/api/live").json()
        self.assertFalse(snap["stale"])
        self.assertEqual(snap["live"]["page_id"], "page123")
        self.assertEqual(snap["live"]["state"], "S4")
        self.assertEqual(snap["live"]["content"]["story"], "小熊在走路")
        client.post("/api/live/clear")
        self.assertIsNone(client.get("/api/live").json()["live"])

    def test_safety_check_blocks_and_explains(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.post("/api/safety/check",
                        data={"text": "这是一段色情内容", "stage": "output"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["safe"])
        self.assertEqual(body["action"], "block")
        self.assertIn("sexual", body["categories"])
        self.assertTrue(body["refusal"])

    def test_safety_rules_has_categories(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/safety/rules")
        self.assertEqual(r.status_code, 200)
        self.assertIn("categories", r.json())

    def test_book_stats_shape(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/book/stats")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn("total", body)
        self.assertIn("by_source", body)

    def test_book_search_shape(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/book/search", params={"q": "毛毛虫", "limit": 3})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["query"], "毛毛虫")
        self.assertIsInstance(body["items"], list)
        self.assertLessEqual(len(body["items"]), 3)

    def test_knowledge_stats_shape(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/knowledge/stats")
        self.assertEqual(r.status_code, 200)
        self.assertIn("by_kind", r.json())

    def test_knowledge_search_shape(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/knowledge/search",
                                params={"q": "静夜思", "kind": "poem", "limit": 3})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["query"], "静夜思")

    def test_health_no_models(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertIn("video", r.json())

    def test_report_shape_no_models(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/api/report")
        self.assertEqual(r.status_code, 200)
        report = r.json()["report"]
        self.assertIn("totals", report)
        self.assertIn("books", report)
        self.assertIn("vocab", report)

    def test_voice_speed_sets_and_clamps(self):
        """/api/voice/speed 设全局语速总闸，有界，返回生效值（不加载模型）。"""
        from fastapi.testclient import TestClient
        from backend.agents import speech
        client = TestClient(app)
        saved = speech.get_speed()
        try:
            r = client.post("/api/voice/speed", data={"speed": 0.8})
            self.assertEqual(r.status_code, 200)
            self.assertAlmostEqual(r.json()["speed"], 0.8)
            self.assertAlmostEqual(speech.get_speed(), 0.8)
            r = client.post("/api/voice/speed", data={"speed": 9.0})
            self.assertEqual(r.json()["speed"], speech.SPEED_MAX)
        finally:
            speech.set_speed(saved)

    def test_qa_returns_browser_url(self):
        """/api/qa 的 audio_path 是本机绝对路径，必须额外给浏览器可用的 url。"""
        from fastapi.testclient import TestClient
        import backend.main as m

        async def fake_voice_qa(audio_path, page_id, session_id="default"):
            return {"query": "这是什么", "answer": "兔子",
                    "audio_path": r"C:\tmp\out\abc.wav"}

        old = m.scheduler.voice_qa
        m.scheduler.voice_qa = fake_voice_qa
        try:
            client = TestClient(app)
            r = client.post("/api/qa",
                            files={"audio": ("a.wav", b"RIFF....", "audio/wav")},
                            data={"page_id": "p1"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["url"], "/outputs/abc.wav")
        finally:
            m.scheduler.voice_qa = old

    def test_asr_endpoint_only_transcribes(self):
        """/api/asr 只返回文本，不该触发 LLM/TTS。"""
        from fastapi.testclient import TestClient
        import backend.main as m

        seen = {}

        async def fake_transcribe(audio_path):
            seen["path"] = str(audio_path)
            return {"text": "翻到下一页", "engine": "fake"}

        old = m.scheduler.transcribe
        m.scheduler.transcribe = fake_transcribe
        try:
            client = TestClient(app)
            r = client.post("/api/asr",
                            files={"audio": ("a.wav", b"RIFF....", "audio/wav")})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["text"], "翻到下一页")
            self.assertTrue(seen["path"].endswith(".wav"))
        finally:
            m.scheduler.transcribe = old

    def test_pinyin_endpoint(self):
        """/api/pinyin 返回成图 + 每字包围盒，字框用于点字朗读。"""
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.post("/api/pinyin", data={"text": "小兔子", "layout": "bar"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual([g["char"] for g in d["glyphs"]], ["小", "兔", "子"])
        self.assertTrue(d["url"].startswith("/outputs/pinyin_"))
        png = Path(d["png"])
        self.assertTrue(png.exists())
        png.unlink(missing_ok=True)

    def test_pinyin_rejects_ocr(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.post("/api/pinyin", data={"text": "小兔子", "layout": "ocr"})
        self.assertEqual(r.status_code, 400)

    def test_resources_shape(self):
        """资源快照要给出 vram/ram/owner/comfy/budget，前端才能显示谁占着卡。"""
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.get("/api/resources")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        for key in ("vram", "ram", "owner", "comfy", "torch_models", "budget"):
            self.assertIn(key, data)
        self.assertIn("wan", data["budget"]["need"])


class TestSecurityHardening(unittest.TestCase):
    """page_id 路径穿越、上传体积、注音安全 bypass 的回归。"""

    def test_page_id_traversal_rejected(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.post("/api/touch",
                        data={"page_id": "../../etc/passwd", "x": 0.5, "y": 0.5})
        self.assertEqual(r.status_code, 422)
        r = client.post("/api/regen", data={"page_id": "../evil"})
        self.assertEqual(r.status_code, 422)
        r = client.get("/api/status/bad.id")        # 路径参数含非法字符
        self.assertEqual(r.status_code, 422)

    def test_valid_page_id_accepted(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        self.assertEqual(client.get("/api/status/p1").status_code, 200)
        self.assertEqual(
            client.get("/api/status/a1b2c3d4e5f60718").status_code, 200)

    def test_pinyin_safety_bypass_blocked(self):
        from fastapi.testclient import TestClient
        client = TestClient(app)
        r = client.post("/api/pinyin",
                        data={"text": "这是一段色情内容", "layout": "bar"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("安全审查", r.json()["detail"])

    def test_upload_size_limit(self):
        import io

        from fastapi import HTTPException

        from backend import main as m

        class FakeUpload:
            def __init__(self, data):
                self.file = io.BytesIO(data)

        with self.assertRaises(HTTPException) as ctx:
            m._read_upload(FakeUpload(b"x" * (m.MAX_UPLOAD_BYTES + 1)))
        self.assertEqual(ctx.exception.status_code, 413)
        with self.assertRaises(HTTPException) as ctx:
            m._read_upload(FakeUpload(b""))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(m._read_upload(FakeUpload(b"ok")), b"ok")

    def test_page_invalid_image_returns_400(self):
        """坏图片应在入口返回 400，而不是拖到页处理深处再变 500。"""
        from fastapi.testclient import TestClient

        from backend import main as m

        before = set(m.BOOKS_DIR.glob("page_*"))
        r = TestClient(app).post(
            "/api/page",
            files={"image": ("bad.png", b"not an image", "image/png")})
        after = set(m.BOOKS_DIR.glob("page_*"))
        self.assertEqual(400, r.status_code)
        self.assertIn("无法读取图片", r.json().get("detail", ""))
        self.assertEqual(set(), after - before, "坏图片不应留下临时文件")

    def test_cache_path_sanitizes_traversal(self):
        from backend.agents.retrieval import ContentCache
        c = ContentCache()
        p = c._cache_path("../../etc/passwd")
        self.assertEqual(p.parent, c.cache_dir)
        self.assertNotIn("..", p.name)

    def test_session_slug_blocks_dotdot(self):
        from backend.agents import dialogue
        self.assertEqual(dialogue._slug(".."), "default")
        self.assertEqual(dialogue._slug("."), "default")
        self.assertEqual(dialogue._slug(""), "default")
        self.assertEqual(dialogue._slug("ok-1"), "ok-1")


class TestBodyLimit(unittest.TestCase):
    """ASGI 层请求体总量上限：落盘前拦截，正常请求不受影响。"""

    def test_oversized_content_length_rejected(self):
        from fastapi.testclient import TestClient
        from backend.main import MAX_REQUEST_BYTES
        r = TestClient(app).post(
            "/api/safety/check", content=b"x" * 10,
            headers={"Content-Length": str(MAX_REQUEST_BYTES + 1),
                     "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status_code, 413)

    def test_oversized_chunked_rejected(self):
        from fastapi.testclient import TestClient

        def gen():
            for _ in range(30):
                yield b"y" * (1024 * 1024)

        r = TestClient(app).post(
            "/api/safety/check", content=gen(),
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status_code, 413)

    def test_normal_request_not_blocked(self):
        from fastapi.testclient import TestClient
        r = TestClient(app).post(
            "/api/safety/check", data={"text": "小兔子乖乖", "stage": "output"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["safe"])


if __name__ == "__main__":
    unittest.main()
