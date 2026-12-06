"""ContinuityAgent 与 PagePipeline 的多 Agent 协同。"""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import book_memory, continuity, orchestrator, vlm_story


class TestContinuity(unittest.IsolatedAsyncioTestCase):
    async def test_skips_without_context(self):
        out = await continuity.review("小和尚扶起乌龟。", "")
        self.assertTrue(out["skipped"])
        self.assertEqual(out["revised"], "小和尚扶起乌龟。")

    async def test_uses_revised_story(self):
        data = {"ok": False, "issues": ["上一页乌龟已经站起来"],
                "revised": "小和尚蹲下，轻轻摸了摸乌龟的壳。"}
        with mock.patch.object(continuity.vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value=data)):
            out = await continuity.review(
                "小和尚又把乌龟翻过来。", "第1页：乌龟已经站起来。",
                {"scene": "草地"})
        self.assertTrue(out["changed"])
        self.assertIn("摸了摸", out["revised"])

    async def test_bad_output_keeps_original(self):
        with mock.patch.object(continuity.vlm_story, "_call_llm",
                               new=mock.AsyncMock(return_value={"raw": "no json"})):
            out = await continuity.review(
                "原文故事。", "第1页：前情。", {})
        self.assertFalse(out["changed"])
        self.assertTrue(out["degraded"])
        self.assertEqual(out["revised"], "原文故事。")


class TestStoryLength(unittest.TestCase):
    def test_short_story_untouched(self):
        self.assertEqual(vlm_story.limit_story("小和尚扶起乌龟。"), "小和尚扶起乌龟。")

    def test_long_story_cut_at_sentence_end(self):
        text = "第一句。" * 80
        out = vlm_story.limit_story(text, max_chars=60)
        self.assertLessEqual(len(out), 60)
        self.assertTrue(out.endswith("。"))

    def test_long_story_without_punctuation(self):
        out = vlm_story.limit_story("很长" * 200, max_chars=40)
        self.assertLessEqual(len(out), 41)
        self.assertTrue(out.endswith("。"))


