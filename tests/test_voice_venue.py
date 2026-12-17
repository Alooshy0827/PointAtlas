"""Overlapping ASR and segmented TTS in the single-worker venue deployment."""
import asyncio
from collections import Counter
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
import httpx

from backend import explore_routes as routes
from backend.explore_speech import split_speech_segments
from backend.explore_voice import SpeechSlots
from backend.explore_web import create_app

API = "/api/explore/"
STAMP = {"version": 1, "selection": 1}
LONG = "这个杯把手靠近杯子的中间，下面藏着什么小秘密呢？" + "杯把手的位置和形状，会影响我们握住它的时候感受到的温度。" * 7


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(.001)


class VoiceQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_clip_priority_expires_and_fifo_is_stable(self):
        now = [0.]
        gate = SpeechSlots(1, clock=lambda: now[0])
        order = []

        async def request(name, tail=False):
            async with gate.slot(continuation=tail):
                order.append(name)

        async with gate.slot():
            tail = asyncio.create_task(request("tail", True))
            await until(lambda: len(gate.waiting) == 1)
            now[0] += 1
            first = asyncio.create_task(request("first"))
            second = asyncio.create_task(request("second"))
            await until(lambda: len(gate.waiting) == 3)
            now[0] += 5
            late = asyncio.create_task(request("late"))
            await until(lambda: len(gate.waiting) == 4)
        await asyncio.gather(first, second, tail, late)
        self.assertEqual(order, ["first", "second", "tail", "late"])

    async def test_queue_limit_timeout_and_cancellation_at_handoff_recover_slot(self):
        gate = SpeechSlots(1, max_waiting=1, timeout=.1)

        async def waiter():
            async with gate.slot():
                self.fail("A cancelled or expired job reached the provider")

        async with gate.slot():
            queued = asyncio.create_task(waiter())
            await until(lambda: len(gate.waiting) == 1)
            for attempt in (waiter(), queued):
                with self.assertRaises(HTTPException) as failure:
                    await attempt
                self.assertEqual(failure.exception.status_code, 429)
                self.assertIn("Retry-After", failure.exception.headers)
            self.assertFalse(gate.waiting)
            race = asyncio.create_task(waiter())
            await until(lambda: len(gate.waiting) == 1)
        race.cancel()  # Slot was assigned, but the next coroutine has not run.
        with self.assertRaises(asyncio.CancelledError):
            await race
        self.assertFalse(gate.locked())
        self.assertFalse(gate.waiting)
        async with gate.slot():
            self.assertEqual(gate.active, 1)
        self.assertEqual(gate.active, 0)

    async def test_independent_worker_limits_and_bad_config(self):
        for tts, asr, expected in (("2", "7", (2, 7)), ("0", "17", (4, 4)), ("oops", "", (4, 4))):
            with patch.dict(os.environ, POINTATLAS_TTS_CONCURRENCY=tts, POINTATLAS_ASR_CONCURRENCY=asr):
                app = create_app()
            self.assertEqual(app.state.remote_speech.capacity, expected[0])
            gate = app.state.remote_asr
            async with asyncio.timeout(1):
                for _ in range(expected[1]):
                    await gate.acquire()
            self.assertTrue(gate.locked())
            for _ in range(expected[1]):
                gate.release()


class VenueVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, POINTATLAS_TTS_CONCURRENCY="4", POINTATLAS_ASR_CONCURRENCY="4"):
            self.app = create_app()
        self.gate = self.app.state.remote_speech
        self.sessions = self.app.state.sessions
        self.addCleanup(self.sessions.close)
        self.enterContext(patch.object(routes, "remote_speech_enabled", return_value=True))
        self.enterContext(patch.object(routes, "remote_asr_enabled", return_value=True))
        self.enterContext(patch.object(routes, "speech_provider", return_value="bailian"))
        transport = httpx.ASGITransport(app=self.app, client=("192.0.2.10", 4096))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=transport, base_url="http://venue"))

    async def visitor(self, index):
        token = (await self.client.post(API + "session")).json()["token"]
        header = {"Authorization": "Bearer " + token}
        session = self.sessions.lookup(header["Authorization"])
        session.version = session.selection = 1
        done = asyncio.Event()
        done.set()
        answer = {"status": "ok", "text": f"来看看{index}号杯子。" + LONG}
        session.run = SimpleNamespace(terminal=done, cancel=lambda: None, result=AsyncMock(return_value=answer))
        return header, split_speech_segments(answer["text"])

    async def test_fifty_sessions_twenty_people_speaking_and_listening(self):
        visitors = await asyncio.gather(*(self.visitor(i) for i in range(50)))
        active = Counter()
        peak = Counter()
        clips = []
        calls = []
        release = asyncio.Event()

        async def simulate(kind):
            active[kind] += 1
            peak[kind] = max(peak[kind], active[kind])
            try:
                await release.wait()
                await asyncio.sleep(.005)
            finally:
                active[kind] -= 1

        async def speak(text, *args, **kwargs):
            clips.append(text)
            await simulate("tts")
            return text.encode()

        async def transcribe(raw, mime):
            calls.append(raw)
            await simulate("asr")
            return {"text": raw.decode()}

        async def visitor_audio(index, header, segments):
            self.assertEqual(len(segments), 3)

            async def fetch(i):
                response = await self.client.post(API + "speech", headers=header, json={**STAMP, "segment": i})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["x-pointatlas-speech-index"], str(i))
                self.assertEqual(response.content.decode(), segments[i])

            data = str(index).encode()
            result, _ = await asyncio.gather(self.client.post(API + "asr", headers=header,
                files={"audio": ("q.wav", data, "audio/wav")}), fetch(0))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["text"], data.decode())
            await asyncio.gather(fetch(1), fetch(2))

        with patch.object(routes, "fetch_bailian_speech", speak), patch.object(routes, "transcribe_bailian_asr", transcribe):
            pending = asyncio.gather(*(visitor_audio(i, *visitors[i]) for i in range(20)))
            try:
                await until(lambda: len(self.gate.waiting) >= 16 and active["asr"] == 4)
            finally:
                release.set()
            await asyncio.wait_for(pending, 6)
        first = [segments[0] for _, segments in visitors[:20]]
        self.assertCountEqual(clips[:20], first)
        self.assertEqual(len(clips), 60)
        self.assertEqual(len(calls), 20)
        self.assertEqual(peak, {"asr": 4, "tts": 4})
        self.assertFalse(self.gate.waiting)
        self.assertFalse(self.gate.active)
        self.assertFalse(self.sessions.workers)

    async def open_reader(self, header):
        req = self.client.build_request("POST", API + "speech", headers=header, json={**STAMP, "segment": 0})
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": await req.aread()})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "path": req.url.path, "method": "POST", "query_string": b"",
                 "headers": [(name.lower(), value) for name, value in req.headers.raw]}
        request = asyncio.create_task(self.app(scope, incoming.get, outgoing.put))

        async def disconnect():
            incoming.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(request, 2)
        return disconnect

    async def test_only_last_reader_disconnect_cancels_audio_and_prefetches(self):
        header, _ = await self.visitor(0)
        session = self.sessions.lookup(header["Authorization"])
        self.gate.capacity = 2

        async def block(*args, **kwargs):
            await asyncio.Future()

        with patch.object(routes, "fetch_bailian_speech", block):
            first = await self.open_reader(header)
            await until(lambda: self.gate.locked() and len(self.gate.waiting) == 1)
            second = await self.open_reader(header)
            await until(lambda: sum(session.speech_readers.values()) == 2)
            await first()
            self.assertTrue(self.gate.locked())
            await second()
            await until(lambda: not session.workers)
        self.assertFalse(session.speech_tasks)
        self.assertFalse(session.speech_readers)
        self.assertFalse(self.gate.waiting)
        self.assertEqual(self.gate.active, 0)
