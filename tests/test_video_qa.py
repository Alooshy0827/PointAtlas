"""生成后质量门禁：drift 判据、不可读放行、判定结果复用。

阈值不是拍脑袋定的——实测五段 81 帧视频：
    p011（合格）       drift 5.37
    p010（版式推平）   drift 20.04
    p008（角色重绘）   drift 35.65
    p007（角色重绘）   drift 38.90 / 39.03
合格与不合格之间有近 4 倍差距，阈值取 12 两侧都留足余量。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import video_qa


class TestMeasure(unittest.TestCase):
    def test_measures_real_video(self):
        p = Path("data/output/story_page_final_14b.mp4")
        if not p.exists():
            self.skipTest("样片不在，跳过")
        m = video_qa.measure(p)
        self.assertEqual(m["frames"], 81)
        self.assertLess(m["drift"], 12)      # 合格样本应通过

    def test_missing_file_is_open_not_rejected(self):
        # 读不出来是"生成器出了岔子"，不是"片子质量差"：必须放行，
        # 否则编码器抖动会把能用的视频丢掉。
        r = video_qa.check("C:/definitely/not/here.mp4")
        self.assertTrue(r["ok"])
        self.assertTrue(r["skipped"])


class TestVerdicts(unittest.TestCase):
    def test_good_sample_passes(self):
        p = Path("data/output/story_page_final_14b.mp4")
        if not p.exists():
            self.skipTest("样片不在，跳过")
        r = video_qa.check(p)
        self.assertTrue(r["ok"])

    def test_redrawn_sample_rejected(self):
        p = Path("data/output/test_p007_notext.mp4")
        if not p.exists():
            self.skipTest("失败样片不在，跳过")
        r = video_qa.check(p)
        self.assertFalse(r["ok"])
        self.assertIn("轻动效", r["reason"])

    def test_threshold_env_override(self):
        p = Path("data/output/story_page_final_14b.mp4")
        if not p.exists():
            self.skipTest("样片不在，跳过")
        # 两个阈值要一起压：只压 drift 的话，合格样本 motion 1.32 低于
        # MOTION_REJECT，仍会被放行（双条件判据的下半句）
        with mock.patch.object(video_qa, "DRIFT_REJECT", 1.0), \
             mock.patch.object(video_qa, "MOTION_REJECT", 0.5):
            r = video_qa.check(p)
        self.assertFalse(r["ok"])

    def test_low_motion_high_drift_is_accepted(self):
        """角色做完动作停在新位置：drift 高但逐帧很稳，不该判死。

        实测样本 p011 重生成版：drift 14.28、motion 1.22，画面完全正常，
        只是小和尚抬手后手没放回原位。早期只按 drift 判，把它误杀了。
        """
        p = Path("data/output/_rejected/e2e0p11_video.mp4")
        if not p.exists():
            self.skipTest("该样本已被清理，跳过")
        r = video_qa.check(p)
        self.assertGreater(r["drift"], 12)
        self.assertLess(r["motion"], 1.6)
        self.assertTrue(r["ok"])


class TestVerdictPersistence(unittest.TestCase):
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            video_qa.save_verdict(out, "pid1", {"ok": False, "drift": 33.0,
                                                "reason": "角色被重画"})
            got = video_qa.load_verdict(out, "pid1")
            self.assertIsNotNone(got)
            self.assertFalse(got["ok"])
            self.assertEqual(got["drift"], 33.0)
            self.assertEqual(got["page_id"], "pid1")

    def test_missing_verdict_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(video_qa.load_verdict(Path(td), "nope"))

    def test_broken_json_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "pid2_motion_qa.json").write_text("{not json", encoding="utf-8")
            self.assertIsNone(video_qa.load_verdict(out, "pid2"))


class TestSchedulerGate(unittest.IsolatedAsyncioTestCase):
    """不合格判定的复用与重试语义。

    单次失败不等于这页做不了：同一张图换 seed 可能从"崩"变"合格"，
    所以 attempts 未用尽时应当重试，用尽才判死并降级。
    """

    async def _run_with_verdict(self, attempts: int, page_id: str = "p9"):
        import shutil
        from backend import scheduler
        from backend.agents.retrieval import PageContent

        bad = Path("data/output/test_p007_notext.mp4")
        if not bad.exists():
            self.skipTest("失败样片不在，跳过")

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            gen_out = out_dir / "gen_fresh.mp4"
            shutil.copy(bad, gen_out)        # 用真实不合格视频冒充生成结果
            content = PageContent(page_id=page_id, text="小甲龙破壳",
                                  image_path=str(src),
                                  safety={"book": {"safe": True}})
            (out_dir / f"{page_id}_motion_qa.json").write_text(
                json.dumps({"ok": False, "drift": 39.0, "attempts": attempts,
                            "reason": "画面与原页差异过大，已改用轻动效"},
                           ensure_ascii=False), encoding="utf-8")

            sched = scheduler.Scheduler()
            with mock.patch.object(scheduler, "OUTPUT_DIR", out_dir), \
                 mock.patch.object(scheduler.cache, "get", return_value=content), \
                 mock.patch.object(scheduler.cache, "put"), \
                 mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                                   new=mock.AsyncMock(return_value="小甲龙抬头")), \
                 mock.patch("backend.agents.video_router.generate_page_video",
                            return_value=str(gen_out)) as gen:
                res = await sched.page_video(page_id)
        return res, gen

    async def test_retry_when_attempts_left(self):
        """attempts 还没用尽：换 seed 再试一次，这次仍不合格则记到第 2 次。"""
        res, gen = await self._run_with_verdict(attempts=1)
        gen.assert_called_once()              # 关键：确实又调了生成器
        self.assertTrue(res.get("degraded"))
        # 重试也要带新 seed，否则"重试"只是复现同一张坏图
        _, kwargs = gen.call_args
        self.assertIsNotNone(kwargs.get("seed"))

    async def test_no_retry_after_attempts_exhausted(self):
        """attempts 用尽（默认 3 次）：不再烧卡，直接降级。"""
        from backend.scheduler import _VIDEO_MAX_ATTEMPTS
        res, gen = await self._run_with_verdict(attempts=_VIDEO_MAX_ATTEMPTS)
        gen.assert_not_called()
        self.assertTrue(res["degraded"])
        self.assertIn("轻动效", res["reason"])

    async def test_generated_but_rejected_is_quarantined(self):
        """生成出来了但不合格：移入 _rejected 留证，主链路降级，且判定落盘。"""
        import shutil
        from backend import scheduler
        from backend.agents.retrieval import PageContent

        bad_sample = Path("data/output/test_p007_notext.mp4")
        if not bad_sample.exists():
            self.skipTest("失败样片不在，跳过")

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            src = out_dir / "src.jpg"
            src.write_bytes(b"\xff\xd8\xff")
            # 注意不能用 {page_id}_video.mp4 这个名字：那是 scheduler 的缓存路径，
            # 会先命中"已缓存且可播"分支直接返回，根本走不到门禁。
            fake = out_dir / "gen_fresh.mp4"
            shutil.copy(bad_sample, fake)     # 用真实失败样片冒充生成结果
            content = PageContent(page_id="p11", text="小甲龙破壳",
                                  image_path=str(src),
                                  safety={"book": {"safe": True}})

            sched = scheduler.Scheduler()
            with mock.patch.object(scheduler, "OUTPUT_DIR", out_dir), \
                 mock.patch.object(scheduler.cache, "get", return_value=content), \
                 mock.patch.object(scheduler.cache, "put"), \
                 mock.patch.object(scheduler.vlm_story, "generate_motion_prompt",
                                   new=mock.AsyncMock(return_value="小甲龙抬头张望")), \
                 mock.patch("backend.agents.video_router.generate_page_video",
                            return_value=str(fake)):
                res = await sched.page_video("p11")

            self.assertTrue(res["degraded"])
            self.assertIn("轻动效", res["reason"])
            rej = list((out_dir / "_rejected").glob("*.mp4"))
            self.assertEqual(len(rej), 1)     # 不合格片留证
            self.assertTrue((out_dir / "p11_motion_qa.json").exists())
            self.assertFalse(fake.exists())   # 不合格片不能留在取用路径上


if __name__ == "__main__":
    unittest.main()
