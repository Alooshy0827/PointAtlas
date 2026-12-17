"""Offline evaluation tests. Real frames, grading, search planning and source matching."""
import asyncio
import base64
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image

from backend.agents.native_cache import FrameVisionCache
from tools import eval_real_photos_e2e as ev


POINT = dict(split="real_blind", image="sample.png", kind="part", x="0.25", y="0.6",
             target="松果", accept="松果|松塔")
DETAIL = dict(status="recognized", label="松果", object="", method="point_name")
HIT = dict(Title="林间笔记", AuthorName="阿禾", ContentText="去年冬天，我在树林里捡到了一枚松果，表面覆着薄霜。",
           Url="https://zhuanlan.zhihu.com/p/23?ref=1&x=2")


class SelectionTests(unittest.TestCase):
    def test_combined_aliases_filter_and_global_limit(self):
        all_points, _ = ev.select_points(["dev", "holdout"], None, None)
        photos, _ = ev.select_points(["real_dev", "real_holdout"], None, None)
        excluded = {"field-notes.png", "city-map.png", "horse.png"}
        self.assertEqual({p["image"] for p in all_points} - {p["image"] for p in photos}, excluded)
        self.assertEqual(len(photos), sum(p["image"] not in excluded for p in all_points))
        union, _ = ev.select_points(["real_dev", "dev", "dev", "real_holdout", "holdout"], None, None)
        self.assertEqual(len(union), len(all_points))
        everyday, _ = ev.select_points(["everyday"], None, None)
        points, _ = ev.select_points(["everyday", "owner"], None, len(everyday) + 1)
        self.assertEqual(points[:-1], everyday)
        self.assertEqual(points[-1]["split"], "owner")
        selected, _ = ev.select_points(["real_dev", "holdout"], "horse.png", 1)
        self.assertEqual([p["image"] for p in selected], ["horse.png"])

    def test_blind_manifest_fetch_and_hash_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "real_blind_points.csv").write_text(
                ",".join(POINT) + "\n" + ",".join(POINT.values()) + "\n", encoding="utf-8")
            content = b"fixture"
            (root / "real_blind_sources.csv").write_text(
                f'image,sha256,url\nsample.png,{sha256(content).hexdigest()},https://example.test/photo\n',
                encoding="utf-8")
            with patch.object(ev.benchmark, "DATA", root):
                points, sources = ev.select_points(["real_blind"], None, None)
                self.assertEqual(points, [POINT])
                cache = root / "cache"
                with self.assertRaisesRegex(FileNotFoundError, "--fetch"):
                    ev.benchmark.get_image(sources["sample.png"], cache, False)
                with patch.object(ev.benchmark, "urlopen", return_value=BytesIO(content)) as fetch:
                    self.assertEqual(ev.benchmark.get_image(sources["sample.png"], cache, True), content)
                    ev.benchmark.get_image(sources["sample.png"], cache, True)
                    fetch.assert_called_once()
                (cache / "sample.png").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "Image changed"):
                    ev.benchmark.get_image(sources["sample.png"], cache, False)

    def test_invalid_selection_stops_before_starting_model(self):
        with patch.object(ev.point_vision, "local_model") as model, redirect_stderr(StringIO()):
            for options in (["--split", "unknown"], ["--split", "dev,"], ["--split", "dev", "--limit", "0"],
                            ["--split", "dev", "--image", "missing"], ["--split", "dev", "--throttle-s", "nan"],
                            ["--split", "dev", "--html", "out.json"]):
                with self.subTest(options=options), self.assertRaises(SystemExit):
                    ev.main(["--output", "out.json", *options])
            model.assert_not_called()


