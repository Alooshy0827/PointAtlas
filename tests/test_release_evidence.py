"""首音回环报告 / 0-1 判分 / 冷启动证据工具的最小回归。"""
import json
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import book_qa
from tools import measure_first_audio, score_first_audio_answers


class TestFirstAudioDryRun(unittest.TestCase):
    def test_dry_run_never_fakes_latency(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "plan.json"
            suite = Path(td) / "suite for audio.json"
            suite.write_text(json.dumps({"rows": [
                {"book": "test-book", "query_id": "a", "script_order": 2},
                {"book": "other-book", "query_id": "b", "script_order": 1},
                {"book": "test-book", "query_id": "c", "script_order": 1},
            ]}), encoding="utf-8")
            code = measure_first_audio.main([
                "--dry-run", "--book", "test-book", "--limit", "1",
                "--suite", str(suite),
                "--out", str(out)])
            self.assertEqual(code, 2)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["status"], "blocked_no_loopback")
            self.assertEqual(data["summary"]["total"], 1)
            self.assertEqual(data["summary"]["success"], 0)
            self.assertFalse(data["summary"]["audible_first_verified"])
            self.assertIsNone(data["summary"]["latency_ms_p50"])
            self.assertIsNone(data["summary"]["latency_ms_p95"])
            self.assertEqual(data["results"], [])
            replay = shlex.split(data["command"], posix=True)
            self.assertEqual(replay[replay.index("--suite") + 1], str(suite))
            self.assertEqual(replay[replay.index("--limit") + 1], "1")
            self.assertNotIn("--video-id", replay)


class TestEnglishAnswerFixes(unittest.TestCase):
    def _record(self, manifest):
        return {"book_id": "b", "language": "en",
                "video_id": "v", "index_path": "x"}

    def test_which_film_from_book_text(self):
        manifest = {"book_id": "b", "pages": [
            {"page_id": "p1", "page_kind": "body",
             "story_text": "Kung Fu Charlie"}]}
        with mock.patch.object(book_qa.book_store, "load_manifest",
                               return_value=manifest):
            out = book_qa.fast_answer(
                self._record(manifest), {"entities": [], "texts": []},
                "Which film?", language="en")
        self.assertEqual(out, "Kung Fu.")

    def test_what_is_it_uses_last_clicked_entity(self):
        out = book_qa.fast_answer(
            {"book_id": "b"}, {"entities": [], "texts": []},
            "What is it?", frame_time_ms=0, language="en",
            memory={"last_entity_name": "机器人"})
        self.assertEqual(out, "It is robot.")

    def test_snore_typo_fuzzy_gloss(self):
        out = book_qa.fast_answer(
            {"book_id": "b"}, {"entities": [], "texts": []},
            "单词snnore是什么意思？", language="zh")
        self.assertIn("打呼噜", out)

    def test_make_up_uses_book_text(self):
        manifest = {"book_id": "b", "pages": [
            {"page_id": "p1", "page_kind": "body",
             "story_text": "“花花，对不起！” 他们和好了。"}]}
        with mock.patch.object(book_qa.book_store, "load_manifest",
                               return_value=manifest):
            out = book_qa.fast_answer(
                self._record(manifest), {"entities": [], "texts": []},
                "Did they make up.", language="en")
        self.assertIn("Yes", out)


class TestFirstAudioScoring(unittest.TestCase):
    def test_zero_one_summary(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            suite = {"rows": [
                {"query_id": "b_1", "book": "b", "task_type": "qa",
                 "script_order": 1, "script_text": "Why?"},
                {"query_id": "b_2", "book": "b", "task_type": "playback",
                 "script_order": 2, "script_text": "暂停"},
            ]}
            key = {"b": {"b_1": {"expected": "因为下雨",
                                 "keywords": ["下雨"]}}}
            audio = {"results": [
                {"query_id": "b_1", "ok": True, "query": "Why?",
                 "answer": "因为下雨。", "latency_ms": 800},
                {"query_id": "b_2", "ok": True, "query": "暂停",
                 "answer": "好，先暂停。", "latency_ms": 400},
            ]}
            (td / "s.json").write_text(json.dumps(suite), encoding="utf-8")
            (td / "k.json").write_text(json.dumps(key), encoding="utf-8")
            (td / "a.json").write_text(json.dumps(audio), encoding="utf-8")
            out = td / "score.json"
            code = score_first_audio_answers.main([
                "--book", "b", "--first-audio", str(td / "a.json"),
                "--suite", str(td / "s.json"), "--key", str(td / "k.json"),
                "--out", str(out)])
            self.assertEqual(code, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["correct"], 2)
            self.assertEqual(data["qa_accuracy"], 1.0)
            self.assertEqual(data["rows"][0]["score"], 1)


if __name__ == "__main__":
    unittest.main()
