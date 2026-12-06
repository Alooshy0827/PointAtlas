import asyncio
import os
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageDraw, ImageFilter

from backend.agents.guide_dialogue import build_followups, build_guidance, photo_quality
from backend.explore_routes import MAX_SPEECH_CHARS
from backend.explore_web import create_app


class GuideDialogueTests(unittest.TestCase):
    def test_photo_quality_detects_dark_blurry_and_sharp_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            dark_path = Path(tmp) / "dark.png"
            Image.new("RGB", (160, 160), (15, 15, 18)).save(dark_path)
            self.assertEqual(photo_quality(str(dark_path), 0.5, 0.5), "dark")

            blurry_path = Path(tmp) / "blurry.png"
            Image.new("RGB", (160, 160), (145, 145, 145)).save(blurry_path)
            self.assertEqual(photo_quality(str(blurry_path), 0.5, 0.5), "blurry")

            sharp_path = Path(tmp) / "sharp.png"
            sharp = Image.new("RGB", (160, 160), (240, 240, 240))
            draw = ImageDraw.Draw(sharp)
            for i in range(0, 160, 16):
                draw.rectangle([i, 0, i + 7, 160], fill=(25, 25, 25))
                draw.rectangle([0, i, 160, i + 7], fill=(25, 25, 25))
            sharp.save(sharp_path)
            self.assertEqual(photo_quality(str(sharp_path), 0.5, 0.5), "ok")

            defocused_path = Path(tmp) / "defocused.png"
            sharp.filter(ImageFilter.GaussianBlur(radius=12)).save(defocused_path)
            self.assertEqual(photo_quality(str(defocused_path), 0.5, 0.5), "blurry")
            self.assertEqual(photo_quality(str(Path(tmp) / "missing.png"), 0.5, 0.5), "ok")

    def test_build_followups_returns_varied_non_repeating_kid_questions(self):
        story = build_followups("story", "勺子")
        self.assertGreaterEqual(len(story), 2)
        self.assertEqual(story[0], "它有什么用？")

        after_use = build_followups("story", "勺子", "它有什么用？")
        self.assertNotIn("它有什么用？", after_use)
        self.assertGreaterEqual(len(after_use), 2)

        science = build_followups("science", "咖啡杯")
        self.assertEqual(science[0], "有人讲过它的故事吗？")

    def test_build_guidance_adapts_to_scene_and_kid_photo_issues(self):
        with_scene = build_guidance(
            status="ok", mode="story", label="勺子", scene_terms=["咖啡", "勺子"]
        )
        self.assertIn("咖啡", with_scene)
        self.assertIn("勺子", with_scene)

        followup = build_guidance(
            status="ok", mode="science", label="勺子", question="它有什么用？"
        )
        self.assertIn("勺子", followup)

        dark = build_guidance(status="unclear", photo_issue="dark")
        self.assertIn("亮一点", dark)

        blurry = build_guidance(status="unclear", photo_issue="blurry")
        self.assertIn("端稳", blurry)

        angle = build_guidance(status="unclear", photo_issue="ok")
        self.assertIn("全身", angle)
        self.assertIn("角度", angle)

        no_match = build_guidance(status="no_match", label="打蛋器")
        self.assertIn("打蛋器", no_match)
        self.assertIn("角度", no_match)

        unavailable = build_guidance(status="unavailable")
        self.assertIn("再试一次", unavailable)


class ExploreSpeechGuidanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.auth = {"Authorization": f"Bearer {token}"}

    async def asyncTearDown(self):
        await self.client.aclose()

    def _seed_answer(self, answer: dict):
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        session.version = session.selection = 1
        finished = asyncio.Event()
        finished.set()
        session.run = SimpleNamespace(terminal=finished, result=AsyncMock(return_value=answer), cancel=lambda: None)
        return {"version": 1, "selection": 1}

    async def test_speech_combines_grounded_text_and_guide_when_within_limit(self):
        stamp = self._seed_answer({
            "status": "ok",
            "text": "知乎作者讲过，咖啡勺用来搅匀油脂。",
            "guide": "真有意思吧！要不要再看看旁边的咖啡杯？",
        })
        env = {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback",
               "POINTATLAS_TTS_URL": "http://127.0.0.1:9999/tts"}
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts:
            resp = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
        self.assertEqual(resp.status_code, 200)
        mock_tts.assert_awaited_once_with(
            "知乎作者讲过，咖啡勺用来搅匀油脂。 真有意思吧！要不要再看看旁边的咖啡杯？"
        )

    async def test_speech_falls_back_to_text_alone_when_guide_exceeds_char_limit(self):
        base = "讲" * (MAX_SPEECH_CHARS - 5)
        stamp = self._seed_answer({"status": "ok", "text": base, "guide": "这是一句很长的补充引导语。"})
        env = {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback",
               "POINTATLAS_TTS_URL": "http://127.0.0.1:9999/tts"}
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts:
            resp = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
        self.assertEqual(resp.status_code, 200)
        mock_tts.assert_awaited_once_with(base)

    async def test_speech_strips_zhihu_author_name_for_immersion_except_attribution_turns(self):
        env = {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback",
               "POINTATLAS_TTS_URL": "http://127.0.0.1:9999/tts"}
        stamp = self._seed_answer({
            "status": "ok",
            "narration": "zhida",
            "text": "苹果是一种又脆又甜的水果。知乎作者甜心爱吃小笼包这样解释。苹果里富含水分和维生素。",
            "guide": "你更爱吃红苹果还是青苹果呀？",
            "sources": [{"author": "甜心爱吃小笼包", "title": "苹果", "url": "https://zhuanlan.zhihu.com/p/1"}],
        })
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts:
            resp = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp)
        self.assertEqual(resp.status_code, 200)
        mock_tts.assert_awaited_once_with(
            "苹果是一种又脆又甜的水果。苹果里富含水分和维生素。 你更爱吃红苹果还是青苹果呀？"
        )

        # Follow-up Qwen prefix also stripped from voice
        stamp2 = self._seed_answer({
            "status": "ok",
            "narration": "qwen",
            "text": "结合知乎作者Ye Han的解释来说，因为它底部藏着小秤砣！",
            "guide": "",
            "sources": [{"author": "Ye Han", "title": "滚轮", "url": "https://zhuanlan.zhihu.com/p/2"}],
        })
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts2:
            resp2 = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp2)
        self.assertEqual(resp2.status_code, 200)
        mock_tts2.assert_awaited_once_with("因为它底部藏着小秤砣！")

        # Residual body "作者" / "原文" in story narration is also softened for immersive voice
        stamp_story = self._seed_answer({
            "status": "ok",
            "narration": "zhida",
            "text": "这是松果，松树结出的木质果实。知乎作者阿禾写过这样一段经历。去年冬天，作者在林间捡到松果。原文把它比作小城堡，作者觉得很有趣。",
            "guide": "",
            "sources": [{"author": "阿禾", "title": "松果", "url": "https://zhuanlan.zhihu.com/p/3"}],
        })
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts_story:
            resp_story = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp_story)
        self.assertEqual(resp_story.status_code, 200)
        spoken_story = mock_tts_story.await_args.args[0]
        self.assertTrue(spoken_story.startswith("这是松果"))
        self.assertNotIn("作者", spoken_story)
        self.assertNotIn("原文", spoken_story)
        self.assertIn("有位朋友在林间捡到松果", spoken_story)

        # Explicit "who wrote this?" attribution turn keeps the author name in voice
        stamp3 = self._seed_answer({
            "status": "ok",
            "narration": "attribution",
            "text": "这一段来自知乎作者阿禾。",
            "guide": "",
        })
        with patch.dict(os.environ, env), patch(
            "backend.explore_routes.fetch_remote_speech", new=AsyncMock(return_value=b"RIFFdemo")
        ) as mock_tts3:
            resp3 = await self.client.post("/api/explore/speech", headers=self.auth, json=stamp3)
        self.assertEqual(resp3.status_code, 200)
        mock_tts3.assert_awaited_once_with("这一段来自知乎作者阿禾。")

    async def test_segmented_speech_splits_at_sentences_and_prefetches_following_segments(self):
        from backend.explore_speech import split_speech_segments
        long_text = (
            "这是苹果，它是一种又脆又甜的常见水果，咬一口汁水满满。"
            "苹果是营养很全面的水果之一，里面富含水分、维生素还有钾和多种微量元素，可以帮助身体每天补充营养。"
        )
        long_guide = "你最喜欢吃脆脆的青苹果，还是甜滋滋的红苹果呀？"
        segs = split_speech_segments(long_text, long_guide)
        self.assertGreaterEqual(len(segs), 2)
        self.assertTrue(segs[0].endswith("。"))
        # Short text stays unsplit
        self.assertEqual(split_speech_segments("这是苹果。", "喜欢吃吗？"), ["这是苹果。 喜欢吃吗？"])

        env = {"POINTATLAS_REMOTE_TTS": "1", "POINTATLAS_TTS_PROVIDER": "loopback",
               "POINTATLAS_TTS_URL": "http://127.0.0.1:9999/tts"}
        stamp = self._seed_answer({"status": "ok", "narration": "zhida", "text": long_text, "guide": long_guide})
        calls = []

        async def fake_tts(spoken):
            calls.append(spoken)
            return b"RIFFseg" + str(len(calls)).encode()

        with patch.dict(os.environ, env), patch("backend.explore_routes.fetch_remote_speech", side_effect=fake_tts):
            r0 = await self.client.post("/api/explore/speech", headers=self.auth, json={**stamp, "segment": 0})
            self.assertEqual(r0.status_code, 200)
            self.assertEqual(int(r0.headers["x-pointatlas-speech-segments"]), len(segs))
            self.assertEqual(r0.headers["x-pointatlas-speech-index"], "0")
            r1 = await self.client.post("/api/explore/speech", headers=self.auth, json={**stamp, "segment": 1})
            self.assertEqual(r1.status_code, 200)
        # Segment 1 was cached/prefetched, not synthesized twice
        self.assertEqual(len(calls), len(segs))


