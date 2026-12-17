"""Contract checks through the standalone public ASGI app. No CLI or model needed."""
from io import BytesIO
from contextlib import contextmanager
import asyncio
import json
import os
import struct
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import wave

from httpx import ASGITransport, AsyncClient, MockTransport, Response
from PIL import Image

from backend.agents import point_vision
from backend.explore_routes import MAX_FILE_BYTES, Sessions, prepare_frame
from backend.explore_speech import _trim_pcm_silence, split_speech_segments
from backend.explore_web import create_app


def png(size=(40, 25), color="red"):
    image = BytesIO()
    Image.new("RGB", size, color).save(image, "PNG")
    return image.getvalue()


BAILIAN_TEST_ENV = {
    "POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "bailian",
    "POINTATLAS_BAILIAN_TTS_API_KEY": "test-key", "POINTATLAS_BAILIAN_TTS_VOICE": "test-cloned-voice",
    "POINTATLAS_BAILIAN_TTS_WORKSPACE": "llm-test",
}


class ExploreWebTests(unittest.IsolatedAsyncioTestCase):
    def test_split_speech_preserves_quotes_punctuation_and_spaces(self):
        script = "这是一种日常用来观察深空也可以用来观察月亮的天文望远镜，你认出来了吗？！”"
        script += " 它在英语里叫 optical telescope。\n镜筒里的镜片可以汇集光线，再把远处的图像放大。"
        segments = split_speech_segments(script)
        self.assertGreater(len(segments), 1)
        self.assertTrue(segments[0].endswith("？！”"))
        self.assertEqual(" ".join(" ".join(segments).split()), " ".join(script.split()))

    def test_pcm_segment_join_preserves_samples_and_has_300ms_pause(self):
        voice = struct.pack("<h", 1500) * 800
        first = _trim_pcm_silence(voice, trim_trailing=True)
        second = _trim_pcm_silence(voice, trim_leading=True)
        self.assertEqual(first, voice + b"\0\0" * 5280)
        self.assertEqual(second, b"\0\0" * 1920 + voice)
        self.assertEqual(_trim_pcm_silence(b"\0\0" * 800, trim_trailing=True), b"\0\0" * 800)

    def test_voice_does_not_rewrite_factual_role_names(self):
        from backend.explore_routes import _strip_author_for_speech
        self.assertEqual(_strip_author_for_speech(
            "知乎作者阿禾这样解释。创作者先画出了草图。", {"sources": [{"author": "阿禾"}]}),
            "创作者先画出了草图。")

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

    def completed_speech_answer(self):
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        session.version = session.selection = 1
        finished = asyncio.Event()
        finished.set()
        answer = AsyncMock(return_value={"status": "ok", "text": "从答复生成语音。"})
        session.run = SimpleNamespace(terminal=finished, result=answer, cancel=lambda: None)
        return {"version": 1, "selection": 1}

    async def test_public_home_build_version(self):
        meta = {"commit": "abc1234", "build_time": "2026-12-15T10:02:03.123Z", "dirty": True}
        with patch("pathlib.Path.read_text", return_value=json.dumps({**meta, "local_path": "/private"})):
            response = await self.client.get("/api/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), meta)
        for raw in ("", "[]", '{"commit":"bad build","build_time":{},"dirty":"yes"}'):
            with patch("pathlib.Path.read_text", return_value=raw):
                self.assertEqual((await self.client.get("/api/version")).json(),
                                 {"commit": "unknown", "build_time": None, "dirty": None})
        with patch("pathlib.Path.read_text", side_effect=FileNotFoundError):
            self.assertEqual((await self.client.get("/api/version")).json()["commit"], "unknown")

    async def test_root_redirects_to_home_without_forwarding_oauth_parameters(self):
        for method in ("GET", "HEAD"):
            root = await self.client.request(method, "/")
            self.assertEqual(root.status_code, 302)
            self.assertEqual(root.headers["location"], "/home/")
            self.assertEqual(root.headers["cache-control"], "no-store")
        entry = await self.client.get("/?page=map&tag=a%26b&tag=c&state=secret&code=&authorization_code=")
        self.assertEqual(entry.headers["location"], "/home/?page=map&tag=a%26b&tag=c")
        sample = await self.client.get("/?view=offline", follow_redirects=True)
        self.assertEqual(len(sample.history), 1)
        self.assertEqual(sample.url.path, "/home/")
        self.assertEqual(sample.url.params["view"], "offline")
        self.assertIn('id="app"', sample.text)

    async def test_root_without_home_bundle_still_serves_exploration(self):
        with patch("pathlib.Path.is_file", return_value=False):
            response = await self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="call"', response.text)

    async def test_public_surface(self):
        page = await self.client.get("/explore-page")
        self.assertEqual(page.status_code, 200)
        self.assertIn("指间万象", page.text)
        self.assertIn('id="call"', page.text)
        for name, content_type in (("explore.css", "text/css"), ("explore.js", "javascript"),
                                   ("sample-cat.png", "image/png"), ("sample-coffee.png", "image/png"),
                                   ("sample-astronaut.png", "image/png"),
                                   ("sample-ticket.png", "image/png"), ("kanshan-front.png", "image/png"),
                                   ("kanshan-side.png", "image/png"), ("kanshan-profile.png", "image/png")):
            asset = await self.client.get("/assets/" + name)
            self.assertEqual(asset.status_code, 200, name)
            self.assertIn(content_type, asset.headers["content-type"])
        demo = await self.client.get("/home/demo/pointatlas.mp4")
        self.assertEqual(demo.status_code, 200)
        self.assertIn("video/mp4", demo.headers["content-type"])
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
                page = await self.client.get("/explore-page")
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
        with patch.dict(os.environ, {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback"}):
            self.assertIn('data-remote-tts="true"', (await self.client.get("/explore-page")).text)
            self.assertEqual((await self.client.post("/api/explore/speech", json=stamp)).status_code, 401)
            self.assertEqual((await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)).status_code, 409)
            self.completed_speech_answer()
            with patch("backend.explore_routes.fetch_remote_speech", new_callable=AsyncMock) as synthesize:
                synthesize.return_value = b"wav fixture"
                injected = await self.client.post("/api/explore/speech", headers=self.auth,
                                                  json={**stamp, "text": "不要读这段"})
                self.assertEqual(injected.status_code, 422)
                actual = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
                self.assertEqual(actual.status_code, 200)
                self.assertEqual(actual.headers["Content-Type"], "audio/wav")
                synthesize.assert_awaited_once_with("从答复生成语音。")

    async def test_bailian_uses_configured_voice_and_returns_standard_wav(self):
        stamp = self.completed_speech_answer()
        requests = []
        pcm = b"\x01\x00\xfe\xff"

        def upstream(request):
            requests.append(request)
            if request.method == "POST":
                return Response(200, json={"output": {"finish_reason": "stop",
                    "audio": {"url": "http://test.oss-cn-beijing.aliyuncs.com/sample.pcm?signature=test"}}})
            return Response(200, content=pcm)

        with patch.dict(os.environ, BAILIAN_TEST_ENV), patch(
            "backend.explore_speech.httpx.AsyncClient",
            side_effect=lambda **options: AsyncClient(transport=MockTransport(upstream), **options),
        ):
            page = (await self.client.get("/explore-page")).text
            self.assertIn('data-remote-tts="true"', page)
            self.assertIn("讲解文字将发送给阿里云百炼", page)
            self.assertNotIn("test-key", page)
            actual = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)

        self.assertEqual(actual.status_code, 200)
        self.assertEqual(actual.headers["content-type"], "audio/wav")
        self.assertEqual(actual.headers["cache-control"], "no-store")
        with wave.open(BytesIO(actual.content)) as audio:
            self.assertEqual((audio.getframerate(), audio.getsampwidth(), audio.getnchannels()), (24000, 2, 1))
            self.assertEqual(audio.readframes(2), pcm)
        synthesis, download = requests
        self.assertEqual(synthesis.url.host, "llm-test.cn-beijing.maas.aliyuncs.com")
        self.assertEqual(synthesis.headers["Authorization"], "Bearer test-key")
        self.assertEqual(json.loads(synthesis.content), {"model": "qwen-audio-3.1-tts-flash", "input": {
            "text": "从答复生成语音。", "voice": "test-cloned-voice", "format": "pcm", "sample_rate": 24000,
            "language_hints": ["zh"],
        }})
        self.assertEqual(str(download.url), "https://test.oss-cn-beijing.aliyuncs.com/sample.pcm?signature=test")
        self.assertNotIn("Authorization", download.headers)

    async def test_bailian_bad_responses_allow_browser_fallback(self):
        stamp = self.completed_speech_answer()
        for label, code, url, pcm, expected in (
            ("限流", 429, "", b"", 1),
            ("外部下载地址", 200, "http://169.254.169.254/test", b"", 1),
            ("空音频", 200, "https://test.oss-cn-beijing.aliyuncs.com/sample.pcm", b"", 2),
            ("音频不完整", 200, "https://test.oss-cn-beijing.aliyuncs.com/sample.pcm", b"\x01", 2),
        ):
            requests = []

            def upstream(request):
                requests.append(request)
                if request.method == "POST":
                    return Response(code, json={"output": {"finish_reason": "stop", "audio": {"url": url}}})
                return Response(200, content=pcm)

            with self.subTest(label=label), patch.dict(os.environ, BAILIAN_TEST_ENV), patch(
                "backend.explore_speech.httpx.AsyncClient",
                side_effect=lambda **options: AsyncClient(transport=MockTransport(upstream), **options),
            ):
                response = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
                self.assertEqual((response.status_code, response.json()["detail"]),
                                 (503, "定制语音暂时不可用。"))
                self.assertEqual(len(requests), expected)

    async def test_bailian_wav_limit_includes_added_join_padding(self):
        from backend.explore_speech import fetch_bailian_speech

        def upstream(request):
            if request.method == "POST":
                return Response(200, json={"output": {"finish_reason": "stop",
                    "audio": {"url": "https://test.oss-cn-beijing.aliyuncs.com/sample.pcm"}}})
            return Response(200, content=struct.pack("<h", 1500) * 800)

        with patch.dict(os.environ, BAILIAN_TEST_ENV), patch(
            "backend.explore_speech.httpx.AsyncClient",
            side_effect=lambda **options: AsyncClient(transport=MockTransport(upstream), **options),
        ):
            with self.assertRaisesRegex(ValueError, "WAV exceeds"):
                await fetch_bailian_speech("望远镜", 1700, trim_trailing=True)

    async def test_stop_cancels_segmented_and_legacy_speech_and_returns_conflict(self):
        for mode in ({"segment": 0}, {}):
            with self.subTest(mode=mode):
                stamp = self.completed_speech_answer()
                entered, cancelled = asyncio.Event(), asyncio.Event()

                async def synthesize(_text):
                    entered.set()
                    try:
                        await asyncio.Future()
                    finally:
                        cancelled.set()

                with patch.dict(os.environ, {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback"}), patch(
                        "backend.explore_routes.fetch_remote_speech", side_effect=synthesize):
                    speech = asyncio.create_task(self.client.post(
                        "/api/explore/speech", headers=self.auth, json={**stamp, **mode}))
                    await asyncio.wait_for(entered.wait(), 2)
                    stopped = await self.client.post("/api/explore/stop", headers=self.auth,
                                                     json={**stamp, "selection": 2})
                    self.assertEqual(stopped.status_code, 200)
                    self.assertEqual((await asyncio.wait_for(speech, 2)).status_code, 409)
                    self.assertTrue(cancelled.is_set())
                self.assertFalse(self.app.state.sessions.workers)

    async def test_failed_prefetch_is_observed_removed_and_retried(self):
        stamp = self.completed_speech_answer()
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        first = "这是一个用来观察星空的天文望远镜，镜筒里装有好几片光学镜片。"
        tail = "第二段里讲的是天文望远镜怎样汇集远处来的光线，以便看到更多细节。"
        session.run.result.return_value["text"] = first + tail + tail
        calls = []

        async def synthesize(text):
            calls.append(text)
            if text.startswith("第二段") and sum(s.startswith("第二段") for s in calls) == 1:
                raise RuntimeError("unexpected prefetch failure")
            return b"RIFFdone"

        with patch.dict(os.environ, {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback"}), patch(
                "backend.explore_routes.fetch_remote_speech", side_effect=synthesize):
            base = await self.client.post("/api/explore/speech", headers=self.auth, json={**stamp, "segment": 0})
            self.assertEqual(base.status_code, 200)
            await asyncio.gather(*session.workers, return_exceptions=True)
            self.assertNotIn((1, 1, 1), session.speech_tasks)
            retry = await self.client.post("/api/explore/speech", headers=self.auth, json={**stamp, "segment": 1})
            self.assertEqual(retry.status_code, 200)
        self.assertEqual(sum(s.startswith("第二段") for s in calls), 2)

    async def test_expired_session_drops_in_flight_image_decode(self):
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()

        def decode(raw, previous):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise TimeoutError("test decoder")
            return prepare_frame(raw, previous)

        with patch("backend.explore_routes.prepare_frame", side_effect=decode), patch(
                "backend.explore_routes.Session.warm_scene") as warm_scene:
            pending = asyncio.create_task(self.upload(png()))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                self.assertTrue(self.app.state.sessions.workers)
                session.touched -= self.app.state.sessions.ttl + 1
                self.app.state.sessions.expire()
            finally:
                release.set()
            self.assertEqual((await asyncio.wait_for(pending, 2)).status_code, 401)
            self.assertIsNone(session.frame)
            warm_scene.assert_not_called()

    async def test_validation_keeps_error_shape_without_echoing_nonfinite_or_user_input(self):
        response = await self.client.post(
            "/api/explore/point", headers={**self.auth, "content-type": "application/json"},
            content=b'{"version":1,"selection":1,"x":NaN,"y":0.5,"request_id":"a","private-value":true}')
        self.assertEqual(response.status_code, 422)
        errors = response.json()["detail"]
        self.assertIn(["body", "x"], [error["loc"] for error in errors])
        self.assertNotIn("private-value", response.text)
        self.assertTrue(all(set(error) == {"type", "loc", "msg"} for error in errors))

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
