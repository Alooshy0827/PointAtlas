"""种子库 + 试镜筛选（VIDEO_SCREENING）离线回归。

全程 mock：不碰 GPU / ComfyUI / 网络；OUTPUT_DIR 全部指到临时目录，
不污染真实 data/output。
"""
import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agents import seed_bank


class TestSeedBank(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._p = mock.patch.object(seed_bank, "OUTPUT_DIR", self.dir)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def test_record_and_good_seeds_recent_first(self):
        sig = seed_bank.config_sig(65, (512, 640), True)
        seed_bank.record(111, "p1", True, sig, drift=5.0)
        seed_bank.record(222, "p2", False, sig, drift=30.0)
        seed_bank.record(333, "p3", True, sig, drift=6.0)
        self.assertEqual(seed_bank.good_seeds(sig), [333, 111])

    def test_good_seeds_respect_sig(self):
        sig_a = seed_bank.config_sig(65, (512, 640), True)
        sig_b = seed_bank.config_sig(33, (512, 640), False)
        seed_bank.record(111, "p1", True, sig_a)
        self.assertEqual(seed_bank.good_seeds(sig_b), [])

    def test_pick_candidates_bank_first_then_stable(self):
        sig = seed_bank.config_sig(65, (512, 640), True)
        seed_bank.record(999, "p1", True, sig)
        img = self.dir / "page.jpg"
        img.write_bytes(b"fake-image-bytes")
        cands = seed_bank.pick_candidates(img, "提示词", sig, 3)
        self.assertEqual(cands[0], 999, "历史合格 seed 应排第一")
        self.assertEqual(len(cands), 3)
        self.assertEqual(len(set(cands)), 3, "候选不得重复")
        # 确定性：同图同词同库 → 同序
        self.assertEqual(cands,
                         seed_bank.pick_candidates(img, "提示词", sig, 3))

    def test_corrupt_file_tolerated(self):
        (self.dir / "_seed_bank.json").write_text("{not json", encoding="utf-8")
        sig = seed_bank.config_sig(65, (512, 640), True)
        self.assertEqual(seed_bank.good_seeds(sig), [])
        # 仍能写入重建
        seed_bank.record(1, "p", True, sig)
        self.assertEqual(seed_bank.good_seeds(sig), [1])

    def test_cap_and_stats(self):
        sig = seed_bank.config_sig(65, (512, 640), True)
        for i in range(seed_bank._MAX_RECORDS + 10):
            seed_bank.record(i, "p", i % 2 == 0, sig)
        st = seed_bank.stats()
        self.assertEqual(st["records"], seed_bank._MAX_RECORDS)
        self.assertEqual(st["by_sig"][sig]["n"], seed_bank._MAX_RECORDS)


class TestScreeningFlow(unittest.TestCase):
    """scheduler._page_video_run 的试镜筛选行为（全 mock，不落真实文件）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "page_src.jpg").write_bytes(b"fake")  # image_path 用

    def tearDown(self):
        self._tmp.cleanup()

    def _content(self):
        return types.SimpleNamespace(
            safety={"book": {"safe": True}}, video_index=[],
            image_path=str(self.dir / "page_src.jpg"),
            text="小和尚挑水。", scene="山路上", characters=[{"name": "小和尚"}],
            objects=[], action="挑水", emotion="平静", prev_page_id="",
            video_prompt="")

    def _run_page_video(self, gen_side_effect, qa_side_effect,
                        screening=True, attempts_env="3", wan14=True):
        import backend.scheduler as sch
        from backend.agents import (seed_bank, video_comfy, video_qa,
                                    video_router, vlm_story)

        pid = "test_screen_page"
        calls = []

        def fake_gen(image, prompt, audio, out, prefer, seed=None,
                     frames=None, mux=True):
            calls.append({"seed": seed, "frames": frames, "prefer": prefer,
                          "out": Path(out).name})
            # R04：生成产物必须先真实存在，才能走质检后发布/拒绝。
            Path(out).write_bytes(b"x" * 4096)
            return str(out)

        qa_calls = []

        def fake_check(path):
            qa_calls.append(Path(path).name)
            return qa_side_effect(Path(path).name)

        saved = []
        patches = [
            mock.patch.object(sch, "OUTPUT_DIR", self.dir),
            mock.patch.object(seed_bank, "OUTPUT_DIR", self.dir),
            mock.patch.dict(os.environ,
                            {"VIDEO_SCREENING": "1" if screening else "0"}),
            mock.patch.object(sch, "_VIDEO_MAX_ATTEMPTS", int(attempts_env)),
            mock.patch.object(sch.cache, "get", return_value=self._content()),
            mock.patch.object(sch.cache, "put", return_value=None),
            mock.patch.object(sch, "_image_short_long", return_value=(600, 800)),
            mock.patch.object(sch.page_text_clean, "enabled", return_value=False),
            mock.patch.object(sch.page_motion, "enabled", return_value=False),
            mock.patch.object(vlm_story, "generate_motion_prompt",
                              new=mock.AsyncMock(return_value="小和尚挥手。")),
            mock.patch.object(sch.content_safety, "check_text",
                              return_value=types.SimpleNamespace(safe=True,
                                                                 reason="")),
            mock.patch.object(video_comfy, "wan14_available",
                              return_value=wan14),
            mock.patch.object(video_comfy, "wan14_lora_ready", return_value=True),
            mock.patch.object(video_comfy, "video_size_for",
                              return_value=(512, 640)),
            mock.patch.object(video_router, "generate_page_video",
                              side_effect=fake_gen),
            mock.patch.object(video_qa, "check", side_effect=fake_check),
            mock.patch.object(video_qa, "save_verdict",
                              side_effect=lambda *a, **k: saved.append((a, k))),
            mock.patch.object(sch.video_index, "build",
                              new=mock.AsyncMock(return_value=[])),
        ]
        for p in patches:
            p.start()
        try:
            res = asyncio.run(sch.Scheduler().page_video(pid))
        finally:
            for p in patches:
                p.stop()
        return res, calls, qa_calls, saved

    def test_screen_pass_seed_used_for_full_render(self):
        """第 2 个候选确认段合格 → 全量出片必须用该 seed。"""
        # 调用序：cand1-A(17f) → cand1-B(33f) → cand2-A → cand2-B → 全量
        screen_qas = iter([
            {"ok": True, "drift": 9.0, "motion": 1.1, "frames": 17},   # c1 A 不硬拒
            {"ok": False, "drift": 25.0, "motion": 3.0, "frames": 33},  # c1 B 拒
            {"ok": True, "drift": 4.0, "motion": 1.0, "frames": 17},   # c2 A
            {"ok": True, "drift": 5.0, "motion": 1.2, "frames": 33},   # c2 B 合格
        ])

        def qa(name):
            if name.endswith("_screen.mp4"):
                return next(screen_qas)
            return {"ok": True, "drift": 6.0, "motion": 1.3, "frames": 65}

        res, calls, qa_calls, saved = self._run_page_video(None, qa)
        screens_a = [c for c in calls if c["frames"] == 17]
        screens_b = [c for c in calls if c["frames"] == 33]
        fulls = [c for c in calls if c["frames"] is None]
        self.assertEqual(len(screens_a), 2, "两个候选都应过段 A")
        self.assertEqual(len(screens_b), 2, "段 A 未硬拒的都应进段 B")
        self.assertEqual(len(fulls), 1)
        self.assertEqual(fulls[0]["seed"], screens_b[1]["seed"],
                         "全量必须复用确认段合格的 seed")
        self.assertIsNone(fulls[0]["frames"], "全量不得带试镜帧数")
        self.assertTrue(res.get("video_path"))
        # 种子库应记下：2×(A+B) 试镜 + 1 次全量
        bank = json.loads((self.dir / "_seed_bank.json").read_text("utf-8"))
        stages = [r["stage"] for r in bank["records"]]
        self.assertEqual(stages, ["screen17", "screen33",
                                  "screen17", "screen33", "full"])

    def test_all_screen_fail_falls_back_to_lowest_drift(self):
        """试镜全不合格：不硬否决，取 drift 最低候选全量，最终 QA 把关。"""
        # cand1 段 A 即硬拒（drift 30 > 28 硬线）→ 不烧确认段；
        # cand2/cand3 段 A 不硬拒但段 B 拒 → 取确认段 drift 最低的 cand2。
        screen_qas = iter([
            {"ok": False, "drift": 30.0, "motion": 4.0, "frames": 17},  # c1 A 硬拒
            {"ok": True, "drift": 8.0, "motion": 1.0, "frames": 17},    # c2 A
            {"ok": False, "drift": 20.0, "motion": 3.0, "frames": 33},  # c2 B 拒
            {"ok": True, "drift": 9.0, "motion": 1.1, "frames": 17},    # c3 A
            {"ok": False, "drift": 26.0, "motion": 3.5, "frames": 33},  # c3 B 拒
        ])

        def qa(name):
            if name.endswith("_screen.mp4"):
                return next(screen_qas)
            return {"ok": True, "drift": 8.0, "motion": 1.4, "frames": 65}

        res, calls, _, _ = self._run_page_video(None, qa)
        screens_a = [c for c in calls if c["frames"] == 17]
        screens_b = [c for c in calls if c["frames"] == 33]
        fulls = [c for c in calls if c["frames"] is None]
        self.assertEqual(len(screens_a), 3, "候选耗尽才停")
        self.assertEqual(len(screens_b), 2, "硬拒的 cand1 不得进确认段")
        self.assertEqual(fulls[0]["seed"], screens_b[0]["seed"],
                         "应取确认段 drift 最低（cand2，20.0）的候选")

    def test_screening_disabled_by_flag(self):
        """VIDEO_SCREENING=0：无试镜调用，seed=None（走 stable_seed 默认）。"""
        def qa(name):
            return {"ok": True, "drift": 6.0, "motion": 1.2, "frames": 65}

        res, calls, qa_calls, _ = self._run_page_video(None, qa,
                                                       screening=False)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["seed"])
        self.assertFalse(any(n.endswith("_screen.mp4") for n in qa_calls))

    def test_screening_skipped_when_wan14_unavailable(self):
        """wan14 不可用（其余路线不支持帧数覆盖）：直接全量，不试镜。"""
        def qa(name):
            return {"ok": True, "drift": 6.0, "motion": 1.2, "frames": 65}

        res, calls, qa_calls, _ = self._run_page_video(None, qa, wan14=False)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["seed"])
        self.assertFalse(any(n.endswith("_screen.mp4") for n in qa_calls))


if __name__ == "__main__":
    unittest.main()
