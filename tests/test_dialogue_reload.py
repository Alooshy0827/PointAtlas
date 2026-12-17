"""Use the real auth, selection, memory, handoff and follow-up paths without providers."""
import asyncio
import unittest
from unittest.mock import patch

import httpx

from backend import explore_routes as routes
from backend.explore_web import create_app
from tests.test_explore_web import png


def key(n):
    return f"{n:064x}"


class DialogueReloadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0
        app = create_app()
        self.pool = app.state.sessions = routes.Sessions(clock=lambda: self.now)
        self.addCleanup(self.pool.close)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/explore/"))
        self.enterContext(patch.object(routes, "analyze_frame_scene", return_value=None))
        self.enterContext(patch("backend.agents.zhida_narrator.qwen_followup_available", return_value=False))
        self.vision = self.enterContext(patch.object(routes, "get_detail", return_value={
            "status": "recognized", "label": "保温杯", "object": "", "method": "point_name"}))
        self.explain = self.enterContext(patch.object(routes, "explain_detail", return_value={
            "status": "matched", "kind": "science", "text": "杯壁的夹层能减慢热量流失。", "narration": "zhida",
            "source": {"title": "保温杯", "url": "https://zhuanlan.zhihu.com/p/12", "author": "阿禾",
                       "evidence": "杯壁的夹层能减慢热量流失。"}}))
        await self.start(1)

    async def start(self, n, previous=None, dialogue=None):
        data = {"page_key": key(n)}
        if previous is not None:
            data.update(resume_key=key(previous), dialogue=dialogue)
        response = await self.client.post("session", json=data)
        response.raise_for_status()
        body = response.json()
        self.token = body["token"]
        self.auth = {"Authorization": "Bearer " + self.token}
        self.current = self.pool.entries[self.token]
        return body

    async def release(self, **kwargs):
        response = await self.client.post("session/release", json=kwargs)
        self.assertEqual(response.status_code, 204)

    async def image(self, version=1):
        response = await self.client.post("image", headers=self.auth, data={"version": version},
                                          files={"file": ("test.png", png())})
        response.raise_for_status()

    async def point(self, n, q="", **extra):
        body = dict(version=1, selection=n, x=.33, y=.7, request_id=str(n),
                    interaction="direct", question=q, **extra)
        response = await self.client.post("point", headers=self.auth, json=body)
        response.raise_for_status()
        return response.json()

    async def test_resume_preserves_source_coordinates_turns_and_exact_image(self):
        await self.image()
        original = self.current.frame.data
        await self.point(1)
        second = await self.point(2, "为什么能保温？")
        self.assertEqual(second["memory"]["photo_turns"], 2)
        self.assertNotIn("dialogue", second["memory"])
        self.assertNotIn("photo_context", second["memory"])
        old = self.token
        await self.release(token=old, dialogue=second["dialogue"])
        self.assertFalse(self.pool.entries)
        self.assertFalse(self.pool.workers)
        self.assertEqual(len(self.pool.dialogues), 1)
        restored = await self.start(2, 1, second["dialogue"])
        self.assertTrue(restored["continued"])
        self.assertNotEqual(old, self.token)
        self.assertFalse(self.pool.dialogues)
        self.assertEqual(self.current.point, (.33, .7))
        self.assertEqual(self.current.frame.data, original)
        self.assertIsNone(self.current.run)
        self.assertEqual(self.current.selection, 2)
        self.assertEqual(len(self.current.request_windows["point"]), 2)
        self.assertEqual(self.explain.await_count, 2)
        await self.release(token=old, dialogue=second["dialogue"])
        self.assertIn(self.token, self.pool.entries)
        third = await self.point(3, "那它还有什么用？")
        context = self.explain.await_args.args[0]
        self.assertIn("为什么能保温", context["photo_context"])
        self.assertEqual(context["previous_explanation"]["source"]["author"], "阿禾")
        self.assertEqual(third["memory"]["photo_turns"], 3)
        self.assertEqual(third["memory"]["persona"]["total_turns"], 3)
        self.assertNotEqual(third["dialogue"], second["dialogue"])
        self.vision.assert_awaited_once()
        await self.image(2)
        self.assertEqual(len(self.current.memory.long_term), 1)
        self.assertFalse(self.current.memory.photo_turns)
        await self.release(token=self.token, dialogue=third["dialogue"])
        self.assertFalse(self.pool.dialogues)

    async def test_active_resume_before_beacon_and_repeated_interruption(self):
        self.pool.limit = 1
        await self.image()
        proof = (await self.point(1))["dialogue"]
        self.assertTrue((await self.start(2, 1, proof))["continued"])
        await self.release(page_key=key(2), dialogue=proof)
        self.assertFalse(self.pool.entries)
        self.assertTrue((await self.start(3, 2, proof))["continued"])
        await self.point(2, "它是什么材料？")
        self.vision.assert_awaited_once()
        self.assertEqual(self.explain.await_count, 2)
        self.assertEqual(len(self.current.request_windows["point"]), 2)

    async def test_visual_question_and_quiz_use_real_restored_frame_and_evidence(self):
        await self.image()
        original = self.current.frame.data
        proof = (await self.point(1))["dialogue"]
        await self.release(token=self.token, dialogue=proof)
        await self.start(2, 1, proof)
        with patch.object(routes, "generate_quiz_for_source", return_value=None) as quiz:
            result = await self.client.post("quiz", headers=self.auth, json={"version": 1, "selection": 1})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(quiz.await_args.kwargs["source"]["author"], "阿禾")
        with patch("backend.agents.photo_followup.observe", return_value=("保温杯", "杯身看起来是红色。")) as observe:
            result = await self.point(2, "它是什么颜色？")
            self.assertEqual(result["narration"], "visual_observation")
            self.assertEqual(observe.await_args.args[0], original)
        self.vision.assert_awaited_once()
        self.explain.assert_awaited_once()

    async def test_source_followup_after_perspective_switch_uses_original_attribution_logic(self):
        from backend.agents import explanation

        other = {"author": "小北", "title": "隔热的原理", "url": "https://zhuanlan.zhihu.com/p/34",
                 "evidence": "真空夹层可以隔热。", "id": "p1"}
        self.explain.return_value["perspectives"] = [other]
        await self.image()
        with patch.object(routes, "_warm_perspectives"):
            first = await self.point(1, live_capture=True)
        await self.release(token=self.token, dialogue=first["dialogue"])
        await self.start(2, 1, first["dialogue"])
        other_answer = dict(status="matched", text=other["evidence"], kind="science", source=other)
        with patch.object(routes, "explain_perspective_source", return_value=other_answer) as switch:
            response = await self.client.post("perspective", headers=self.auth, json={
                "version": 1, "selection": 1, "perspective_id": "p1"})
            response.raise_for_status()
            second = response.json()
            self.assertTrue(switch.await_args.kwargs["live_capture"])
            self.assertNotIn("memory", second)
            self.assertNotEqual(first["dialogue"], second["dialogue"])
        await self.release(token=self.token, dialogue=second["dialogue"])
        await self.start(3, 2, second["dialogue"])
        self.explain.side_effect = explanation.explain_detail
        with patch.object(explanation, "search_posts", side_effect=AssertionError("extra search")) as search:
            result = await self.point(2, "作者是谁？", live_capture=True)
            self.assertEqual(result["narration"], "attribution")
            self.assertEqual(result["sources"][0]["author"], "小北")
            self.assertNotIn("阿禾", result["text"])
            search.assert_not_awaited()
        self.vision.assert_awaited_once()

    async def test_ordinary_release_or_invalid_confirmation_keeps_no_frame(self):
        await self.image()
        first = await self.point(1)
        await self.release(token=self.token)
        self.assertFalse(self.pool.dialogues)
        self.assertFalse((await self.start(2, 1, first["dialogue"]))["continued"])
        await self.image()
        await self.point(1)
        await self.release(token=self.token, dialogue=first["dialogue"])
        self.assertFalse(self.pool.dialogues)

    async def test_expiry_wrong_key_replay_and_memory_reset(self):
        await self.image()
        proof = (await self.point(1))["dialogue"]
        await self.release(token=self.token, dialogue=proof)
        self.assertFalse((await self.start(2, 7, proof))["continued"])
        self.assertIsNone(self.current.frame)
        self.now = routes.DIALOGUE_SECONDS - 1
        self.assertTrue((await self.start(3, 1, proof))["continued"])
        token = self.token
        await self.start(4, 1, proof)
        self.assertFalse(self.current.memory.photo_turns)
        await self.release(token=token, dialogue=proof)
        self.now += routes.DIALOGUE_SECONDS
        self.assertFalse((await self.start(5, 3, proof))["continued"])
        self.assertFalse(self.pool.dialogues)
        await self.image()
        proof = (await self.point(1))["dialogue"]
        response = await self.client.post("memory", headers=self.auth, json={"reset": True})
        self.assertEqual(response.status_code, 200)
        await self.release(token=self.token, dialogue=proof)
        self.assertFalse(self.pool.dialogues)

    async def test_parked_cache_is_bounded_and_mismatched_confirmation_never_restores(self):
        await self.image()
        proof = (await self.point(1))["dialogue"]
        size = len(self.current.frame.data)
        with patch.object(routes, "DIALOGUE_IMAGE_BYTES", size):
            await self.release(token=self.token, dialogue=proof)
            await self.start(2)
            await self.image()
            second = (await self.point(1))["dialogue"]
            await self.release(token=self.token, dialogue=second)
            self.assertEqual(list(self.pool.dialogues), [key(2)])
            self.assertFalse((await self.start(3, 2, proof))["continued"])
            self.assertIsNone(self.current.frame)
            self.assertFalse(self.current.memory.photo_turns)
            self.assertFalse(self.pool.dialogues)

    async def test_card_and_interrupted_followup_resume_only_the_last_complete_answer(self):
        title = "为什么故宫屋檐上总排着一队小神兽？"
        answer = await self.point(1, inspiration=title)
        started = asyncio.Event()

        async def block(*args, **kwargs):
            started.set()
            await asyncio.sleep(10)

        self.explain.side_effect = block
        pending = asyncio.create_task(self.point(2, "它有什么用？", inspiration=title))
        await asyncio.wait_for(started.wait(), timeout=2)
        await self.release(token=self.token, dialogue=answer["dialogue"])
        with self.assertRaises(httpx.HTTPStatusError) as error:
            await pending
        self.assertEqual(error.exception.response.status_code, 409)
        self.assertTrue((await self.start(2, 1, answer["dialogue"]))["continued"])
        self.assertEqual(self.current.inspiration.title, title)
        self.assertEqual(self.current.selection, 1)
        self.assertIsNone(self.current.frame)
        self.assertEqual(len(self.current.memory.photo_turns), 1)
        self.vision.assert_not_awaited()
