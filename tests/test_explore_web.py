"""Contract checks through the standalone public ASGI app. No CLI or model needed."""
from io import BytesIO
from contextlib import contextmanager
import asyncio
import os
import threading
import unittest
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from PIL import Image

from backend.agents import point_vision
from backend.explore_routes import MAX_FILE_BYTES, Sessions, prepare_frame
from backend.explore_web import create_app


def png(size=(40, 25), color="red"):
    image = BytesIO()
    Image.new("RGB", size, color).save(image, "PNG")
    return image.getvalue()


class ExploreWebTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_released_during_asgi_shutdown(self):
        events = []

        @contextmanager
        def model():
            events.append("loaded")
            try:
                yield
            finally:
                events.append("released")

        app = create_app(model_lifespan=model)
        async with app.router.lifespan_context(app):
            self.assertEqual(events, ["loaded"])
        self.assertEqual(events, ["loaded", "released"])

    async def asyncSetUp(self):
        self.app = create_app()
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.auth = {"Authorization": "Bearer " + token}

    async def asyncTearDown(self):
        self.app.state.sessions.close()
        await self.client.aclose()

    async def upload(self, raw, version=1, headers=None):
        return await self.client.post("/api/explore/image", files={"file": ("test.png", raw)},
            data={"version": str(version)}, headers=self.auth if headers is None else headers)

    async def test_public_surface(self):
        page = await self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("指间万象", page.text)
        for name, content_type in (("explore.css", "text/css"), ("explore.js", "javascript"),
                                   ("sample-cat.png", "image/png"), ("sample-coffee.png", "image/png"),
                                   ("sample-astronaut.png", "image/png"),
                                   ("sample-ticket.png", "image/png"), ("kanshan-front.png", "image/png"),
                                   ("kanshan-side.png", "image/png"), ("kanshan-profile.png", "image/png")):
            asset = await self.client.get("/assets/" + name)
            self.assertEqual(asset.status_code, 200, name)
            self.assertIn(content_type, asset.headers["content-type"])
        for route in ("/outputs/test.jpg", "/api/state", "/api/health", "/frontend/index.html",
                      "/assets/mascot-front.png", "/docs", "/redoc", "/openapi.json", "/.env"):
            self.assertEqual((await self.client.get(route)).status_code, 404, route)
        self.assertEqual((await self.client.post("/api/explore/session")).headers["cache-control"], "no-store")

    async def test_cloud_image_notice_requires_explicit_provider_and_credentials(self):
        for provider, key, shown in (("", "test-key", False), ("local", "test-key", False),
                                     ("deepseek", "", False), ("deepseek", "test-key", True)):
            with self.subTest(provider=provider, has_key=bool(key)), patch.dict(
                    os.environ, {"POINTATLAS_VISION_PROVIDER": provider, "POINTATLAS_DEEPSEEK_API_KEY": key,
                                 "DEEPSEEK_API_KEY": ""}):
                page = await self.client.get("/")
                self.assertEqual(page.status_code, 200)
                self.assertEqual("DeepSeek" in page.text, shown)
                if shown:
                    self.assertIn("整图缩略图", page.text)
                    self.assertIn("局部图", page.text)
                self.assertNotIn("test-key", page.text)

    async def test_an_uploaded_photo_with_cloud_credentials_stays_local_by_default(self):
        # Exercise the production dispatcher from upload to point. A deliberate
        # abstention prevents downstream text-only knowledge search in this test.
        with patch.dict(os.environ, {"POINTATLAS_DEEPSEEK_API_KEY": "test-only"}), patch(
                "backend.agents.object_detail._inspect",
                return_value={"status": "unclear", "method": "pixels", "label": "", "object": "",
                              "bbox": [.4, .4, .2, .2], "candidates": []}), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", AsyncMock(return_value="")) as name, patch(
                "backend.explore_routes.explain_detail", new_callable=AsyncMock) as explain:
            os.environ.pop("POINTATLAS_VISION_PROVIDER", None)
            self.assertEqual((await self.upload(png())).status_code, 200)
            name.assert_not_awaited()
            answer = await self.client.post("/api/explore/point", headers=self.auth, json={
                "version": 1, "selection": 1, "request_id": "local-default", "x": .5, "y": .5,
                "interaction": "direct"})
            self.assertEqual(answer.status_code, 200)
            self.assertEqual((answer.json()["status"], answer.json()["sources"]), ("unclear", []))
            name.assert_awaited_once()
            self.assertEqual(name.await_args.kwargs, {"provider": "local"})
            explain.assert_not_awaited()

    async def test_custom_voice_uses_only_the_current_sessions_answer(self):
        stamp = {"version": 1, "selection": 1}
        with patch.dict(os.environ, {"POINTATLAS_REMOTE_TTS": "1"}):
            self.assertIn('data-remote-tts="true"', (await self.client.get("/")).text)
            self.assertEqual((await self.client.post("/api/explore/speech", json=stamp)).status_code, 401)
            self.assertEqual((await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)).status_code, 409)
            session = self.app.state.sessions.lookup(self.auth["Authorization"])
            session.version = session.selection = 1
            finished = asyncio.Event()
            finished.set()
            answer = AsyncMock(return_value={"status": "ok", "text": "从答复生成语音。"})
            session.run = type("CompletedRun", (), {"terminal": finished, "result": answer})()
            with patch("backend.explore_routes.fetch_remote_speech", new_callable=AsyncMock) as synthesize:
                synthesize.return_value = b"wav fixture"
                injected = await self.client.post("/api/explore/speech", headers=self.auth,
                                                  json={**stamp, "text": "不要读这段"})
                self.assertEqual(injected.status_code, 422)
                actual = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
                self.assertEqual(actual.status_code, 200)
                self.assertEqual(actual.headers["Content-Type"], "audio/wav")
                synthesize.assert_awaited_once_with("从答复生成语音。")
            session.run = None

    async def test_private_frame_and_token(self):
        raw = png()
        result = await self.upload(raw)
        self.assertEqual(result.json(), {"version": 1, "width": 40, "height": 25})
        second = (await self.client.post("/api/explore/session")).json()["token"]
        select = {"version": 1, "selection": 1, "x": .5, "y": .5, "request_id": "a"}
        for headers, expected in (({"Authorization": "Bearer " + second}, 409), ({}, 401)):
            response = await self.client.post("/api/explore/point", json=select, headers=headers)
            self.assertEqual(response.status_code, expected)
        self.assertEqual((await self.upload(raw, headers={})).status_code, 401)
        self.assertEqual((await self.client.get("/api/explore/image", headers=self.auth)).status_code, 405)

    async def test_stream_rejects_invalid_points_before_sending_headers(self):
        await self.upload(png())
        point = {"version": 1, "selection": 1, "x": .5, "y": .5, "request_id": "a"}
        await self.client.post("/api/explore/stop", headers=self.auth, json={"version": 1, "selection": 2})
        for headers, updates, status in (
            ({}, {}, 401),
            ({"Authorization": "Bearer unknown"}, {}, 401),
            (self.auth, {"version": 2}, 409),
            (self.auth, {}, 409),
            (self.auth, {"selection": 2}, 409),
            (self.auth, {"selection": 3, "interaction": "direct", "question": "然后呢？"}, 409),
            (self.auth, {"x": 1.1}, 422),
            (self.auth, {"selection": 3, "rename": True, "question": "松果"}, 422),
            (self.auth, {"selection": 3, "interaction": "direct", "rename": True, "question": " "}, 422),
        ):
            with self.subTest(status=status, updates=updates):
                request = {"json": {**point, **updates}, "headers": headers}
                legacy = await self.client.post("/api/explore/point", **request)
                stream = await self.client.post("/api/explore/point/stream", **request)
                self.assertEqual((legacy.status_code, stream.status_code), (status, status))
                self.assertEqual(stream.headers["content-type"], "application/json")
                self.assertEqual(stream.json(), legacy.json())

    async def test_file_decoding_and_version_retries(self):
        raw = png()
        with patch.object(Image, "open", wraps=Image.open) as decode:
            first = await self.upload(raw)
            retry = await self.upload(raw)
        self.assertEqual((first.status_code, retry.status_code), (200, 200))
        self.assertEqual(first.json(), retry.json())
        self.assertEqual(decode.call_count, 1)
        self.assertEqual((await self.upload(b"pretend JPEG")).status_code, 422)
        self.assertEqual((await self.upload(png(color="blue"))).status_code, 409)
        self.assertEqual((await self.upload(b"pretend JPEG", 2)).status_code, 422)
        self.assertEqual((await self.upload(png((20, 10)), 2)).status_code, 200)
        self.assertEqual((await self.upload(raw)).status_code, 409)

    async def test_cancelled_upload_holds_decoder_slot_until_its_thread_finishes(self):
        self.app.state.decoders = asyncio.Semaphore(1)
        loop = asyncio.get_running_loop()
        entered, finished = asyncio.Event(), asyncio.Event()
        release = threading.Event()

        def decode(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            try:
                if not release.wait(5):
                    raise RuntimeError("timed out waiting for test")
                return prepare_frame(*args, **kwargs)
            finally:
                loop.call_soon_threadsafe(finished.set)

        with patch("backend.explore_routes.prepare_frame", side_effect=decode):
            upload = asyncio.create_task(self.upload(png()))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                upload.cancel()
                await asyncio.wait_for(asyncio.gather(upload, return_exceptions=True), 2)
                self.assertTrue(self.app.state.decoders.locked())
            finally:
                release.set()
                await asyncio.wait_for(finished.wait(), 2)
        self.assertEqual((await self.upload(png(), 2)).status_code, 200)

    async def test_declared_and_streaming_size_limits(self):
        response = await self.client.post("/api/explore/image", headers={
            **self.auth, "Content-Length": str(MAX_FILE_BYTES + 64 * 1024)})
        self.assertEqual(response.status_code, 413)

        async def huge_question():
            yield b"a" * 4096
            yield b"b" * 5000
        response = await self.client.post("/api/explore/point", headers=self.auth, content=huge_question())
        self.assertEqual(response.status_code, 413)

    async def test_fragmented_multipart_and_single_chunk_uploads_match(self):
        raw = png((63, 38), "green")
        request = self.client.build_request("POST", "/api/explore/image",
                                            files={"file": ("demo.png", raw)}, data={"version": "1"})
        body = await request.aread()

        async def parts():
            for offset in range(0, len(body), 29):
                yield body[offset:offset + 29]

        result = await self.client.post("/api/explore/image", content=parts(),
                                        headers={**self.auth, "Content-Type": request.headers["Content-Type"]})
        expected = {"version": 1, "width": 63, "height": 38}
        self.assertEqual((result.status_code, result.json()), (200, expected))
        self.assertEqual((await self.upload(raw)).json(), expected)

    async def test_image_orientation_and_exif_removal(self):
        raw = BytesIO()
        tags = Image.Exif()
        tags[274] = 6
        tags[270] = "secret-description"
        Image.new("RGB", (48, 24), "gray").save(raw, "JPEG", exif=tags, comment=b"private-comment")
        frame = prepare_frame(raw.getvalue())
        self.assertEqual((frame.width, frame.height), (24, 48))
        self.assertFalse(Image.open(BytesIO(frame.data)).getexif())
        self.assertNotIn(b"private-comment", frame.data)

    async def test_expiration_and_admission(self):
        clock = [5.]
        self.app.state.sessions = Sessions(clock=lambda: clock[0], ttl=5, limit=1)
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.assertEqual((await self.client.post("/api/explore/session")).status_code, 429)
        clock[0] = 11.
        self.assertEqual((await self.upload(png(), headers={"Authorization": "Bearer " + token})).status_code, 401)
        self.assertEqual((await self.client.post("/api/explore/session")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
