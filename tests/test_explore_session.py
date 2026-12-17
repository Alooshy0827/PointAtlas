"""Direct web clicks, legacy confirmations, and isolation of concurrent selections."""
import asyncio
from contextlib import asynccontextmanager
import json
import unittest
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient

from backend.agents import explanation
from backend.explore_web import create_app
from backend.provenance import attach_source_md5, source_md5
from test_explore_web import png

DETAIL = {"status": "recognized", "object": "车票", "label": "小孔", "bbox": [.1, .2, .1, .1]}
SOURCE = attach_source_md5({
    "title": "车票如何检票？", "author": "测试作者", "url": "https://www.zhihu.com/question/1/answer/2",
    "evidence": "测试证据",
})
EXPLANATION = {"status": "matched", "kind": "science", "text": "测试讲述", "narration": "zhida", "query": "纸车票 小孔", "source": SOURCE}


def point_body(selection=1, x=.5, **updates):
    return {"version": 1, "selection": selection, "request_id": str(selection), "x": x, "y": .3, **updates}


def sse_events(text):
    events = []
    for block in text.rstrip("\n").split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


class ExploreSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        token = (await self.client.post("/api/explore/session")).json()["token"]
        self.auth = {"Authorization": "Bearer " + token}
        self.image = png()
        await self.upload(1)
        self.inspect = AsyncMock(return_value=DETAIL)
        self.explain = AsyncMock(return_value=EXPLANATION)
        self.images = patch("backend.explore_routes.inspect_detail", self.inspect)
        self.answers = patch("backend.explore_routes.explain_detail", self.explain)
        self.images.start()
        self.answers.start()

    async def asyncTearDown(self):
        self.images.stop()
        self.answers.stop()
        self.app.state.sessions.close()
        await self.client.aclose()

    async def upload(self, version):
        return await self.client.post("/api/explore/image", files={"file": ("demo.png", self.image)},
                                      headers=self.auth, data={"version": str(version)})

    async def point(self, selection=1, x=.5, *, stream=False, **updates):
        path = "/api/explore/point/stream" if stream else "/api/explore/point"
        return await self.client.post(path, json=point_body(selection, x, **updates), headers=self.auth)

    @asynccontextmanager
    async def live_point(self, selection=1, interaction="direct", **updates):
        # HTTPX's ASGITransport buffers the whole response. Read ASGI messages
        # directly to test delivery while providers are blocked and to disconnect.
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        body = json.dumps(point_body(selection, interaction=interaction, **updates)).encode()
        incoming.put_nowait({"type": "http.request", "body": body})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "method": "POST", "path": "/api/explore/point/stream", "query_string": b"",
                 "headers": [(b"content-type", b"application/json"),
                             (b"authorization", self.auth["Authorization"].encode())]}
        request = asyncio.create_task(self.app(scope, incoming.get, outgoing.put))

        async def next_event():
            chunk = await asyncio.wait_for(outgoing.get(), 3)
            self.assertEqual(chunk["type"], "http.response.body")
            if not chunk["body"] and not chunk.get("more_body"):
                return None
            event, = sse_events(chunk["body"].decode())
            return event

        try:
            start = await asyncio.wait_for(outgoing.get(), 3)
            self.assertEqual((start["type"], start["status"]), ("http.response.start", 200))
            headers = dict(start["headers"])
            self.assertEqual(headers[b"x-accel-buffering"], b"no")
            self.assertEqual(headers[b"content-type"].split(b";")[0], b"text/event-stream")
            yield next_event
        finally:
            incoming.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(request, 3)

    async def stop(self, selection):
        return await self.client.post("/api/explore/stop", json={"version": 1, "selection": selection},
                                      headers=self.auth)

    async def test_late_companion_framing_cannot_commit_after_new_image(self):
        entered = asyncio.Event()

        async def late(**kwargs):
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return "这是旧图。", "旧图引导。"

        with patch("backend.agents.zhida_narrator.qwen_followup_available", return_value=True), patch(
                "backend.agents.zhida_narrator.generate_companion_framing", side_effect=late):
            old = asyncio.create_task(self.point(interaction="direct"))
            await asyncio.wait_for(entered.wait(), 2)
            session = self.app.state.sessions.lookup(self.auth["Authorization"])
            worker = session.run.task
            self.assertEqual((await self.upload(2)).status_code, 200)
            self.assertEqual((await old).status_code, 409)
            await asyncio.gather(worker, return_exceptions=True)
        self.assertIsNone(session.detail)
        self.assertIsNone(session.explanation)
        self.assertEqual(session.memory.photo_turns, [])
        self.assertEqual(session.first_tellings, {})

    async def test_memory_reset_cannot_be_undone_by_in_flight_answer(self):
        await self.point(interaction="direct")
        entered, release = asyncio.Event(), asyncio.Event()

        async def followup(*args, **kwargs):
            entered.set()
            await release.wait()
            return EXPLANATION

        self.explain.side_effect = followup
        old = asyncio.create_task(self.point(2, interaction="direct", question="它有什么用？"))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            reset = await self.client.post("/api/explore/memory", headers=self.auth, json={"reset": True})
            self.assertEqual(reset.status_code, 200)
        finally:
            release.set()
        self.assertEqual((await old).status_code, 200)
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        self.assertEqual(session.memory.photo_turns, [])
        self.assertEqual(session.memory.persona.total_turns, 0)
        self.assertIsNone(session.explanation)
        self.assertEqual(session.last_question, "")

    async def test_shared_deadline_releases_json_and_sse_before_provider_cleanup(self):
        entered, cleanup, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def blocked(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cleanup.set()
                await release.wait()
                return EXPLANATION

        self.explain.side_effect = blocked
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        with patch("backend.explore_routes._POINT_BUDGET", .15):
            try:
                first = asyncio.create_task(self.point(interaction="direct"))
                await asyncio.wait_for(entered.wait(), 2)
                worker = session.run.task
                stream, response = await asyncio.wait_for(asyncio.gather(
                    self.point(interaction="direct", stream=True), first), 2)
                await asyncio.wait_for(cleanup.wait(), 2)
                result = response.json()
                self.assertEqual(sse_events(stream.text)[-1], ("result", result))
                self.assertEqual((result["status"], result["detail"], result["sources"]),
                                 ("unavailable", DETAIL["label"], []))
                self.assertIn("再试一次", result["text"])
                self.assertFalse(worker.done())
                self.assertEqual(session.point_queue.running, 1)
                self.assertEqual(session.memory.photo_turns, [])
            finally:
                release.set()
        await asyncio.gather(worker, return_exceptions=True)
        self.assertEqual(session.point_queue.running, 0)
        self.assertIsNone(session.explanation)
        self.assertFalse(session.first_tellings)
        self.explain.side_effect = None
        self.assertEqual((await self.point(2, interaction="direct")).json()["status"], "ok")
        self.inspect.assert_awaited_once()

    async def test_timeout_in_vision_retries_without_making_up_a_label(self):
        async def blocked(*args, **kwargs):
            await asyncio.Future()

        self.inspect.side_effect = blocked
        with patch("backend.explore_routes._POINT_BUDGET", .05):
            response = await asyncio.wait_for(self.point(interaction="direct"), 2)
        result = response.json()
        self.assertEqual((result["status"], result["detail"], result["sources"]), ("unavailable", "", []))
        self.explain.assert_not_awaited()
        self.inspect.side_effect = None
        retry = await self.point(2, interaction="direct", question="再试一次")
        self.assertEqual(retry.json()["status"], "ok")

    async def test_deadline_retains_only_previous_grounding_for_voice_retry(self):
        async def blocked(*args, **kwargs):
            await asyncio.Future()

        await self.point(interaction="direct")
        self.explain.side_effect = blocked
        with patch("backend.explore_routes._POINT_BUDGET", .05):
            response = await asyncio.wait_for(self.point(2, interaction="direct", question="有什么用？"), 2)
        self.assertEqual(response.json()["status"], "unavailable")
        self.explain.side_effect = None
        retry = await self.point(3, interaction="direct", question="再试一次")
        self.assertEqual(retry.json()["status"], "ok")
        detail, question = self.explain.await_args.args
        self.assertEqual(question, "有什么用？")
        self.assertEqual(detail["previous_explanation"]["source"], SOURCE)
        self.inspect.assert_awaited_once()

    async def test_framing_yields_to_ready_evidence_near_deadline(self):
        with (patch("backend.explore_routes._POINT_BUDGET", .8),
              patch("backend.agents.zhida_narrator.qwen_followup_available", return_value=True),
              patch("backend.agents.zhida_narrator.generate_companion_framing") as framing):
            result = (await self.point(interaction="direct")).json()
        self.assertEqual((result["status"], result["sources"]), ("ok", [SOURCE]))
        framing.assert_not_awaited()

    async def test_retry_repeats_failed_followup_with_its_grounding(self):
        self.explain.side_effect = [
            EXPLANATION,
            {**EXPLANATION, "status": "unavailable", "source": None},
            EXPLANATION,
        ]
        await self.point(interaction="direct")
        failed = await self.point(2, interaction="direct", question="它以前是什么样的？")
        self.assertEqual(failed.json()["status"], "unavailable")
        retry = await self.point(3, interaction="direct", question="好的，请再试一次！")
        self.assertEqual(retry.json()["status"], "ok")
        detail, question = self.explain.await_args.args
        self.assertEqual(question, "它以前是什么样的？")
        self.assertEqual(detail["previous_explanation"]["source"], SOURCE)
        self.inspect.assert_awaited_once()

    async def test_same_pixel_reuses_measured_detail_and_other_pixels_start_fresh(self):
        self.inspect.return_value = {**DETAIL, "label": "花瓶", "object": "", "point_target": "object",
                                     "sub_detail": "花纹", "sub_detail_query": "花瓶的花纹",
                                     "point_hierarchy": True, "sub_detail_bbox": [.4, .2, .2, .2]}
        first = await self.point(interaction="direct")
        self.assertEqual(first.json()["detail"], "花瓶")
        repeat = await self.point(2, interaction="direct")
        self.assertEqual(repeat.json()["detail"], "花纹")
        self.assertEqual(repeat.json()["region"], [.4, .2, .2, .2])
        self.assertTrue(self.explain.await_args.args[0]["allow_owner_context"])
        self.inspect.assert_awaited_once()
        other = await self.point(3, x=.9, interaction="direct")
        self.assertEqual(other.json()["detail"], "花瓶")
        self.assertEqual(self.inspect.await_count, 2)

    async def test_only_a_matching_current_scan_button_can_choose_a_topic(self):
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        session.frame.hotspots = [dict(id="h1", x=.5, y=.3, label="茶壶")]
        click = await self.point(interaction="direct", hotspot_id="h1")
        self.assertEqual(click.json()["detail"], "茶壶")
        self.inspect.assert_not_awaited()
        self.assertEqual((await self.point(2, interaction="direct", hotspot_id="茶壶")).status_code, 422)
        for i, kw in enumerate([{}, dict(x=.6, hotspot_id="h1"), dict(hotspot_id="h2")], 2):
            other = await self.point(i, interaction="direct", **kw)
            self.assertEqual(other.json()["detail"], DETAIL["label"])
        self.assertGreaterEqual(self.inspect.await_count, 2)
        session.frame.hotspots = []
        stale = await self.point(5, interaction="direct", hotspot_id="h1")
        self.assertNotEqual(stale.json()["detail"], "茶壶")

    async def test_hierarchy_revisit_uses_current_depth_and_drill_preserves_owner(self):
        coarse = {**DETAIL, "object": "", "label": "饮料瓶", "point_hierarchy": True,
                  "sub_detail": "瓶盖", "sub_detail_query": "饮料瓶的瓶盖"}
        fine = {**DETAIL, "object": "饮料瓶", "label": "瓶盖", "point_hierarchy": True}
        self.inspect.side_effect = [coarse, fine]
        first = await self.point(interaction="direct")
        self.assertEqual(first.json()["sub_detail"], "瓶盖")
        drill = await self.point(2, interaction="direct", question="饮料瓶的瓶盖", rename=True)
        self.assertEqual(drill.json()["detail"], "瓶盖")
        self.assertNotIn("sub_detail", drill.json())
        self.assertEqual(self.explain.await_args.args[0]["object"], "饮料瓶")
        self.inspect.assert_awaited_once()
        revisit = await self.point(3, interaction="direct")
        self.assertEqual(revisit.json()["detail"], "瓶盖")
        self.assertIn("饮料瓶", self.inspect.await_args.kwargs["explored_objects"])
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        self.assertEqual(next(iter(session.frame.labels.values()))["label"], "饮料瓶")

    async def test_cached_telling_does_not_cross_from_camera_to_photo(self):
        with patch("backend.agents.zhida_narrator.qwen_followup_available", return_value=False):
            await self.point(interaction="direct", live_capture=True)
            await self.point(2, interaction="direct", live_capture=False)
        self.assertEqual([call.args[0]["live_capture"] for call in self.explain.await_args_list], [True, False])

    async def test_cached_telling_uses_new_context_and_updates_last_guide(self):
        qwen = "backend.agents.zhida_narrator"
        self.inspect.side_effect = [DETAIL, {**DETAIL, "label": "车票"}]
        first_guide, revisit_guide = "你觉得这个小孔有什么用？", "你想对比一下小孔和刚才的车票吗？"
        with patch(qwen + ".qwen_followup_available", return_value=True), patch(
                qwen + ".generate_companion_framing",
                side_effect=[("", first_guide), ("", "再仔细看看这张车票吧。"), ("", revisit_guide)]) as framing:
            first = await self.point(interaction="direct")
            await self.point(2, x=.75, interaction="direct")
            again = await self.point(3, interaction="direct")
        self.assertEqual(first.json()["guide"], first_guide)
        self.assertEqual(again.json()["guide"], revisit_guide)
        self.assertEqual(framing.await_args.kwargs["prev_item"], "车票")
        self.assertEqual(self.explain.await_count, 2)
        session = self.app.state.sessions.lookup(self.auth["Authorization"])
        self.assertIn(revisit_guide, session.memory.build_photo_context("小孔"))
        self.assertEqual(session.memory.persona.total_turns, 2)

    async def test_stream_delivers_each_stage_while_the_next_provider_is_blocked(self):
        vision, search, narration = asyncio.Event(), asyncio.Event(), asyncio.Event()
        leaf = {**DETAIL, "label": "树叶", "object": ""}
        hit = {"Title": "树叶观察笔记", "AuthorName": "阿禾", "ContentText": "有些树叶在秋天可能会变成红色。",
               "Url": "https://zhuanlan.zhihu.com/p/23"}

        async def inspect(*args, **kwargs):
            await vision.wait()
            return leaf

        async def search_posts(query):
            await search.wait()
            return [hit]

        async def narrate(**kwargs):
            await narration.wait()
            return "阿禾说，有些树叶秋天可能变红。"

        self.inspect.side_effect = inspect
        self.explain.side_effect = explanation.explain_detail
        with patch.object(explanation, "search_posts", side_effect=search_posts), patch.object(
                explanation, "narrate", side_effect=narrate):
            async with self.live_point() as next_event:
                self.assertEqual(await next_event(), ("stage", {"stage": "vision"}))
                vision.set()
                self.assertEqual(await next_event(), ("recognized", {"detail": "树叶", "region": leaf["bbox"]}))
                self.assertEqual(await next_event(), ("searching", {"query": "树叶"}))
                search.set()
                self.assertEqual(await next_event(), ("matched", {"author": "阿禾", "title": hit["Title"],
                                                                 "kind": "science",
                                                                 "source_md5": source_md5(hit)}))
                narration.set()
                event, result = await next_event()
                self.assertEqual((event, result["status"], result["sources"][0]["url"]), ("result", "ok", hit["Url"]))
                self.assertEqual(result["source_md5"], source_md5(hit))
                self.assertEqual(result["sources"][0]["source_md5"], source_md5(hit))
                self.assertIsNone(await next_event())

            await self.upload(2)  # Run the legacy request independently with the same image and providers.
            legacy = await self.point(version=2, interaction="direct")
            self.assertEqual(legacy.headers["content-type"], "application/json")
            self.assertEqual(legacy.json(), {**result, "version": 2})

    async def test_stream_cached_retry_revisit_and_followups(self):
        first = (await self.point(interaction="direct")).json()
        recognized = ("recognized", {"detail": DETAIL["label"], "region": DETAIL["bbox"]})
        for selection in (1, 2):
            cached = await self.point(selection, interaction="direct", stream=True)
            self.assertEqual(sse_events(cached.text), [recognized, ("result", {**first, "selection": selection})])
        self.inspect.assert_awaited_once()
        self.explain.assert_awaited_once()

        self.explain.side_effect = explanation.explain_detail
        with patch.object(explanation, "search_posts") as search, patch.object(
                explanation, "narrate", return_value="测试作者讲到了车票的小孔。") as narrate:
            followup = await self.point(3, interaction="direct", question="能换个说法吗？", stream=True)
            events = sse_events(followup.text)
            self.assertEqual(events[:-1], [recognized, ("matched", {"author": SOURCE["author"],
                                              "title": SOURCE["title"], "kind": EXPLANATION["kind"],
                                              "source_md5": SOURCE["source_md5"]})])
            self.assertEqual(events[-1][0], "result")
            self.assertEqual(events[-1][1]["text"], narrate.return_value)
            credit = await self.point(4, interaction="direct", question="谁写的？", stream=True)
            events = sse_events(credit.text)
            self.assertEqual(events[:-1], [recognized])
            self.assertEqual((events[-1][0], events[-1][1]["narration"]), ("result", "attribution"))
            narrate.assert_awaited_once()
            search.assert_not_awaited()
        self.inspect.assert_awaited_once()

    async def test_stream_rename_reports_confirmed_label_and_region(self):
        await self.point(interaction="direct")
        self.inspect.return_value = {**DETAIL, "label": "徽章", "method": "child_confirmed"}
        corrected = await self.point(2, interaction="direct", rename=True, question="徽章", stream=True)
        events = sse_events(corrected.text)
        self.assertEqual(events[:2], [("stage", {"stage": "vision"}),
                                      ("recognized", {"detail": "徽章", "region": DETAIL["bbox"]})])
        self.assertEqual((events[-1][0], events[-1][1]["detail"]), ("result", "徽章"))
        detail, question = self.explain.await_args.args
        self.assertNotIn("previous_explanation", detail)
        self.assertEqual(question, "")

    async def test_stream_superseded_during_vision_finishes_before_provider_cleanup(self):
        cancelled, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def inspect(path, x, *args, **kwargs):
            if x < .5:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release.wait()
                finally:
                    finished.set()
            return DETAIL

        self.inspect.side_effect = inspect
        try:
            async with self.live_point(x=.25) as next_event:
                self.assertEqual(await next_event(), ("stage", {"stage": "vision"}))
                current = await self.point(2, x=.8, interaction="direct")
                self.assertEqual(current.status_code, 200)
                await asyncio.wait_for(cancelled.wait(), 3)
                self.assertEqual(await next_event(), ("error", {"status": 409, "detail": "画面或指认已更新，请重新指一处。"}))
                self.assertIsNone(await next_event())
        finally:
            release.set()
        await asyncio.wait_for(finished.wait(), 3)
        self.explain.assert_awaited_once()

    async def test_superseded_json_request_can_return_while_native_cleanup_is_running(self):
        entered, release, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def inspect(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                await release.wait()
                cleaned.set()
            return DETAIL

        self.inspect.side_effect = inspect
        pending = asyncio.create_task(self.point(interaction="direct"))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            self.assertEqual((await self.stop(2)).status_code, 200)
            done, _ = await asyncio.wait([pending], timeout=.5)
            self.assertIn(pending, done)
            self.assertEqual(pending.result().status_code, 409)
            self.assertRegex(pending.result().headers["X-PointAtlas-Trace"], r"^[0-9a-f]{16}$")
            self.assertFalse(cleaned.is_set())
        finally:
            release.set()
            await pending
            await asyncio.wait_for(cleaned.wait(), 2)
        self.explain.assert_not_awaited()

    async def test_shutdown_drains_even_a_worker_detached_by_an_earlier_stop(self):
        entered, cleanup, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        leaving = asyncio.Event()

        async def inspect(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleanup.set()
                await release.wait()

        self.inspect.side_effect = inspect

        async def serve():
            async with self.app.router.lifespan_context(self.app):
                pending = asyncio.create_task(self.point(interaction="direct"))
                await asyncio.wait_for(entered.wait(), 2)
                await self.stop(2)
                self.assertEqual((await pending).status_code, 409)
                await asyncio.wait_for(cleanup.wait(), 2)
                leaving.set()

        server = asyncio.create_task(serve())
        try:
            await asyncio.wait_for(leaving.wait(), 2)
            done, _ = await asyncio.wait([server], timeout=.15)
            self.assertNotIn(server, done)
        finally:
            release.set()
            await asyncio.wait_for(server, 2)

    async def test_last_stream_disconnect_cancels_shared_worker_and_allows_retry(self):
        cancelled = asyncio.Event()

        async def inspect(*args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        self.inspect.side_effect = inspect
        async with self.live_point() as first:
            self.assertEqual(await first(), ("stage", {"stage": "vision"}))
            async with self.live_point() as retry:
                self.assertEqual(await retry(), ("stage", {"stage": "vision"}))
            self.assertFalse(cancelled.is_set())
            self.inspect.assert_awaited_once()
        self.assertTrue(cancelled.is_set())
        self.explain.assert_not_awaited()
        self.inspect.side_effect = None
        self.assertEqual((await self.point(interaction="direct")).json()["status"], "ok")
        self.assertEqual(self.inspect.await_count, 2)

    async def test_stream_retry_can_disconnect_while_json_request_still_needs_search(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def search_posts(query):
            entered.set()
            await release.wait()
            raise explanation.SearchUnavailable()

        self.explain.side_effect = explanation.explain_detail
        with patch.object(explanation, "search_posts", side_effect=search_posts) as search:
            pending = asyncio.create_task(self.point(interaction="direct"))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                async with self.live_point() as next_event:
                    self.assertEqual((await next_event())[0], "stage")
                    self.assertEqual((await next_event())[0], "recognized")
                    self.assertEqual(await next_event(), ("searching", {"query": search.await_args.args[0]}))
            finally:
                release.set()
                legacy = await asyncio.wait_for(pending, 3)
        self.assertEqual((legacy.status_code, legacy.json()["status"]), (200, "unavailable"))
        search.assert_awaited_once()
        self.inspect.assert_awaited_once()

    async def test_stream_worker_failure_matches_legacy_service_error(self):
        self.inspect.side_effect = RuntimeError("private provider detail")
        stream = await self.point(stream=True)
        legacy = await self.point()
        self.assertEqual((stream.status_code, legacy.status_code), (200, 503))
        self.assertRegex(legacy.headers["X-PointAtlas-Trace"], r"^[0-9a-f]{16}$")
        self.assertEqual(legacy.headers["X-PointAtlas-Trace"], stream.headers["X-PointAtlas-Trace"])
        self.assertEqual(sse_events(stream.text), [("stage", {"stage": "vision"}),
                         ("error", {"status": 503, "detail": legacy.json()["detail"]})])
        self.assertNotIn("private provider detail", stream.text)

    async def test_sync_explanation_callback_reports_each_real_query(self):
        seen = []

        def progress(event, data):
            seen.append((event, data))

        with patch.object(explanation, "search_posts", return_value=[]) as search:
            answer = await explanation.explain_detail({"status": "recognized", "label": "树叶"}, on_progress=progress)
        self.assertEqual(answer["status"], "no_match")
        self.assertEqual(search.await_count, 2)
        self.assertEqual(seen, [("searching", {"query": call.args[0]}) for call in search.await_args_list])

    async def test_concurrent_retry_is_one_search(self):
        first = (await self.point()).json()
        self.assertEqual((first["status"], first["options"], first["narration"]), ("clarify", ["小孔"], "none"))
        self.explain.assert_not_awaited()
        a, b = await asyncio.gather(self.point(2, question="小孔"), self.point(2, question="小孔"))
        self.assertEqual(a.json(), b.json())
        self.assertEqual(a.json()["sources"], [SOURCE])
        self.assertEqual(a.json()["source_md5"], SOURCE["source_md5"])
        self.assertEqual(a.json()["query"], EXPLANATION["query"])
        self.assertEqual(a.json()["mode"], "science")
        self.assertEqual(self.explain.await_count, 1)
        self.assertEqual((await self.point(2, x=.7)).status_code, 409)
        self.assertEqual((await self.point(2, request_id="other")).status_code, 409)
        self.assertEqual((await self.point(x=1.2)).status_code, 422)

    async def test_direct_click_and_retry_tell_once_then_accept_questions(self):
        first, retry = await asyncio.gather(self.point(interaction="direct"), self.point(interaction="direct"))
        self.assertEqual(first.json(), retry.json())
        self.assertEqual((first.json()["status"], first.json()["detail"], first.json()["sources"]),
                         ("ok", "小孔", [SOURCE]))
        self.assertEqual(first.json()["options"], [])
        self.assertTrue(self.inspect.await_args.kwargs["direct"])
        self.assertEqual(self.explain.await_count, 1)
        await self.point(2, interaction="direct", question="作者是谁？")
        self.assertEqual(self.explain.await_args.args[0]["previous_explanation"], EXPLANATION)
        self.assertEqual((await self.point(3, x=.4, interaction="direct", question="以前呢？")).status_code, 409)

    async def test_direct_click_does_not_promote_an_unlocated_neighbor(self):
        self.inspect.return_value = {**DETAIL, "status": "needs_confirmation", "candidates": ["头盔"]}
        answer = (await self.point(interaction="direct")).json()
        self.assertEqual((answer["status"], answer["detail"], answer["options"]), ("unclear", "", []))
        self.assertNotIn("头盔", answer["text"])
        self.explain.assert_not_awaited()

    async def test_direct_rename_starts_fresh_and_restores_on_new_upload(self):
        await self.point(interaction="direct")
        self.inspect.return_value = {**DETAIL, "label": "徽章", "method": "child_confirmed"}
        new_source = attach_source_md5({**SOURCE, "title": "徽章的设计"})
        self.explain.return_value = {**EXPLANATION, "source": new_source}
        corrected = (await self.point(2, interaction="direct", rename=True, question="徽章")).json()
        self.assertEqual((corrected["detail"], corrected["sources"]), ("徽章", [new_source]))
        context, question = self.explain.await_args.args
        self.assertEqual(question, "")
        self.assertNotIn("previous_explanation", context)
        await self.point(3, interaction="direct", question="它是做什么的？")
        self.assertEqual(self.explain.await_args.args[0]["previous_explanation"]["source"], new_source)
        reads = self.inspect.await_count
        first_frame_cache = self.inspect.await_args.kwargs["native_cache"]
        tapped_again = (await self.point(4, interaction="direct")).json()
        self.assertEqual((tapped_again["detail"], self.inspect.await_count), ("徽章", reads))
        await self.upload(2)
        self.assertEqual((await self.point(version=2, interaction="direct", rename=True,
                                           question="徽章")).json()["detail"], "徽章")
        self.assertIsNot(self.inspect.await_args.kwargs["native_cache"], first_frame_cache)
        self.assertEqual((await self.point(2, version=2, interaction="direct", rename=True)).status_code, 422)

    async def test_followup_retains_detail_and_new_point_starts_fresh(self):
        await self.point()
        await self.point(2, question="小孔")
        self.assertEqual((await self.point(3, question="以前呢？")).status_code, 200)
        context, question = self.explain.await_args.args
        self.assertEqual(context["previous_explanation"], EXPLANATION)
        self.assertEqual(question, "以前呢？")
        self.assertEqual(self.inspect.await_count, 1)
        self.assertEqual((await self.point(4, x=.2, question="这是什么？")).status_code, 200)
        self.assertEqual(self.inspect.await_count, 2)
        await self.point(5, x=.2, question="小孔")
        self.assertEqual(self.explain.await_count, 2)  # reused the first telling

    async def test_confirmation_selects_candidate(self):
        self.inspect.return_value = {**DETAIL, "status": "needs_confirmation",
                                     "candidates": ["车票小孔", "车票数字"], "prompt": "你指哪儿？"}
        first = (await self.point()).json()
        self.assertEqual((first["status"], first["options"]), ("clarify", ["车票小孔", "车票数字"]))
        self.explain.assert_not_awaited()
        confirmed = (await self.point(2, question="车票数字")).json()
        self.assertEqual(confirmed["detail"], "车票数字")
        self.inspect.assert_awaited_once()

    async def test_unsourced_followup_and_credit_keep_the_last_grounded_turn(self):
        await self.point()
        await self.point(2, question="小孔")
        self.explain.return_value = {**EXPLANATION, "status": "no_match", "source": None, "narration": "none"}
        self.assertEqual((await self.point(3, question="它是谁的？")).json()["status"], "no_match")
        self.explain.return_value = {**EXPLANATION, "narration": "attribution", "text": "作者署名"}
        await self.point(4, question="是谁写的？")
        self.assertEqual(self.explain.await_args.args[0]["previous_explanation"], EXPLANATION)
        self.explain.return_value = {**EXPLANATION, "narration": "excerpt", "text": "暂时只能读这段原文。"}
        await self.point(5, question="还能说得更简单吗？")
        await self.point(6, question="然后呢？")
        self.assertEqual(self.explain.await_args.args[0]["previous_explanation"], EXPLANATION)

    async def test_ocr_does_not_override_an_unrecognized_child_correction(self):
        await self.point()
        result = (await self.point(2, question="我不知道")).json()
        self.assertEqual(result["status"], "unclear")
        self.explain.assert_not_awaited()

    async def test_qwen_framing_cannot_prepend_unverified_facts_to_a_sourced_telling(self):
        self.explain.return_value = {**EXPLANATION, "narration": "qwen"}
        qwen = "backend.agents.zhida_narrator"
        with patch(qwen + ".qwen_followup_available", return_value=True), patch(
                qwen + ".generate_companion_framing", return_value=("这是小孔，已有一千年。", "还想看看哪里？")) as frame:
            result = (await self.point(interaction="direct")).json()
        self.assertFalse(frame.await_args.kwargs["need_intro"])
        self.assertEqual(result["text"], "这是小孔。测试讲述")
        self.assertNotIn("一千年", result["text"])
        self.assertEqual(result["guide"], "还想看看哪里？")

    async def test_qwen_first_telling_cache_retains_source_and_is_limited_to_one_image(self):
        self.explain.return_value = {**EXPLANATION, "narration": "qwen"}
        for selection in (1, 3):
            await self.point(selection)
            answer = (await self.point(selection + 1, question="小孔")).json()
            self.assertEqual(answer["narration"], "qwen")
            self.assertEqual(answer["sources"][0]["source_md5"], SOURCE["source_md5"])
        self.assertEqual(self.explain.await_count, 1)
        await self.upload(2)
        await self.point(1, version=2)
        await self.point(2, version=2, question="小孔")
        self.assertEqual(self.explain.await_count, 2)

    async def test_reconfirm_uses_private_cache_until_image_changes(self):
        for selection in (1, 3):
            await self.point(selection)
            answer = (await self.point(selection + 1, question="小孔")).json()
            self.assertEqual(answer["narration"], "zhida")
        self.assertEqual(self.explain.await_count, 1)
        await self.upload(2)
        await self.point(1, version=2)
        await self.point(2, version=2, question="小孔")
        self.assertEqual(self.explain.await_count, 2)

    async def test_each_confirmed_part_uses_its_own_visual_subject(self):
        self.inspect.return_value = {**DETAIL, "status": "needs_confirmation", "object":"杯子",
                                     "candidates":["杯子", "把手"], "candidate_objects":{"把手":"勺子"}}
        await self.point()
        await self.point(2, question="把手")
        self.assertEqual(self.explain.await_args.args[0]["object"], "勺子")

    async def test_unclear_and_child_provided_name(self):
        self.inspect.side_effect = [{"status": "unclear", "prompt": "换个角度，或告诉我名字。"}, {**DETAIL, "method": "child_confirmed"}]
        self.assertEqual((await self.point()).json()["status"], "unclear")
        self.assertEqual((await self.point(2, question="小孔")).json()["status"], "ok")
        self.assertEqual(self.inspect.await_args.args[-1], "小孔")

    async def test_unavailable_vision_keeps_manual_name_without_retake_guidance(self):
        self.inspect.side_effect = [
            {"status": "unclear", "vision_unavailable": True, "prompt": "请填写名称。"},
            {**DETAIL, "method": "child_confirmed"},
            {"status": "unclear", "photo_quality": "blurry", "prompt": "画面有点糊。"},
        ]
        failed = (await self.point(interaction="direct")).json()
        self.assertTrue(failed["vision_unavailable"])
        self.assertEqual(failed["text"], "请填写名称。")
        self.assertFalse(failed.get("guide"))
        self.explain.assert_not_awaited()
        named = (await self.point(2, interaction="direct", question="小孔", rename=True)).json()
        self.assertEqual(named["status"], "ok")
        self.assertNotIn("vision_unavailable", named)
        blurry = (await self.point(3, x=.8, interaction="direct")).json()
        self.assertNotIn("vision_unavailable", blurry)
        self.assertIn("放大", blurry["guide"])

    async def test_failed_confirmation_invites_a_new_view(self):
        self.inspect.return_value = {**DETAIL, "status": "needs_confirmation", "label": "",
                                     "candidates": ["剪票孔", "圆点"]}
        await self.point()
        answer = (await self.point(2, question="不知道")).json()
        self.assertEqual(answer["status"], "unclear")
        self.assertEqual(answer["options"], [])
        self.explain.assert_not_awaited()

    async def test_unmatched_and_outage_have_no_source(self):
        for index, status in enumerate(("no_match", "unavailable"), 1):
            self.explain.return_value = {**EXPLANATION, "status": status, "kind": "observation", "source": None}
            await self.point(index * 2)
            response = (await self.point(index * 2 + 1, question="小孔")).json()
            self.assertEqual((response["status"], response["sources"]), (status, []))

    async def test_late_result_after_new_frame_or_stop(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def late(*args, **kwargs):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass  # provider already finished and delivered late
            return EXPLANATION

        self.explain.side_effect = late
        for index, action in enumerate(("stop", "new_frame"), 1):
            entered.clear()
            await self.point(index * 3)
            pending = asyncio.create_task(self.point(index * 3 + 1, question="小孔"))
            await asyncio.wait_for(entered.wait(), 3)
            response = await (self.stop(index * 3 + 2) if action == "stop" else self.upload(2))
            self.assertEqual(response.status_code, 200)
            self.assertEqual((await pending).status_code, 409)
        self.assertEqual((await self.point(6, version=1)).status_code, 409)

    async def test_new_selection_cancels_slow_visual_model(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def inspect(path, x, y, hint):
            if x < .5:
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            return DETAIL

        self.inspect.side_effect = inspect
        old = asyncio.create_task(self.point(x=.25))
        await asyncio.wait_for(entered.wait(), 2)
        self.assertEqual((await self.point(2, x=.8)).status_code, 200)
        await asyncio.wait_for(cancelled.wait(), 2)
        self.assertEqual((await old).status_code, 409)

    async def test_new_selection_supersedes_in_flight_search(self):
        entered = asyncio.Event()

        async def first_slow(detail, question, on_progress=None):
            if question == "慢":
                entered.set()
                await asyncio.Event().wait()
            return EXPLANATION

        self.explain.side_effect = first_slow
        await self.point()
        await self.point(2, question="小孔")
        old = asyncio.create_task(self.point(3, question="慢"))
        await asyncio.wait_for(entered.wait(), 3)
        response = await self.point(4, x=.75)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await old).status_code, 409)
        self.assertEqual((await self.stop(1)).status_code, 409)


if __name__ == "__main__":
    unittest.main()
