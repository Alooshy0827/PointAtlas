"""The deployed single-name protocol and opt-in provider boundary, without inference."""
import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx
from PIL import Image, ImageDraw

from backend.agents import point_vision as vision


class SinglePointNameTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.photo = Path(directory) / "image.jpg"
        im = Image.new("RGB", (600, 400), "white")
        ImageDraw.Draw(im).ellipse((200, 120, 260, 180), fill="blue")
        im.save(self.photo)
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_DEEPSEEK_API_KEY": "", "DEEPSEEK_API_KEY": ""}))
        self.enterContext(patch.object(vision, "available", return_value=True))
        self.enterContext(patch.object(vision, "_url", "http://127.0.0.1:1067"))
        self.enterContext(patch.object(vision, "_key", "unit-test-local"))
        self.requests = []

    def intercept(self, handler):
        original_client = httpx.AsyncClient

        async def route(request):
            self.requests.append(request)
            return await handler(request)

        def new_client(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return original_client(transport=httpx.MockTransport(route), **kwargs)

        self.enterContext(patch.object(vision.httpx, "AsyncClient", side_effect=new_client))

    def reply(self, content):
        async def respond(request):
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
        self.intercept(respond)

    async def test_default_sends_frozen_prompt_and_the_two_exact_jpegs_only_to_loopback(self):
        os.environ["POINTATLAS_DEEPSEEK_API_KEY"] = "unit-test-configured-cloud"
        self.reply('{"label":" 杯把 "}')
        answer = await vision.point_name(self.photo, .39, .37)
        self.assertEqual(answer, "杯把")
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(str(request.url), "http://127.0.0.1:1067/v1/chat/completions")
        self.assertEqual(request.headers["authorization"], "Bearer unit-test-local")
        payload = json.loads(request.content)
        self.assertEqual((payload["model"], payload["max_tokens"], payload["temperature"]), ("local", 128, 0))
        self.assertEqual(payload["response_format"]["json_schema"]["schema"]["required"], ["label"])
        content = payload["messages"][0]["content"]
        self.assertEqual([p["type"] for p in content], ["text", "image_url", "text", "image_url", "text"])
        self.assertEqual((content[0]["text"], content[2]["text"]), ("第一张是场景参考。", "第二张是用户所指位置的放大图。"))
        self.assertEqual(hashlib.sha256(content[4]["text"].encode()).hexdigest(),
                         "bcc20822cc5bfdfab229fe424af430b0f195f12bc942064c0370b6a01c6668ab")
        scene, crop = vision._views(self.photo, .39, .37)
        self.assertEqual((scene.size, crop.size), ((420, 280), (448, 448)))
        for p, image in ((content[1], scene), (content[3], crop)):
            b = BytesIO()
            image.save(b, "JPEG", quality=92)
            self.assertEqual(p["image_url"]["url"], "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode())

    async def test_cloud_requires_explicit_choice_and_honors_server_key_precedence(self):
        os.environ.update(POINTATLAS_DEEPSEEK_API_KEY="  unit-test-project  ", DEEPSEEK_API_KEY="unit-test-generic")
        self.reply('{"label":""}')
        with patch.object(vision, "available", return_value=False):
            self.assertTrue(vision.point_name_available("deepseek"))
            self.assertEqual(await vision.point_name(self.photo, 1, 1, provider="deepseek"), "")
            os.environ["POINTATLAS_DEEPSEEK_API_KEY"] = "  "
            self.assertEqual(await vision.point_name(self.photo, 0, 0, provider="deepseek"), "")
        self.assertEqual(len(self.requests), 2)
        for request, key in zip(self.requests, ("unit-test-project", "unit-test-generic")):
            self.assertEqual(str(request.url), "https://api.deepseek.com/chat/completions")
            self.assertEqual(request.headers["authorization"], "Bearer " + key)
            payload = json.loads(request.content)
            self.assertEqual((payload["model"], payload["response_format"], payload["thinking"]),
                             ("deepseek-flash", {"type":"json_object"}, {"type":"disabled"}))

    async def test_unavailable_or_invalid_selection_never_encodes_or_sends_an_image(self):
        with patch.object(vision, "available", return_value=False), patch.object(vision, "_views") as images, patch.object(
                vision.httpx, "AsyncClient") as client:
            for provider in ("deepseek", "local"):
                self.assertFalse(vision.point_name_available(provider))
                with self.assertRaises(vision.PointNameUnavailable):
                    await vision.point_name(self.photo, .4, .4, provider=provider)
            with self.assertRaises(ValueError):
                await vision.point_name(self.photo, .4, .4, provider="other")
            with self.assertRaises(ValueError):
                await vision.point_name(self.photo, float("nan"), .4)
            images.assert_not_called()
            client.assert_not_called()

    async def test_invalid_qwen_workspace_is_rejected_before_image_upload(self):
        env = {"POINTATLAS_QWEN_VISION_API_KEY": "unit-test-key",
               "POINTATLAS_QWEN_VISION_WORKSPACE": "invalid/workspace"}
        with patch.dict(os.environ, env), patch.object(vision, "_views") as images, patch.object(
                vision.httpx, "AsyncClient") as client:
            for call in (vision.point_name, vision.point_hierarchy):
                with self.assertRaises(vision.PointNameUnavailable):
                    await call(self.photo, .5, .5, provider="qwen")
            self.assertIsNone(await vision.scene_profile(self.photo, provider="qwen"))
            images.assert_not_called()
            client.assert_not_called()

    async def test_scene_profile_rejects_overlong_subject_before_sanitization(self):
        self.reply(json.dumps({"subject": "咖啡杯" + " " * 25 + "姓名：样例", "context": []}))
        self.assertIsNone(await vision.scene_profile(self.photo, provider="local"))

    async def test_cancel_during_crop_waits_for_image_reader_and_skips_provider(self):
        loop = asyncio.get_running_loop()
        entered, cancel_delivered = asyncio.Event(), asyncio.Event()
        release = threading.Event()

        def crop(path, *args):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise TimeoutError("test crop")
            return None, []

        with patch.object(vision, "_point_message", side_effect=crop), patch.object(
                vision.httpx, "AsyncClient") as provider:
            worker = asyncio.create_task(vision.point_name(self.photo, .5, .5))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                worker.cancel()
                loop.call_soon(cancel_delivered.set)
                await cancel_delivered.wait()
                self.assertFalse(worker.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(worker, 2)
            provider.assert_not_called()

    async def test_cloud_timeout_makes_one_request_and_exposes_no_provider_detail(self):
        os.environ["DEEPSEEK_API_KEY"] = "unit-test-dummy"
        async def timeout(request):
            raise httpx.ReadTimeout("private provider detail", request=request)
        self.intercept(timeout)
        with self.assertRaises(vision.PointNameUnavailable) as caught:
            await vision.point_name(self.photo, .7, .5, provider="deepseek")
        self.assertNotIn("private provider detail", str(caught.exception))
        self.assertNotIn("unit-test-dummy", str(caught.exception))
        self.assertEqual(len(self.requests), 1)

    async def test_malformed_output_is_distinct_from_an_explicit_empty_name(self):
        self.reply('{"part":"把手"}')
        with self.assertRaises(vision.PointNameUnavailable):
            await vision.point_name(self.photo, .7, .5)
        self.assertEqual(len(self.requests), 1)

    async def test_concurrent_requests_can_be_canceled_independently(self):
        started = asyncio.Event()
        canceled = asyncio.Event()
        async def handler(request):
            if not started.is_set():
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    canceled.set()
            return httpx.Response(200, json={"choices":[{"message":{"content":'{"label":"书"}'}}]})
        self.intercept(handler)
        first = asyncio.create_task(vision.point_name(self.photo, .1, .2))
        await asyncio.wait_for(started.wait(), timeout=2)
        self.assertEqual(await vision.point_name(self.photo, .8, .2), "书")
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertTrue(canceled.is_set())
        self.assertEqual(len(self.requests), 2)