class GradingTests(unittest.TestCase):
    def test_bucket_precedence_and_exact_grading(self):
        cases = [
            ("blank", "unclear", "ocr", "", None, 0, 0, "correct_blank"),
            ("blank", "recognized", "pixels", "松果", "zhida", 1, 1, "false_hit_blank"),
            ("part", "needs_confirmation", "ocr", "", None, 0, 0, "ocr_shortcircuit"),
            ("part", "unclear", "pixels", "", None, 0, 0, "vision_miss"),
            ("part", "recognized", "point_name", "大松果", "zhida", 1, 1, "vision_wrong"),
            ("part", "recognized", "ocr", "松果", "unavailable", 2, 4, "zhihu_unavailable"),
            ("part", "recognized", "point_name", "松塔", "no_match", 2, 0, "zhihu_zero_hits"),
            ("part", "recognized", "point_name", "松塔", "no_match", 2, 4, "source_match_rejected"),
            ("part", "recognized", "point_name", "松塔", "no_match", 0, 0, "source_match_rejected"),
            ("part", "recognized", "point_name", "松塔", "excerpt", 2, 4, "success_excerpt"),
            ("part", "recognized", "ocr", "松果", "zhida", 1, 1, "success_zhida"),
            ("part", "recognized", "ocr", "松果", "qwen", 1, 1, "success_qwen"),
        ]
        for kind, status, method, label, outcome, calls, hits, expected in cases:
            with self.subTest(bucket=expected, calls=calls):
                detail = dict(status=status, label=label, method=method)
                answer = dict(status=outcome, narration="none") if outcome else None
                if outcome in ("qwen", "zhida", "excerpt"):
                    answer = dict(status="matched", narration=outcome)
                verdict = ev.benchmark.grade({**POINT, "kind": kind}, detail)
                stats = dict(search_calls=calls, raw_hit_count=hits)
                self.assertEqual(ev.failure_bucket(verdict, detail, answer, stats), expected)

    def test_summary_denominators_and_timings_are_independent_of_buckets(self):
        rows = []
        for i, (verdict, bucket, narration) in enumerate([
            ("correct", "success_zhida", "zhida"), ("correct", "success_excerpt", "excerpt"),
            ("wrong", "vision_wrong", "zhida"), ("miss", "vision_miss", None),
            ("false_hit", "false_hit_blank", "zhida"), ("correct_blank", "correct_blank", None),
        ], 1):
            rows.append(dict(image=str(i % 2), kind="blank" if i > 4 else "part", verdict=verdict,
                             failure_bucket=bucket, vision_s=i, total_s=2*i,
                             explain_s=i if narration else None, vision_calls=1, search_calls=int(bool(narration)),
                             explanation=dict(status="matched", narration=narration) if narration else None))
        summary = ev.summarize(rows)
        self.assertEqual(summary, {
            "points": 6, "images": 2, "positive_points": 4, "vision_accuracy": .5, "e2e_matched_rate": .5,
            "e2e_qwen_rate": 0, "e2e_zhida_rate": .25, "overall_matched_rate": .75, "vision_median_s": 3.5,
            "explain_median_s": 2.5, "total_median_s": 7, "total_p95_s": 12, "vision_calls": 6,
            "search_calls": 4, "failure_buckets": {r["failure_bucket"]: 1 for r in rows},
        })
        rejected = {**rows[0], "explanation": {"status": "no_match"}, "failure_bucket": "source_match_rejected"}
        with_rejection = ev.summarize([*rows, rejected])
        self.assertEqual(with_rejection["vision_accuracy"], 3 / 5)
        self.assertEqual(with_rejection["e2e_matched_rate"], 2 / 5)
        self.assertIsNone(ev.summarize(rows[-2:])["overall_matched_rate"])
        self.assertIsNone(ev.summarize(rows[-1:])["explain_median_s"])
        self.assertIsNone(ev.summarize([])["total_p95_s"])
        self.assertEqual(ev.summarize([{**rows[0], "total_s": i} for i in range(1, 21)])["total_p95_s"], 19)


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_throttle_spans_retries_errors_and_point_boundaries(self):
        first = [{"Title": "1"}, {"Title": "2"}]
        second = [{"Title": "3"}, {"Title": "4"}]
        search = AsyncMock(side_effect=[first, second, ev.explanation.SearchUnavailable()])
        meter = ev.SearchMeter(.4)
        clock = Mock()
        clock.perf_counter.side_effect = [10, 10.1, 11, 11.2, 12]
        with patch.object(ev.explanation, "search_posts", search), patch.object(ev, "time", clock), \
                patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep:
            with meter.point() as stats:
                self.assertIs(await ev.explanation.search_posts("第一次"), first)
                self.assertIs(await ev.explanation.search_posts("第二次"), second)
            self.assertEqual(stats, {"search_calls": 2, "search_queries": ["第一次", "第二次"],
                                     "raw_hit_count": 4, "raw_hit_titles": ["1", "2", "3"]})
            with meter.point() as next_stats, self.assertRaises(ev.explanation.SearchUnavailable):
                await ev.explanation.search_posts("下一点")
            self.assertEqual(next_stats, {"search_calls": 1, "search_queries": ["下一点"],
                                          "raw_hit_count": 0, "raw_hit_titles": []})
            self.assertIs(ev.explanation.search_posts, search)
            self.assertEqual(sleep.await_count, 2)
            self.assertAlmostEqual(sleep.await_args_list[0].args[0], .3)
            self.assertAlmostEqual(sleep.await_args_list[1].args[0], .2)


