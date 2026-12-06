import asyncio
from io import BytesIO
import json
import os
import unittest
from unittest.mock import AsyncMock, patch
import wave

from httpx import ASGITransport, AsyncClient, MockTransport, Response
from PIL import Image

from backend.agents.companion_memory import CompanionMemory
from backend.agents.guide_dialogue import build_followups, build_guidance
from backend.agents.source_match import match_source
from backend.explore_asr import MAX_ASR_BYTES, detect_audio_mime, transcribe_bailian_asr
from backend.explore_web import create_app


def make_wav(frames: int = 800, rate: int = 16000) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def make_png(color="red") -> bytes:
    buf = BytesIO()
    Image.new("RGB", (40, 25), color).save(buf, "PNG")
    return buf.getvalue()


class CompanionMemoryTests(unittest.TestCase):
    def test_full_value_is_screened_before_truncating_memory(self):
        memory = CompanionMemory()
        question = "这个齿轮可以怎样顺畅转动，" * 9 + "电话：１２３４ ５６７８"
        memory.record_turn(detail="齿轮", question=question, mode="science")
        self.assertEqual(memory.photo_turns[0]["question"], "")
        self.assertEqual(memory.archive_current_photo()["questions"], [])

    def test_long_context_still_contains_latest_answer_and_prompt(self):
        memory = CompanionMemory()
        for label in ("日晷", "蝴蝶", "铅笔", "自行车"):
            memory.record_turn(detail=label, question="这是什么结构，为什么会这样？" * 4,
                               text=(label + "的结构和用途值得仔细观察。") * 11,
                               guide="你猜下一步要观察哪个细节？")
        context = memory.build_photo_context("自行车")
        self.assertLessEqual(len(context), 520)
        self.assertIn("你猜下一步要观察哪个细节？", context[:240])
        self.assertIn("我讲了：自行车", context[:240])

    def test_working_memory_archives_on_photo_switch_and_strips_private_info(self):
        mem = CompanionMemory()
        mem.record_turn(
            detail="勺子",
            question="为什么喝咖啡要用小勺子？",
            text="知乎作者写道，小勺子用来搅匀浓缩咖啡的油脂。",
            mode="science",
            scene_terms=["咖啡", "勺子"],
            emotion="surprised",
        )
        # Private disclosure must be ignored and never persisted
        mem.record_turn(
            detail="咖啡杯",
            question="我叫小明，我住在朝阳区，杯子为什么这么厚？",
            text="厚壁杯子保温更好。",
            mode="science",
        )
        ctx = mem.build_photo_context("咖啡杯")
        self.assertIn("勺子", ctx)
        self.assertNotIn("小明", ctx)
        self.assertNotIn("朝阳区", ctx)

        summary = mem.archive_current_photo()
        self.assertIsNotNone(summary)
        self.assertEqual(summary["items"], ["勺子", "咖啡杯"])
        self.assertIn("勺子", summary["summary"])
        self.assertIn("为什么喝咖啡要用小勺子", summary["summary"])
        self.assertEqual(len(mem.photo_turns), 0)
        self.assertEqual(len(mem.long_term), 1)
        self.assertEqual(mem.persona.total_photos, 1)

        welcome = mem.welcome_for_new_photo()
        self.assertIn("勺子", welcome)

    def test_working_memory_retains_last_guide_question_for_followup_context(self):
        mem = CompanionMemory()
        mem.record_turn(
            detail="日晷",
            text="日晷靠太阳照在晷针上的影子计时。",
            guide="你猜阴天没太阳的时候，日晷还能看时间吗？",
            mode="science",
        )
        ctx = mem.build_photo_context("日晷")
        self.assertIn("我刚顺口反问：你猜阴天没太阳的时候，日晷还能看时间吗？", ctx)

    def test_persona_nurtures_science_vs_story_and_prompt_pace(self):
        sci = CompanionMemory()
        for q in ("它有什么用？", "为什么长这样？", "原理是什么？"):
            sci.record_turn(detail="齿轮", question=q, text="齿轮传递动力。", mode="science")
        self.assertEqual(sci.persona.content_style, "science")
        self.assertEqual(sci.persona.prompt_pace, "active")
        self.assertGreater(sci.persona.science_ratio, 70)

        # Follow-ups and guidance adapt to nurtured science + active persona
        followups_active = build_followups("story", "齿轮", persona=sci.persona)
        self.assertEqual(len(followups_active), 3)
        self.assertEqual(followups_active[0], "它有什么用？")

        story_mem = CompanionMemory()
        for q in ("有人讲过它的故事吗？", "它以前是什么样的？"):
            story_mem.record_turn(detail="车票", question=q, text="作者回忆老火车。", mode="story", emotion="happy")
        self.assertEqual(story_mem.persona.content_style, "story")
        guide_story = build_guidance(
            status="ok", mode="story", label="车票", question="真好玩",
            persona=story_mem.persona, emotion="happy",
        )
        self.assertIn("好神奇", guide_story)

        # Quiet override reduces followups to 1 and keeps guidance brief
        story_mem.persona.apply_overrides(override_pace="quiet")
        self.assertEqual(len(build_followups("story", "车票", persona=story_mem.persona)), 1)
        guide_quiet = build_guidance(status="ok", mode="story", label="车票", persona=story_mem.persona)
        self.assertIn("慢慢", guide_quiet)

    def test_match_source_respects_preferred_kind_without_breaking_grounding(self):
        items = [
            {
                "Title": "咖啡勺子的秘密",
                "AuthorName": "科普作者",
                "Url": "https://www.zhihu.com/question/101/answer/201",
                "ContentText": "喝咖啡时的小勺子主要用来搅拌浓缩咖啡表面的油脂，让香味更均匀。",
            },
            {
                "Title": "我第一次喝意式咖啡",
                "AuthorName": "故事作者",
                "Url": "https://www.zhihu.com/question/102/answer/202",
                "ContentText": "我第一次去咖啡馆，看见小勺子还以为要舀着喝，后来才知道用来搅匀咖啡。",
            },
        ]
        detail = {"label": "勺子", "object": "", "scene_context": "咖啡"}
        anchors = ["勺子"]
        sci_match = match_source(items, detail, anchors, preferred_kind="science")
        story_match = match_source(items, detail, anchors, preferred_kind="story")
        self.assertIsNotNone(sci_match)
        self.assertIsNotNone(story_match)
        self.assertEqual(sci_match[0], "science")
        self.assertEqual(sci_match[1]["author"], "科普作者")
        self.assertEqual(story_match[0], "story")
        self.assertEqual(story_match[1]["author"], "故事作者")


class QwenAsrAndMemoryWebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.auth = {"Authorization": f"Bearer {token}"}

    async def asyncTearDown(self):
        await self.client.aclose()

    def test_detect_audio_mime_validates_magic_and_size(self):
        self.assertEqual(detect_audio_mime(make_wav()), "audio/wav")
        with self.assertRaises(ValueError):
            detect_audio_mime(b"not-an-audio-file")
        with self.assertRaises(ValueError):
            detect_audio_mime(b"RIFF" + b"\x00" * (MAX_ASR_BYTES + 10))

    async def test_bailian_asr_endpoint_transcribes_wav_and_returns_emotion(self):
        requests = []

        def upstream(request):
            requests.append(request)
            return Response(200, json={
                "output": {"choices": [{"finish_reason": "stop", "message": {
                    "annotations": [{"type": "audio_info", "emotion": "surprised", "language": "zh"}],
                    "content": [{"text": "为什么咖啡杯要配小勺子呀？"}],
                }}]}
            })

        env = {
            "POINTATLAS_REMOTE_ASR": "1",
            "POINTATLAS_BAILIAN_TTS_API_KEY": "test-asr-key",
            "POINTATLAS_BAILIAN_TTS_WORKSPACE": "llm-test",
        }
        with patch.dict(os.environ, env), patch(
            "backend.explore_asr.httpx.AsyncClient",
            side_effect=lambda **opts: AsyncClient(transport=MockTransport(upstream), **opts),
        ):
            page = await self.client.get("/")
            self.assertIn('id="mic" data-remote-asr="true"', page.text)
            self.assertIn("录音将发送给阿里云百炼识别", page.text)

            resp = await self.client.post(
                "/api/explore/asr",
                headers=self.auth,
                files={"audio": ("q.wav", make_wav(), "audio/wav")},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json(), {
                "text": "为什么咖啡杯要配小勺子呀？",
                "emotion": "surprised",
                "language": "zh",
            })
            self.assertEqual(requests[0].url.host, "llm-test.cn-beijing.maas.aliyuncs.com")
            payload = json.loads(requests[0].content)
            self.assertEqual(payload["model"], "qwen3-asr-flash")
            self.assertTrue(payload["input"]["messages"][0]["content"][0]["audio"].startswith("data:audio/wav;base64,"))

            bad = await self.client.post(
                "/api/explore/asr",
                headers=self.auth,
                files={"audio": ("bad.wav", b"not-wav-data-1234", "audio/wav")},
            )
            self.assertEqual(bad.status_code, 422)

    async def test_asr_invalid_wave_is_never_sent_and_bad_provider_reply_is_503(self):
        upstream = AsyncMock(return_value=Response(200, json={"output": {"choices": [
            {"finish_reason": "length", "message": {"content": "只收到了一半"}}
        ]}}))
        with patch.dict(os.environ, {"POINTATLAS_REMOTE_ASR": "1", "POINTATLAS_BAILIAN_ASR_API_KEY": "test-key"}), patch(
                "backend.explore_asr.httpx.AsyncClient",
                side_effect=lambda **opts: AsyncClient(transport=MockTransport(upstream), **opts)):
            for raw in (make_wav()[:-2], make_wav(0), b"RIFF\0\0\0\0WAVE"):
                response = await self.client.post("/api/explore/asr", headers=self.auth,
                                                  files={"audio": ("q.wav", raw, "audio/wav")})
                self.assertEqual(response.status_code, 422)
            upstream.assert_not_awaited()
            response = await self.client.post("/api/explore/asr", headers=self.auth,
                                              files={"audio": ("q.wav", make_wav(), "audio/wav")})
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("只收到了一半", response.text)
            upstream.assert_awaited_once()

    async def test_one_asr_per_session_and_stop_cancels_late_voice(self):
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        session.version = 1
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def provider(*args):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def transcribe():
            return await self.client.post("/api/explore/asr", headers=self.auth,
                                          files={"audio": ("q.wav", make_wav(), "audio/wav")})

        with patch("backend.explore_routes.remote_asr_enabled", return_value=True), patch(
                "backend.explore_routes.transcribe_bailian_asr", side_effect=provider) as upstream:
            pending = asyncio.create_task(transcribe())
            await asyncio.wait_for(entered.wait(), 2)
            self.assertEqual((await transcribe()).status_code, 429)
            response = await self.client.post("/api/explore/stop", headers=self.auth,
                                              json={"version": 1, "selection": 1})
            self.assertEqual(response.status_code, 200)
            self.assertEqual((await asyncio.wait_for(pending, 2)).status_code, 409)
            upstream.assert_awaited_once()
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(session.asr_task)

    async def test_asr_disconnect_cancels_provider_and_releases_session_slot(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def provider(*args):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        request = self.client.build_request("POST", "/api/explore/asr", headers=self.auth,
                                            files={"audio": ("q.wav", make_wav(), "audio/wav")})
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": await request.aread()})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "path": request.url.path, "method": "POST", "query_string": b"",
                 "headers": [(name.lower(), value) for name, value in request.headers.raw]}
        with patch("backend.explore_routes.remote_asr_enabled", return_value=True), patch(
                "backend.explore_routes.transcribe_bailian_asr", side_effect=provider):
            pending = asyncio.create_task(self.app(scope, incoming.get, outgoing.put))
            try:
                await asyncio.wait_for(entered.wait(), 2)
            finally:
                incoming.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(pending, 2)
        self.assertTrue(cancelled.is_set())
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        self.assertIsNone(session.asr_task)
        self.assertFalse(self.app.state.remote_asr.locked())

    async def test_memory_sync_tolerates_old_malformed_fields_and_full_utf8_payload(self):
        malformed = await self.client.post(
            "/api/explore/memory", headers={**self.auth, "content-type": "application/json"},
            content='{"persona":{"override_style":[],"tap_turns":1e999},"long_term":'
                    '[{"summary":"一起观察了齿轮。","items":23,"questions":"会转吗"}]}'.encode())
        self.assertEqual(malformed.status_code, 200)
        memory = malformed.json()["memory"]
        self.assertEqual(memory["persona"]["override_style"], "auto")
        self.assertEqual(memory["persona"]["tap_turns"], 0)
        self.assertEqual(memory["long_term"][0]["items"], [])
        self.assertEqual(memory["long_term"][0]["questions"], [])
        entry = {"scene": "🦋" * 16, "items": ["🦋" * 20] * 5,
                 "questions": ["🦋" * 60] * 3, "summary": "🦋" * 120}
        payload = json.dumps({"long_term": [entry] * 6}, ensure_ascii=False).encode()
        self.assertGreater(len(payload), 8192)
        full = await self.client.post("/api/explore/memory", content=payload,
                                      headers={**self.auth, "content-type": "application/json"})
        self.assertEqual(full.status_code, 200)
        self.assertEqual(len(full.json()["memory"]["long_term"]), 6)

    async def test_memory_sync_photo_switch_archive_and_reset(self):
        # 1. Hydrate from client localStorage & set explicit preference
        sync = await self.client.post("/api/explore/memory", headers=self.auth, json={
            "long_term": [{"scene": "植物园", "items": ["向日葵"], "questions": ["为什么向着太阳？"],
                           "summary": "一起观察了向日葵，还聊到了「为什么向着太阳」。"}],
            "override_style": "science",
            "override_pace": "active",
        })
        self.assertEqual(sync.status_code, 200)
        body = sync.json()
        self.assertEqual(body["memory"]["persona"]["content_style"], "science")
        self.assertEqual(body["memory"]["persona"]["prompt_pace"], "active")
        self.assertEqual(len(body["memory"]["long_term"]), 1)
        self.assertIn("向日葵", body["welcome"])

        # 2. Upload photo 1, record a turn, switch to photo 2 -> auto-archives photo 1
        up1 = await self.client.post("/api/explore/image", headers=self.auth,
                                     files={"file": ("a.png", make_png("red"))}, data={"version": "1"})
        self.assertEqual(up1.json(), {"version": 1, "width": 40, "height": 25})
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        session.memory.record_turn(detail="勺子", question="它有什么用？", text="用来搅匀咖啡。", mode="science")

        up2 = await self.client.post("/api/explore/image", headers=self.auth,
                                     files={"file": ("b.png", make_png("blue"))}, data={"version": "2"})
        self.assertEqual(up2.json(), {"version": 2, "width": 40, "height": 25})

        after = await self.client.get("/api/explore/memory", headers=self.auth)
        self.assertEqual(after.status_code, 200)
        self.assertEqual(len(after.json()["memory"]["long_term"]), 2)
        self.assertIn("勺子", after.json()["memory"]["long_term"][0]["summary"])
        self.assertIn("勺子", after.json()["welcome"])

        # 3. Reset clears both long-term memory and persona overrides
        cleared = await self.client.post("/api/explore/memory", headers=self.auth, json={"reset": True})
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["memory"]["long_term"], [])
        self.assertEqual(cleared.json()["memory"]["persona"]["override_style"], "auto")

    async def test_qwen_cloud_vision_provider_point_name_scene_profile_and_notice(self):
        from backend.agents import point_vision
        import tempfile
        requests = []

        def upstream(request):
            requests.append(request)
            body = json.loads(request.content)
            text_parts = [p.get("text", "") for p in body["messages"][0]["content"] if p.get("type") == "text"]
            if any("整体场景" in t for t in text_parts):
                content = json.dumps({"subject": "咖啡杯", "context": ["咖啡", "勺子"]}, ensure_ascii=False)
            else:
                content = json.dumps({"label": "勺子"}, ensure_ascii=False)
            return Response(200, json={"choices": [{"message": {"content": content}}]})

        env = {
            "POINTATLAS_VISION_PROVIDER": "qwen",
            "POINTATLAS_BAILIAN_TTS_API_KEY": "test-qwen-key",
            "POINTATLAS_BAILIAN_TTS_WORKSPACE": "llm-test",
        }
        with patch.dict(os.environ, env), patch(
            "backend.agents.point_vision.httpx.AsyncClient",
            side_effect=lambda **opts: AsyncClient(transport=MockTransport(upstream), **opts),
        ):
            self.assertEqual(point_vision.point_name_provider(), "qwen")
            page = await self.client.get("/")
            self.assertIn("阿里云百炼 Qwen 识图", page.text)
            self.assertNotIn("test-qwen-key", page.text)

            with tempfile.NamedTemporaryFile(suffix=".png") as f:
                f.write(make_png("blue"))
                f.flush()
                label = await point_vision.point_name(f.name, 0.5, 0.5, provider="qwen")
                profile = await point_vision.scene_profile(f.name, provider="qwen")
            self.assertEqual(label, "勺子")
            self.assertEqual(profile, {"subject": "咖啡杯", "context": ["咖啡", "勺子"]})
            self.assertEqual(requests[0].url.host, "llm-test.cn-beijing.maas.aliyuncs.com")
            self.assertEqual(json.loads(requests[0].content)["model"], "qwen3-vl-plus")

    async def test_voice_retry_command_after_unavailable_reruns_lookup_without_treating_retry_as_question(self):
        from unittest.mock import AsyncMock

        up = await self.client.post(
            "/api/explore/image", headers=self.auth,
            data={"version": "1"}, files={"file": ("sundial.png", make_png("gray"), "image/png")},
        )
        self.assertEqual(up.status_code, 200)

        received_questions = []

        async def fake_explain(detail, question="", on_progress=None):
            received_questions.append((detail.get("label"), question))
            if len(received_questions) == 1:
                return {"status": "unavailable", "kind": "observation", "text": "我暂时连不上知乎。",
                        "query": "日晷", "source": None, "narration": "none"}
            return {"status": "matched", "kind": "science", "text": "日晷利用太阳投影来测定时间。",
                    "query": "日晷", "narration": "zhida",
                    "source": {"title": "日晷原理", "author": "天文客",
                               "url": "https://zhuanlan.zhihu.com/p/99", "evidence": "日晷利用太阳投影来测定时间。"}}

        with patch("backend.explore_routes.inspect_detail", new=AsyncMock(return_value={
            "status": "recognized", "label": "日晷", "object": "", "bbox": [0.3, 0.2, 0.3, 0.3],
            "method": "point_name", "candidates": [], "prompt": "",
        })), patch("backend.explore_routes.explain_detail", side_effect=fake_explain):
            r1 = await self.client.post("/api/explore/point", headers=self.auth, json={
                "version": 1, "selection": 1, "x": 0.5, "y": 0.5, "request_id": "1-1", "interaction": "direct",
            })
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.json()["status"], "unavailable")

            # User says "再试一次" via voice on the same point
            r2 = await self.client.post("/api/explore/point", headers=self.auth, json={
                "version": 1, "selection": 2, "x": 0.5, "y": 0.5, "request_id": "1-2",
                "interaction": "direct", "question": "再试一次",
            })
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["status"], "ok")
            self.assertEqual(r2.json()["detail"], "日晷")
            self.assertEqual(received_questions, [("日晷", ""), ("日晷", "")])


if __name__ == "__main__":
    unittest.main()