class TestPagePipeline(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_dir = book_memory.MEMORY_DIR
        book_memory.MEMORY_DIR = Path(self.tmp.name)

        self.kb = mock.Mock()
        self.kb.match_text.return_value = []
        self.kb.context_for_prompt.return_value = ""
        self.kb.get.return_value = None
        self._kb_patch = mock.patch.object(
            orchestrator.book_kb, "get_kb", return_value=self.kb)
        self._kb_patch.start()

        # 先造一本“读到第 1 页”的书
        mem = book_memory.resolve("", "p1", now=1900.0)
        book_memory.remember(
            mem, "p1", text="小和尚挑水。",
            story="小和尚挑着水桶上山，看见乌龟翻倒在地。",
            characters=[{"name": "小和尚", "desc": "灰色僧衣"},
                        {"name": "乌龟", "desc": "绿色小龟"}],
            now=1900.0)
        self._time_patch = mock.patch.object(
            book_memory.time, "time", return_value=2000.0)
        self._time_patch.start()

        self.vlm = mock.AsyncMock(return_value={
            "text": "小和尚蹲下来，看着乌龟。",
            "scene": "山坡草地",
            "characters": [{"name": "小和尚", "desc": "灰色僧衣"}],
            "objects": [{"name": "乌龟", "desc": "翻倒的乌龟",
                         "bbox": [0.4, 0.5, 0.2, 0.2]}],
            "action": "蹲下", "emotion": "关心",
        })
        self.story = mock.AsyncMock(return_value={
            "story": "小和尚蹲下，把乌龟扶了起来。",
            "parent_tip": "", "open_question": ""})
        self.review = mock.AsyncMock(return_value={"safe": True})
        self.cont = mock.AsyncMock(return_value={
            "ok": True, "issues": [], "changed": False, "skipped": False})
        self._patches = [
            mock.patch.object(orchestrator.vlm_story, "vlm_understand_page",
                              new=self.vlm),
            mock.patch.object(orchestrator.vlm_story, "generate_story",
                              new=self.story),
            mock.patch.object(orchestrator.vlm_story, "safety_review",
                              new=self.review),
            mock.patch.object(orchestrator.continuity, "review", new=self.cont),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._time_patch.stop()
        self._kb_patch.stop()
        book_memory.MEMORY_DIR = self._old_dir
        self.tmp.cleanup()

    async def test_pipeline_order_and_context(self):
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        agents = [s.agent for s in res.steps]
        self.assertEqual(agents, [
            "VisionAgent", "TextAgent", "MemoryAgent",
            "StoryAgent", "SafetyAgent", "ContinuityAgent", "MemoryAgent",
        ])
        kwargs = self.story.await_args.kwargs
        self.assertIn("第1页", kwargs["book_context"])
        self.assertIn("小和尚", kwargs["book_context"])
        self.assertEqual(res.book_id, "misc:p1")
        self.assertEqual(res.page_index, 2)
        self.assertEqual(res.prev_page_id, "p1")
        self.assertIn("扶了起来", res.story)

    async def test_ocr_text_anchors_merge_with_vlm_objects(self):
        from PIL import Image

        image_path = Path(self.tmp.name) / "page.png"
        Image.new("RGB", (100, 200), "white").save(image_path)
        rows = [{"text": "小和尚挑水",
                 "box": [(10, 20), (90, 20), (90, 40), (10, 40)]}]
        with mock.patch("backend.agents.ocr_text.available", return_value=True), \
             mock.patch("backend.agents.ocr_text.lines", return_value=rows):
            res = await orchestrator.PagePipeline().run(str(image_path), "p2")

        self.assertEqual(len(res.objects), 2)
        self.assertEqual(res.objects[0]["name"], "乌龟")
        self.assertEqual(res.objects[1]["kind"], "text")
        self.assertEqual(res.objects[1]["name"], "小和尚挑水")
        # 合并只扩充触控锚点，不把 OCR 行伪装成 VLM 物体送进故事提示词。
        page_info = self.story.await_args.args[0]
        self.assertEqual(page_info["objects"], [self.vlm.return_value["objects"][0]])
        merge_steps = [s for s in res.steps if s.action == "OCR+VLM 锚点合并"]
        self.assertEqual(len(merge_steps), 1)
        self.assertIn("1 个物体 + 1 行文字", merge_steps[0].note)

    async def test_ocr_runs_in_parallel_with_vision(self):
        """OCR 与视觉互不阻塞：视觉在 OCR 结束前就开始，不再白等。"""
        from PIL import Image

        image_path = Path(self.tmp.name) / "page.png"
        Image.new("RGB", (100, 200), "white").save(image_path)
        rows = [{"text": "小和尚挑水",
                 "box": [(10, 20), (90, 20), (90, 40), (10, 40)]}]
        marks: dict[str, float] = {}

        def slow_ocr(_path):
            marks["ocr_start"] = time.perf_counter()
            time.sleep(0.20)
            marks["ocr_end"] = time.perf_counter()
            return rows

        async def quick_vlm(_path, ocr_rows=None):
            marks["vlm_start"] = time.perf_counter()
            self.assertEqual(ocr_rows, [])      # 没等 OCR 结果就开始视觉
            return self.vlm.return_value

        with mock.patch("backend.agents.ocr_text.available", return_value=True), \
             mock.patch("backend.agents.ocr_text.lines", side_effect=slow_ocr), \
             mock.patch.object(orchestrator.vlm_story, "vlm_understand_page",
                               side_effect=quick_vlm):
            res = await orchestrator.PagePipeline().run(str(image_path), "p2")

        self.assertLess(marks["vlm_start"], marks["ocr_end"])
        self.assertEqual(len(res.objects), 2)   # 视觉物体 + OCR 文字锚点

    async def test_anchor_merge_rolls_back_with_guide_v2(self):
        from PIL import Image

        image_path = Path(self.tmp.name) / "page.png"
        Image.new("RGB", (100, 200), "white").save(image_path)
        rows = [{"text": "小和尚挑水",
                 "box": [(10, 20), (90, 20), (90, 40), (10, 40)]}]
        with mock.patch.object(orchestrator, "GUIDE_V2", False), \
             mock.patch("backend.agents.ocr_text.available", return_value=True), \
             mock.patch("backend.agents.ocr_text.lines", return_value=rows):
            res = await orchestrator.PagePipeline().run(str(image_path), "p2")

        self.assertEqual(res.objects, self.vlm.return_value["objects"])

    async def test_continuity_revision_is_applied(self):
        self.cont.return_value = {
            "ok": False, "issues": ["上一页已经扶起乌龟"],
            "changed": True,
            "revised": "小和尚蹲下，轻轻摸了摸乌龟的壳。",
        }
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertIn("摸了摸", res.story)
        self.assertTrue(res.safety["story"].get("continuity_revised"))
        self.assertTrue(res.continuity["changed"])

    async def test_normal_result_not_degraded(self):
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertFalse(res.degraded)

    async def test_degraded_flag_on_vlm_failure(self):
        # VisionAgent 没看清：degraded 必须随结果上报，调度层据此拒绝入缓存，
        # 否则下次翻到同一页直接命中空档案，指物永远没有锚点。
        self.vlm.side_effect = RuntimeError("vlm down")
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertTrue(res.degraded)
        self.assertEqual(res.objects, [])

    async def test_extras_flow_to_result(self):
        self.story.return_value = {
            "story": "小和尚扶起乌龟。",
            "parent_tip": "可以问问孩子小和尚的心情",
            "open_question": "你想怎么帮助乌龟呢",
        }
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertEqual(res.parent_tip, "可以问问孩子小和尚的心情")
        self.assertEqual(res.open_question, "你想怎么帮助乌龟呢")

    async def test_unsafe_extra_dropped_safe_kept(self):
        self.story.return_value = {
            "story": "小和尚扶起乌龟。",
            "parent_tip": "喜欢就加微信购买吧",     # 诱导消费，输出侧硬红线
            "open_question": "你觉得乌龟开心吗",
        }
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertEqual(res.parent_tip, "")
        self.assertEqual(res.open_question, "你觉得乌龟开心吗")

    async def test_extras_dropped_on_safety_rewrite(self):
        # 故事不安全 → 重写 → 仍不安全 → 兜底；搭车字段一律清空
        self.story.return_value = {
            "story": "不安全的故事。",
            "parent_tip": "可以问问孩子", "open_question": "你觉得呢",
        }
        self.review.return_value = {"safe": False}
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertEqual(res.parent_tip, "")
        self.assertEqual(res.open_question, "")
        self.assertTrue(res.safety["story"].get("fallback"))

    async def test_extras_empty_on_story_error(self):
        self.story.side_effect = RuntimeError("llm down")
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertEqual(res.parent_tip, "")
        self.assertEqual(res.open_question, "")
        self.assertTrue(res.story)        # 兜底故事仍在

    async def test_blocked_page_has_no_extras(self):
        self.vlm.return_value = {
            "text": "色情原文", "scene": "画面",
            "characters": [], "objects": [], "action": "", "emotion": "",
        }
        self.story.return_value = {
            "story": "不该被用到。", "parent_tip": "不该出现", "open_question": "不该出现",
        }
        res = await orchestrator.PagePipeline().run("page.jpg", "p2")
        self.assertTrue(res.blocked)
        self.assertEqual(res.parent_tip, "")
        self.assertEqual(res.open_question, "")
        self.story.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
