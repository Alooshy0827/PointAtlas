"""官方口径对齐：坐标映射、场景检索、文字指代、脚本必选、旁白覆盖。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import book_qa, interaction
from backend.agents import book_storyboard, book_video, video_targets
from backend.agents.retrieval import PageContent
from tools import import_official_suite


class TestCoordinatesAndNarration(unittest.TestCase):
    def test_content_rect_for_landscape_and_portrait_pages(self):
        # 中文官方页 1304×652（2:1）→ 1280×720 上下留黑
        r = book_video.content_rect(1304, 652, 1280, 720)
        self.assertAlmostEqual(r[0], 0.0, places=4)
        self.assertAlmostEqual(r[1], 40 / 720, places=4)
        self.assertAlmostEqual(r[2], 1.0, places=4)
        self.assertAlmostEqual(r[3], 640 / 720, places=4)
        # 英文官方页 414×612（2:3）→ 左右留黑
        r = book_video.content_rect(414, 612, 1280, 720)
        self.assertGreater(r[0], 0.3)
        self.assertAlmostEqual(r[1], 0.0, places=4)
        self.assertLess(r[2], 0.4)

    def test_storyboard_prefers_clean_story_text(self):
        manifest = {"book_id": "b", "source_language": "zh",
                    "pages": [{"page_id": "p1", "page_kind": "body",
                               "source_text_full": "正文。\n汉字源流\n甲骨文"}]}
        contents = {"p1": PageContent(
            page_id="p1", story="LLM 改写版",
            story_text="下雨了，小满和花花在家里搭积木。")}
        plan = book_storyboard.build_plan(manifest, contents, revision="r")
        narration = plan["shots"][0]["narration"]
        self.assertIn("搭积木", narration)
        self.assertNotIn("汉字源流", narration)
        self.assertNotIn("LLM 改写版", narration)

    def test_per_shot_silent_audio_is_not_ready(self):
        plan = {"coverage": {"missing": []}}
        info = {"duration_s": 120, "width": 1280, "height": 720,
                "fps": 24, "has_audio": True}
        check = book_video.validate_artifact(
            info, plan, per_shot={"s1": {"status": "ok", "audio": False}})
        self.assertFalse(check["ok"])
        self.assertTrue(any("缺旁白" in p for p in check["problems"]))


class TestIndexAndInteraction(unittest.TestCase):
    def _index(self):
        contents = {
            "p1": PageContent(
                page_id="p1", story_text="积木城堡没有倒。花花很生气。",
                objects=[{"name": "积木城堡", "desc": "九块积木搭的城堡",
                          "bbox": [0.5, 0.5, 0.1, 0.1]}],
                text_spans=[
                    {"text": "积木城堡", "bbox": [0.5, 0.5, 0.1, 0.1]},
                    {"text": "城堡", "bbox": [0.55, 0.5, 0.05, 0.1]},
                    {"text": "阅读指导", "bbox": [0.1, 0.9, 0.2, 0.05],
                     "aux": True},
                ])
        }
        timeline = [{
            "shot_id": "s1", "page_id": "p1", "source_page_ids": ["p1"],
            "start_ms": 0, "end_ms": 10000,
            "narration": "积木城堡没有倒。花花很生气。",
            "entities": ["积木城堡"], "texts": ["积木城堡", "城堡", "阅读指导"],
            "keywords": ["积木", "木城", "城堡", "生气", "吵架"],
            "content_rect": [0.2, 0.0, 0.6, 1.0],
            "kind": "body",
        }]
        return video_targets.build("b", {"shots": []}, contents, timeline,
                                   render_id="r", asset_sha256="s")

    def test_bbox_is_mapped_from_page_to_video(self):
        idx = self._index()
        ent = idx["entities"][0]
        box = ent["visible"][0]["bbox_xywh_norm"]
        self.assertAlmostEqual(box[0], 0.2 + 0.5 * 0.6, places=5)
        self.assertAlmostEqual(box[2], 0.1 * 0.6, places=5)

    def test_aux_text_is_not_indexed(self):
        idx = self._index()
        texts = [t["text"] for t in idx["texts"]]
        self.assertIn("积木城堡", texts)
        self.assertNotIn("阅读指导", texts)

    def test_scene_synonym_locates_angry_scene(self):
        idx = self._index()
        scene = video_targets.find_scene(idx, "找到两人吵架的画面")
        self.assertIsNotNone(scene)
        self.assertEqual(scene["scene_id"], "s1")

    def test_text_quote_and_referent(self):
        idx = self._index()
        mem = {}
        r1 = interaction.respond(idx, "查找“积木城堡”", language="zh",
                                 memory=mem)
        self.assertIn("积木城堡", r1["answer"])
        self.assertEqual(mem.get("last_text"), "积木城堡")
        r2 = interaction.respond(idx, "高亮这句话", language="zh", memory=mem)
        self.assertIn("积木城堡", r2["answer"])
        hl = [a for a in r2["actions"] if a["type"] == "highlight_text"][0]
        self.assertTrue(hl["box_xywh_norm"])

    def test_stop_jump_and_describe(self):
        idx = self._index()
        self.assertEqual(interaction.respond(idx, "结束播放")["actions"],
                         [{"type": "stop"}])
        jump = interaction.respond(idx, "跳到第30秒")
        self.assertIn({"type": "seek", "time_ms": 30000}, jump["actions"])
        desc = interaction.respond(idx, "描述这一帧", frame_time_ms=5000,
                                   language="zh")
        self.assertIn("积木城堡", desc["answer"])
        self.assertFalse(any(a["type"] == "seek" for a in desc["actions"]))

    def test_touch_prefers_object_over_single_char_text(self):
        idx = self._index()
        # 点在“城堡”二字上，但同位置有“积木城堡”对象，应返回对象。
        hit = interaction.touch(idx, 5000, [0.56, 0.55])
        self.assertTrue(hit["matched"])
        self.assertEqual(hit["kind"], "entity")
        self.assertIn("城堡", hit["name"])

    def test_clip_answer_keeps_first_sentence(self):
        text = "他们因为积木倒了而生气。后来他们又和好了。还有第三句。"
        out = book_qa.clip_answer(text, "zh", 20)
        self.assertIn("积木", out)
        self.assertLessEqual(len(out), 20)


class TestFrameTargets(unittest.TestCase):
    def test_apply_frame_hits_updates_visible_box(self):
        from backend.agents import frame_targets
        index = {"scenes": [{"scene_id": "s1"}],
                 "entities": [{"name": "积木城堡", "aliases": ["城堡"],
                               "visible": [{"shot_id": "s1",
                                            "bbox_xywh_norm": [0, 0, 0.1, 0.1]}]}]}
        hits = [{"scene_id": "s1", "time_ms": 1000,
                 "objects": [{"name": "积木城堡",
                              "bbox_xywh_norm": [0.2, 0.3, 0.1, 0.2]}]}]
        out = frame_targets.apply(index, hits)
        vis = out["entities"][0]["visible"][0]
        self.assertEqual(vis["bbox_xywh_norm"], [0.2, 0.3, 0.1, 0.2])
        self.assertEqual(vis["detected"], frame_targets.DETECT_VERSION)
        self.assertEqual(len(vis["track"]), 1)

    def test_iou_tracks_moving_object_and_ignores_jump(self):
        from backend.agents import frame_targets
        index = {"scenes": [{"scene_id": "s1"}],
                 "entities": [{"name": "小猫", "aliases": [],
                               "visible": [{"shot_id": "s1",
                                            "bbox_xywh_norm": [0, 0, 0.1, 0.1]}]}]}
        hits = [
            {"scene_id": "s1", "time_ms": 1000,
             "objects": [{"name": "小猫", "bbox_xywh_norm": [0.20, 0.2, 0.2, 0.2]}]},
            {"scene_id": "s1", "time_ms": 2000,
             "objects": [{"name": "小猫", "bbox_xywh_norm": [0.22, 0.2, 0.2, 0.2]}]},
            # 远跳（IoU=0）另起轨迹；最长轨迹仍是前两条
            {"scene_id": "s1", "time_ms": 3000,
             "objects": [{"name": "小猫", "bbox_xywh_norm": [0.75, 0.75, 0.1, 0.1]}]},
        ]
        out = frame_targets.apply(index, hits)
        vis = out["entities"][0]["visible"][0]
        self.assertEqual(len(vis["track"]), 2)
        self.assertEqual(vis["detected_time_ms"], 2000)
        self.assertAlmostEqual(vis["bbox_xywh_norm"][0], 0.21, places=6)
        # 播放时间取最近轨迹点；点击也按轨迹框命中，而不是静态中位框
        self.assertEqual(frame_targets.box_at(vis, 1900)[0], 0.22)
        self.assertEqual(frame_targets.iou([0, 0, 0.2, 0.2], [0, 0, 0.2, 0.2]), 1.0)

    def test_touch_uses_track_box_at_play_time(self):
        index = {"scenes": [], "texts": [], "entities": [{
            "entity_id": "e1", "name": "小猫", "aliases": [],
            "visible": [{"shot_id": "s1", "start_ms": 0, "end_ms": 10000,
                         "bbox_xywh_norm": [0.1, 0.1, 0.1, 0.1],
                         "track": [
                             {"time_ms": 1000, "bbox": [0.1, 0.1, 0.1, 0.1]},
                             {"time_ms": 5000, "bbox": [0.6, 0.6, 0.1, 0.1]},
                         ]}]}]}
        hit = interaction.touch(index, 5000, [0.65, 0.65])
        self.assertTrue(hit["matched"])
        self.assertEqual(hit["box_xywh_norm"], [0.6, 0.6, 0.1, 0.1])
        # 同一位置在 1 秒时不应命中（轨迹框还在左上）
        self.assertFalse(interaction.touch(index, 1000, [0.65, 0.65])["matched"])


class TestSentenceStreaming(unittest.TestCase):
    def test_split_zh_and_short_fragment_merge(self):
        from backend.agents import speech
        parts = speech.split_sentences("好。小满和花花一起搭积木城堡。")
        self.assertEqual(parts, ["好。小满和花花一起搭积木城堡。"])

    def test_split_en_sentences(self):
        from backend.agents import speech
        parts = speech.split_sentences("Happy birthday! This is a test.")
        self.assertEqual(parts, ["Happy birthday!", "This is a test."])

    def test_long_sentence_cut_at_comma(self):
        from backend.agents import speech
        text = "今天天气很好，小满和花花在客厅里一起搭积木城堡，" \
               "他们搭了很久很久终于完成了。"
        parts = speech.split_sentences(text, max_chars=24)
        self.assertTrue(len(parts) >= 2)
        self.assertTrue(all(len(p) <= 24 for p in parts))
        self.assertEqual("".join(parts), text)


class TestExtractiveAnswers(unittest.TestCase):
    def test_chinese_verb_question(self):
        manifest = {"book_id": "b", "pages": [
            {"page_id": "p1", "pdf_page_number": 1, "page_kind": "body",
             "story_text": "下雨了，小满和花花一起搭城堡。"}]}
        index = {"scenes": [], "entities": [], "texts": []}
        with mock.patch.object(book_qa.book_store, "load_manifest",
                               return_value=manifest):
            out = book_qa.fast_answer({}, index, "他们在搭什么？",
                                      language="zh")
        self.assertEqual(out, "他们在搭城堡。")

    def test_english_cause_answer(self):
        manifest = {"book_id": "b", "pages": [
            {"page_id": "p1", "pdf_page_number": 1, "page_kind": "body",
             "story_text": "The block castle fell down. Everyone is angry."}]}
        index = {"scenes": [{"scene_id": "s1", "page_ids": ["p1"],
                             "start_ms": 0, "end_ms": 5000,
                             "page_text": "The block castle fell down."}],
                 "entities": [], "texts": []}
        with mock.patch.object(book_qa.book_store, "load_manifest",
                               return_value=manifest):
            out = book_qa.fast_answer({}, index, "What happened?",
                                      frame_time_ms=1000, language="en")
        self.assertIn("castle", out.lower())

    def test_word_gloss(self):
        out = book_qa.fast_answer({}, {"scenes": [], "entities": [],
                                       "texts": []},
                                  "单词 snore 是什么意思？", language="zh")
        self.assertIn("打呼噜", out)


class TestOfficialScript(unittest.TestCase):
    def test_required_click_is_merged_into_parent_query(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = root / "绘本素材"
            base.mkdir()
            (base / "中文绘本01.pdf").write_bytes(b"%PDF-1.4\n")
            (base / "中文绘本01.txt").write_text(
                "01. 播放 （必选）\n"
                "02. 暂停\n"
                "    [点击] 点击积木城堡 | 暂停并展示城堡信息 （必选）\n"
                "03. 找到积木城堡\n", encoding="utf-8")
            folder = base / "中文绘本01"
            folder.mkdir()
            for name in ("01(必选).wav", "02.wav", "03.wav"):
                (folder / name).write_bytes(b"RIFF0000WAVE")
            out = root / "suite.json"
            m = import_official_suite.import_suite(base, out)
            self.assertEqual(m["summary"]["queries"], 3)
            self.assertEqual(m["summary"]["required"], 2)
            row2 = [r for r in m["rows"] if r["audio_number"] == 2][0]
            self.assertTrue(row2["has_click"])
            self.assertTrue(row2["click_required"])
            self.assertTrue(row2["required"])
            self.assertIn("积木城堡", row2["click_text"])


if __name__ == "__main__":
    unittest.main()
