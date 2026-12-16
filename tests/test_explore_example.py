"""Exercise the opt-in roof sample through the real session, JSON and SSE routes."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient

from backend import explore_example
from backend.explore_web import create_app


PHOTO = (Path(__file__).resolve().parents[1] / "frontend/assets/sample-eaves.jpg").read_bytes()
RIGHT = (.776, .54)
LEFT = (.23, .69)


class ExploreExampleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test/api/explore/")
        token = (await self.client.post("session")).json()["token"]
        self.auth = {"Authorization": "Bearer " + token}
        self.session = self.app.state.sessions.lookup(self.auth["Authorization"])

    async def asyncTearDown(self):
        self.app.state.sessions.close()
        await self.client.aclose()

    async def upload(self, version=1, data=PHOTO, suffix="?example=eaves", auth=True):
        return await self.client.post("image" + suffix, data={"version": str(version)},
                                      files={"file": ("sample-eaves.jpg", data, "image/jpeg")},
                                      headers=self.auth if auth else {})

    async def point(self, selection, question="", pos=RIGHT, stream=False, version=1, **updates):
        body = {"version": version, "selection": selection, "request_id": f"{version}-{selection}",
                "x": pos[0], "y": pos[1], "interaction": "direct", "question": question, **updates}
        return await self.client.post("point/stream" if stream else "point", json=body, headers=self.auth)

    async def quiz(self, selection):
        return await self.client.post("quiz", headers=self.auth, json={"version": 1, "selection": selection})

    async def test_requires_session_explicit_opt_in_and_unmodified_photo(self):
        self.assertEqual((await self.upload(auth=False)).status_code, 401)
        for path in ("point", "point/stream", "quiz", "hotspots"):
            self.assertEqual((await self.client.post(path, json={})).status_code, 401)
        for suffix in ("?example=other", "?example=eaves&example=eaves"):
            self.assertEqual((await self.upload(suffix=suffix)).status_code, 422)
        # Decodes to identical pixels, but is no longer the bundled file.
        self.assertEqual((await self.upload(data=PHOTO + b"x")).status_code, 422)
        self.assertIsNone(self.session.frame)
        with patch("backend.explore_routes.Session.warm_scene") as warm:
            upload = await self.upload()
            self.assertEqual(upload.json()["example"], "eaves")
            self.assertEqual((await self.upload()).json(), upload.json())
            self.assertEqual((await self.upload(suffix="")).status_code, 409)
            self.assertEqual(self.session.frame.example, "eaves")
            warm.assert_not_called()
            self.assertNotIn("example", (await self.upload(2, suffix="")).json())
            warm.assert_called_once()
            self.assertEqual((await self.upload(2)).status_code, 409)
            self.assertEqual((await self.upload(1)).status_code, 409)
            self.assertFalse(self.session.frame.example)
            with patch("backend.explore_routes.get_detail", new_callable=AsyncMock,
                       return_value={"status": "unclear", "label": "", "prompt": "没有看清。"}) as inspect:
                self.assertEqual((await self.point(1, version=2)).json()["status"], "unclear")
                inspect.assert_awaited_once()

    async def test_sse_and_json_share_run_and_use_real_selection_rules(self):
        await self.upload()
        response = await self.point(1, stream=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        events = [block.splitlines() for block in response.text.strip().split("\n\n")]
        self.assertEqual([event[7:] for event, _ in events], ["stage", "recognized", "searching", "matched", "result"])
        stage, recognized, searching, source, result = [json.loads(raw[6:]) for _, raw in events]
        for data in (stage, recognized, searching, source, result):
            self.assertEqual(data["example"], "eaves")
            self.assertEqual(data["provenance"], "local_example")
        self.assertEqual(stage["stage"], "vision")
        self.assertEqual(recognized["detail"], "屋脊兽")
        self.assertEqual(result["query"], searching["query"])
        self.assertEqual(source, result["sources"][0])
        self.assertEqual(source["author"], "筑思想")
        self.assertEqual(source["evidence"], source["excerpt"])
        self.assertEqual(source["url"], "")
        self.assertEqual(result["mode"], "science")
        self.assertEqual((await self.point(1)).json(), result)
        self.assertEqual((await self.point(1, pos=LEFT)).status_code, 409)
        self.assertEqual((await self.point(2, "它叫什么？", pos=LEFT)).status_code, 409)
        self.assertEqual((await self.point(2, version=2)).status_code, 409)
        self.assertEqual((await self.point(2, example="eaves")).status_code, 422)

    async def test_followups_sources_retry_and_quiz_stay_with_current_topic(self):
        await self.upload()
        first = (await self.point(1)).json()
        self.assertEqual((await self.quiz(1)).json()["source_author"], "筑思想")
        follow = (await self.point(2, first["followups"][0])).json()
        self.assertEqual(follow["sources"][0]["author"], "伯洛古建")
        for response, asset in [(first, "eaves-name.png"), (follow, "eaves-use.png")]:
            self.assertEqual(response["sources"][0]["snapshot"], asset)
            proof = await self.client.get("http://test/assets/" + asset)
            self.assertEqual(proof.status_code, 200)
            self.assertEqual(proof.headers["content-type"], "image/png")
            self.assertEqual(proof.content, (Path(__file__).resolve().parents[1] / "frontend/assets" / asset).read_bytes())
        self.assertIn("木栓", follow["text"])
        self.assertEqual((await self.quiz(1)).status_code, 409)
        quiz = (await self.quiz(2)).json()
        self.assertEqual(quiz["options"][quiz["answer_index"]], "木栓和铁钉")
        self.assertEqual(quiz["source_author"], "伯洛古建")
        self.assertEqual(quiz["source_url"], "")
        self.assertEqual((await self.point(3, "再试一次")).json()["text"], follow["text"])
        for i, question in enumerate(["为什么要站在屋顶上？", "请问它有什么作用？", "它是干什么的？"], 4):
            self.assertEqual((await self.point(i, question)).json()["text"], follow["text"])
        for i, question in enumerate(["谁说的？", "出处", follow["followups"][1]], 7):
            attribution = (await self.point(i, question)).json()
            self.assertEqual(attribution["narration"], "attribution")
            self.assertIn("伯洛古建", attribution["text"])
        self.assertEqual((await self.point(10, follow["followups"][0])).json()["text"], first["text"])
        self.assertIn("筑思想", (await self.point(11, "作者是谁？")).json()["text"])

    async def test_natural_questions_do_not_drop_context_or_match_unrelated_objects(self):
        await self.upload()
        await self.point(1)
        cases = [
            ("这两只小兽叫什么名字呀？", "name"), ("屋脊兽有哪几种？", "name"),
            ("你知道它们是干嘛用的吗？", "use"), ("它干嘛？", "use"),
            ("为什么要把它们放在屋顶上？", "use"), ("它是用来保护什么的？", "use"),
            ("这个是哪位作者写的？", "source"), ("你从哪里知道的？", "source"),
            ("火车是用来干嘛的？", None), ("为什么大象会喷水？", None),
        ]
        for i, (question, intent) in enumerate(cases, 2):
            answer = (await self.point(i, question)).json()
            if not intent:
                self.assertEqual(answer["status"], "no_match", question)
                continue
            self.assertEqual(answer["status"], "ok", question)
            self.assertEqual(answer["sources"][0]["author"], "筑思想" if intent == "name" else "伯洛古建")
            if intent == "source":
                self.assertEqual(answer["narration"], "attribution")

    async def test_only_two_shapes_and_supported_questions_receive_sources(self):
        await self.upload()
        spots = (await self.client.post("hotspots", headers=self.auth, json={"version": 1})).json()
        self.assertEqual([(s["x"], s["y"]) for s in spots["hotspots"]], [RIGHT, LEFT])
        for i, pos in enumerate((RIGHT, LEFT, (.19, .386), (.836, .274)), 1):
            answer = (await self.point(i, pos=pos)).json()
            self.assertEqual(answer["status"], "ok")
            x, y, w, h = answer["region"]
            self.assertTrue(x <= pos[0] <= x + w and y <= pos[1] <= y + h)
        for i, pos in enumerate(((.5, .5), (.01, .01), (.48, .85), (.95, .96)), 5):
            outside = (await self.point(i, pos=pos)).json()
            self.assertEqual(outside["status"], "unclear")
            self.assertEqual(outside["sources"], [])
            self.assertEqual(outside["hotspots"], spots["hotspots"])
            self.assertFalse((await self.quiz(i)).json()["available"])
        await self.point(9)
        for i, q in enumerate(("天空为什么是蓝的？", "桌子", "它是什么颜色？", "恐龙有什么用？"), 10):
            unsupported = (await self.point(i, q)).json()
            self.assertEqual(unsupported["status"], "no_match", q)
            self.assertEqual(unsupported["sources"], [])
            self.assertFalse((await self.quiz(i)).json()["available"])
        for i, q in enumerate(unsupported["followups"], 14):
            self.assertEqual((await self.point(i, q)).json()["status"], "ok")

    async def test_no_local_model_or_network_or_real_memory_writes(self):
        self.session.memory.record_turn(detail="茶杯", text="这是真实照片的讲述。")
        before = deepcopy(self.session.memory)
        with patch("backend.explore_routes.inspect_detail") as inspect, \
                patch("backend.explore_routes.explain_detail") as explain, \
                patch("backend.explore_routes.scan_frame_hotspots") as scan, \
                patch("backend.explore_routes.generate_quiz_for_source") as quiz:
            await self.upload()
            await self.client.post("hotspots", headers=self.auth, json={"version": 1})
            await self.point(1)
            await self.point(2, "它有什么作用？")
            await self.quiz(2)
            for mock in (inspect, explain, scan, quiz):
                mock.assert_not_called()
        self.assertEqual(self.session.memory, before)
        self.assertEqual(self.session.first_tellings, {})
        self.assertEqual(self.session.custom_sources, {})
        with patch("backend.explore_routes.Session.warm_scene"):
            await self.upload(2, suffix="")
        self.assertNotIn("屋脊兽", str(self.session.memory.to_public_dict()))
        self.assertIsNone(self.session.explanation)

    async def test_new_selection_interrupts_example_like_a_normal_point(self):
        await self.upload()
        pending = asyncio.Event()
        real = explore_example.answer

        async def answer(point, *args):
            if point.selection == 1:
                pending.set()
                await asyncio.Future()
            return await real(point, *args)

        with patch.object(explore_example, "answer", answer):
            first = asyncio.create_task(self.point(1))
            await asyncio.wait_for(pending.wait(), 2)
            self.assertEqual((await self.point(2, pos=LEFT)).json()["status"], "ok")
            self.assertEqual((await first).status_code, 409)
        self.assertEqual(self.session.point, LEFT)