class CoarseToFineHierarchyTests(unittest.IsolatedAsyncioTestCase):
    async def test_incompatible_coarse_owner_cannot_hide_a_botanical_part(self):
        from backend.agents import object_detail, point_vision
        detail = object_detail._detail("unclear", "", "", [.3, .3, .2, .2], "pixels")
        with patch.object(point_vision, "point_name_provider", return_value="qwen"), patch.object(
                point_vision, "point_name_available", return_value=True), patch.object(
                point_vision, "point_hierarchy", AsyncMock(return_value={"object": "猫咪", "part": "叶脉"})):
            result = await object_detail._direct_detail(detail, "image.jpg", .5, .5)
        self.assertEqual((result["label"], result["object"]), ("叶脉", ""))
        self.assertNotIn("sub_detail", result)

    async def test_first_tap_prefers_whole_object_and_exposes_sub_detail_for_guidance(self):
        from backend.agents import object_detail, point_vision
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "bottle.jpg"
            Image.new("RGB", (320, 320), (220, 210, 190)).save(photo)
            with patch.object(object_detail, "_inspect", return_value={
                "status": "unclear", "label": "", "object": "", "bbox": [0.3, 0.3, 0.2, 0.2],
                "method": "pixels", "candidates": [], "prompt": "",
            }), patch.object(point_vision, "point_name_provider", return_value="qwen"), patch.object(
                point_vision, "point_name_available", return_value=True
            ), patch.object(
                point_vision, "point_hierarchy",
                new=AsyncMock(return_value={"object": "饮料瓶", "part": "瓶身图案"}),
            ):
                first = await object_detail.inspect_detail(str(photo), 0.5, 0.5, direct=True)
                self.assertEqual(first["status"], "recognized")
                self.assertEqual(first["label"], "饮料瓶")
                self.assertEqual(first["sub_detail"], "瓶身图案")
                self.assertEqual(first["sub_detail_query"], "瓶身图案")

                guide = build_guidance(status="ok", mode="science", label=first["label"],
                                       sub_detail=first["sub_detail"])
                self.assertIn("饮料瓶", guide)
                self.assertIn("瓶身图案", guide)

                # Once the whole object was already explored on this photo, a subsequent tap drills down.
                second = await object_detail.inspect_detail(
                    str(photo), 0.52, 0.52, direct=True, explored_objects={"饮料瓶"},
                )
                self.assertEqual(second["label"], "瓶身图案")
                self.assertEqual(second["object"], "饮料瓶")
                self.assertNotIn("sub_detail", second)

                # Zoomed tap also drills directly into the local detail.
                zoomed = await object_detail.inspect_detail(
                    str(photo), 0.5, 0.5, direct=True, prefer_detail=True,
                )
                self.assertEqual(zoomed["label"], "瓶身图案")
                self.assertEqual(zoomed["object"], "饮料瓶")


if __name__ == "__main__":
    unittest.main()