class CLITests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = root / "results" / "eval.json"
        self.html = root / "web" / "report.html"
        self.cache = root / "cache"
        self.cache.mkdir()
        self.model = self.enterContext(patch.object(ev.point_vision, "local_model", return_value=nullcontext()))
        self.enterContext(patch.object(ev.point_vision, "available", return_value=True))
        self.inspect = self.enterContext(patch.object(ev.object_detail, "inspect_detail", new_callable=AsyncMock))
        self.inspect.return_value = DETAIL
        self.search = self.enterContext(patch.object(ev.explanation, "search_posts", new_callable=AsyncMock))
        self.search.return_value = [HIT]
        self.narrate = self.enterContext(patch.object(ev.explanation, "narrate", new_callable=AsyncMock))
        self.narrate.return_value = "阿禾写过，作者在树林里捡到了一枚松果。"
        self.enterContext(redirect_stdout(StringIO()))
        # Three clicks over two pinned images. Use the actual CSV loader and frame preparation.
        self.enterContext(patch.object(ev.benchmark, "DATA", root))
        points = ["split,image,kind,x,y,target,accept,owner_accept",
                  "real_blind,a.png,object,0,0,松果,松果,松果",
                  "real_blind,a.png,part,1,1,松果的鳞片,鳞片,",
                  "real_blind,b.png,blank,0.5,0.5,空白,,"]
        sources = ["image,sha256,url"]
        for name, color in (("a.png", "white"), ("b.png", "black")):
            image = self.cache / name
            Image.new("RGB", (200, 120), color).save(image)
            sources.append(f"{name},{sha256(image.read_bytes()).hexdigest()},https://example.test/{name}")
        (root / "real_blind_points.csv").write_text("\n".join(points), encoding="utf-8")
        (root / "real_blind_sources.csv").write_text("\n".join(sources), encoding="utf-8")

    def run_cli(self, *extra):
        ev.main(["--split", "real_blind", "--cache", str(self.cache), "--output", str(self.output), *extra])
        return json.loads(self.output.read_text(encoding="utf-8"))

    def test_full_report_uses_production_matcher_and_preserves_wrong_label_narration(self):
        async def inspect(path, x, y, *, direct, native_cache):
            self.assertTrue(direct)
            self.assertIsInstance(native_cache, FrameVisionCache)
            with Image.open(path) as frame:
                self.assertEqual(frame.format, "JPEG")
            if x == .5:
                return dict(status="unclear", method="blank", label="")
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200))) as client:
                await client.post("http://localhost/v1/chat/completions")
            return DETAIL

        self.inspect.side_effect = inspect
        self.search.side_effect = [[{"Title": "<script>unsafe()</script>"}], [HIT], [HIT]]
        report = self.run_cli("--throttle-s", "0", "--html", str(self.html))
        first, wrong, blank = report["rows"]
        self.assertTrue(report["complete"])
        self.assertFalse(report["skip_zhida"])
        self.assertEqual(report["narration_provider"], "qwen")
        self.assertIsNone(report["zhida_model"])
        self.assertEqual(report["summary"]["e2e_qwen_rate"], .5)
        self.assertEqual([r["failure_bucket"] for r in report["rows"]],
                         ["success_qwen", "vision_wrong", "correct_blank"])
        self.assertEqual(first["owner_verdict"], "correct")
        self.assertEqual(first["search_queries"], ["松果", "松果 科普 特点"])
        self.assertEqual((first["raw_hit_count"], first["raw_hit_titles"]), (2, ["<script>unsafe()</script>", HIT["Title"]]))
        self.assertEqual(wrong["explanation"]["text"], self.narrate.return_value)
        self.assertEqual(wrong["explanation"]["source"]["url"], HIT["Url"])
        self.assertIsNone(blank["explanation"])
        self.assertEqual(blank["search_calls"], 0)
        self.assertEqual(self.narrate.await_count, 2)
        self.assertEqual((report["summary"]["vision_calls"], report["summary"]["search_calls"]), (2, 3))
        self.assertEqual((report["summary"]["e2e_matched_rate"], report["summary"]["overall_matched_rate"]), (.5, 1))
        caches = [call.kwargs["native_cache"] for call in self.inspect.await_args_list]
        self.assertIs(caches[0], caches[1])
        self.assertIsNot(caches[0], caches[2])
        self.model.assert_called_once()
        html = self.html.read_text(encoding="utf-8")
        self.assertNotIn("<script>", html)
        for value in ("&lt;script&gt;", HIT["Title"], HIT["AuthorName"], 'href="https://zhuanlan.zhihu.com/p/23?ref=1&amp;x=2"',
                      first["explanation"]["source"]["evidence"], self.narrate.return_value, "松果 科普 特点"):
            self.assertIn(value, html)
        crops = re.findall(r'data:image/jpeg;base64,([^"]+)', html)
        self.assertEqual(len(crops), 3)
        with Image.open(BytesIO(base64.b64decode(crops[0], validate=True))) as crop:
            self.assertEqual((crop.format, crop.size), ("JPEG", (256, 256)))
            # At annotation (0,0) the visible crosshair arms must be near the top left.
            pixels = (crop.getpixel((x, y)) for x in range(20) for y in range(20))
            self.assertTrue(any(g > r + 40 and g > b + 15 for r, g, b in pixels))

    def test_skip_zhida_keeps_search_evidence_and_attributed_excerpt(self):
        report = self.run_cli("--image", "a.png", "--limit", "1", "--skip-zhida")
        row, = report["rows"]
        self.assertEqual(report["throttle_s"], .4)
        self.assertTrue(report["skip_zhida"])
        self.assertEqual(row["failure_bucket"], "success_excerpt")
        self.assertEqual(row["explanation"]["narration"], "excerpt")
        for field in ("author", "evidence"):
            self.assertIn(row["explanation"]["source"][field], row["explanation"]["text"])
        self.assertEqual(report["summary"]["e2e_zhida_rate"], 0)
        self.search.assert_awaited_once_with("松果")
        self.narrate.assert_not_awaited()

    def test_search_outage_and_narrator_refusal_preserve_diagnostics(self):
        self.search.side_effect = [[HIT], [], ev.explanation.SearchUnavailable()]
        self.narrate.side_effect = ev.explanation.ZhidaInsufficient()
        first, wrong = self.run_cli("--limit", "2", "--throttle-s", "0")["rows"]
        self.assertEqual(first["failure_bucket"], "source_match_rejected")
        self.assertEqual(first["explanation"]["status"], "no_match")
        self.assertEqual(first["source_before_narration"]["title"], HIT["Title"])
        self.assertEqual(wrong["failure_bucket"], "vision_wrong")
        self.assertEqual(wrong["explanation"]["status"], "unavailable")
        self.assertEqual((wrong["search_calls"], wrong["raw_hit_count"]), (2, 0))

    def test_interrupted_run_keeps_complete_first_point_checkpoint(self):
        self.inspect.side_effect = [DETAIL, RuntimeError("second point interrupted")]
        with self.assertRaisesRegex(RuntimeError, "second point interrupted"):
            self.run_cli("--limit", "2")
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertFalse(report["complete"])
        self.assertEqual(report["planned_points"], 2)
        self.assertEqual(report["summary"]["points"], 1)
        self.assertEqual(report["rows"][0]["failure_bucket"], "success_qwen")
        self.assertFalse(self.output.with_suffix(".json.partial").exists())
        self.assertIs(ev.explanation.search_posts, self.search)
        self.assertIs(ev.explanation.narrate, self.narrate)


if __name__ == "__main__":
    unittest.main()
