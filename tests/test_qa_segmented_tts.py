"""分段合成（首句先出声）的契约测试。

要守住的语义：
  1. 开关关闭 / 没有音色 / 只有一句 → 走旧路径，一个字段都不多加；
  2. 开启后**同步只合成首段**就返回，其余段交给后台任务；
  3. 段路径**预先确定**，投影端拿到清单就能按顺序续播；
  4. 新一轮问答开始 → 上一轮的收尾任务自行放弃（不抢同一个 TTS 模型）；
  5. 任何一段失败都只是少声音，不能把问答打挂。

不跑真实 TTS：`speech.speak_to_file` 全程 mock。
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from backend import config as bconfig
from backend import scheduler as sched_mod

LONG_ANSWER = (
    "小和尚走进山谷，看见一条正在哭的小鱼。他蹲下来，轻轻问：“你为什么哭呀？”"
    "小鱼说：“我找不到妈妈了。”小和尚想了想，说：“我陪你一起找。”"
    "于是他们沿着溪水往前走，一直走到太阳落山，终于看见了鱼妈妈。")

SHORT_ANSWER = "这是小和尚。"


def _bare_scheduler() -> sched_mod.Scheduler:
    s = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
    s._audio_lock = threading.Lock()
    s._answer_cache = {}
    s._answer_cache_order = []
    s._answer_cache_max = 64
    s._seg_map = {}
    s._seg_map_order = []
    s._seg_map_max = 32
    s._seg_tasks = set()
    s._qa_gen = 0
    return s


class _SegBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out = Path(self._tmp.name)
        self.spoken: list[tuple[str, str]] = []

        patcher = mock.patch.object(sched_mod, "OUTPUT_DIR", self.out)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.sched = _bare_scheduler()

    def fake_tts(self, text, path, language="", speed=None, voice=None):
        self.spoken.append((str(text), str(path)))
        Path(path).write_bytes(b"RIFF0000")

    def patch_tts(self):
        p = mock.patch("backend.agents.speech.speak_to_file", self.fake_tts)
        p.start()
        self.addCleanup(p.stop)

    def set_switch(self, on: bool):
        p = mock.patch.object(bconfig, "QA_SEGMENT_TTS", on)
        p.start()
        self.addCleanup(p.stop)

    async def drain_tail(self):
        while self.sched._seg_tasks:
            await asyncio.gather(*list(self.sched._seg_tasks),
                                 return_exceptions=True)


class TestPlan(_SegBase):
    """规划层：什么时候该分段。"""

    def test_off_by_default_returns_empty_plan(self):
        self.set_switch(False)
        self.assertEqual([], self.sched._plan_segments(LONG_ANSWER, "chaowen"))

    def test_no_voice_never_segments(self):
        self.set_switch(True)
        self.assertEqual([], self.sched._plan_segments(LONG_ANSWER, ""))
        self.assertEqual([], self.sched._plan_segments(LONG_ANSWER, None))

    def test_short_text_single_segment(self):
        self.set_switch(True)
        self.assertLessEqual(len(self.sched._plan_segments(SHORT_ANSWER,
                                                          "chaowen")), 1)

    def test_long_text_multiple_segments(self):
        self.set_switch(True)
        segs = self.sched._plan_segments(LONG_ANSWER, "chaowen")
        self.assertGreaterEqual(len(segs), 2)
        self.assertEqual("".join(segs), LONG_ANSWER)

    def test_plan_failure_falls_back_to_no_split(self):
        self.set_switch(True)
        with mock.patch("backend.agents.sentences.split_segments",
                        side_effect=RuntimeError("boom")):
            self.assertEqual([], self.sched._plan_segments(LONG_ANSWER,
                                                           "chaowen"))


class TestSpeakAnswer(_SegBase):
    """合成层：只同步做首段。"""

    async def test_switch_off_uses_old_single_file_path(self):
        self.set_switch(False)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        self.assertEqual(1, len(self.spoken))
        self.assertEqual(LONG_ANSWER, self.spoken[0][0], "整段一次合成")
        self.assertIsNone(self.sched._segments_for(path))

    async def test_switch_on_synthesizes_first_segment_only_sync(self):
        self.set_switch(True)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        self.assertIsNotNone(path)
        self.assertEqual(1, len(self.spoken), "返回时只该合成了首段")
        self.assertNotEqual(LONG_ANSWER, self.spoken[0][0], "首段必须短于全文")
        self.assertTrue(Path(path).is_file())
        await self.drain_tail()

    async def test_segment_paths_are_preplanned(self):
        self.set_switch(True)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        plan = self.sched._segments_for(path)
        self.assertIsNotNone(plan)
        self.assertGreaterEqual(len(plan), 2)
        self.assertEqual(path, plan[0], "首项必须是已合成的首段")
        self.assertEqual(len(set(plan)), len(plan), "段路径不能重复")
        await self.drain_tail()

    async def test_tail_fills_every_segment(self):
        self.set_switch(True)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        plan = self.sched._segments_for(path)
        await self.drain_tail()
        for p in plan:
            self.assertTrue(Path(p).is_file(), f"缺段：{p}")
        self.assertEqual(len(plan), len(self.spoken))

    async def test_new_round_aborts_previous_tail(self):
        self.set_switch(True)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        plan = self.sched._segments_for(path)
        # 模拟孩子插话：新一轮分段合成开始
        self.sched._qa_gen += 1
        await self.drain_tail()
        missing = [p for p in plan[1:] if not Path(p).is_file()]
        self.assertTrue(missing, "上一轮的收尾段应当被放弃")
        self.assertEqual(1, len(self.spoken))

    async def test_tail_failure_does_not_raise(self):
        self.set_switch(True)
        calls = {"n": 0}

        def flaky(text, path, language="", speed=None, voice=None):
            calls["n"] += 1
            if calls["n"] > 1:
                raise RuntimeError("合成炸了")
            Path(path).write_bytes(b"RIFF0000")

        with mock.patch("backend.agents.speech.speak_to_file", flaky):
            path, _ = await self.sched._speak_answer(LONG_ANSWER,
                                                     voice="chaowen")
            await self.drain_tail()
        self.assertIsNotNone(path, "首段成功就不该让整轮失败")

    async def test_cache_hit_keeps_segment_mapping(self):
        """命中缓存时必须仍能查到段清单，否则投影端只会播首段（截断）。"""
        self.set_switch(True)
        self.patch_tts()
        path, _ = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        await self.drain_tail()
        plan = self.sched._segments_for(path)
        again, t = await self.sched._speak_answer(LONG_ANSWER, voice="chaowen")
        self.assertEqual(path, again)
        self.assertEqual(0.0, t)
        self.assertEqual(plan, self.sched._segments_for(again))

    async def test_first_segment_failure_returns_none(self):
        self.set_switch(True)

        def boom(text, path, language="", speed=None, voice=None):
            raise RuntimeError("TTS 挂了")

        with mock.patch("backend.agents.speech.speak_to_file", boom):
            path, _ = await self.sched._speak_answer(LONG_ANSWER,
                                                     voice="chaowen")
        self.assertIsNone(path, "首段失败按旧行为返回 None（降级为无声音）")


class TestSegmentsFor(_SegBase):
    """取段清单的容错：不能因为缺属性/空值炸掉整个响应。"""

    def test_empty_path_returns_none(self):
        self.assertIsNone(self.sched._segments_for(None))
        self.assertIsNone(self.sched._segments_for(""))

    def test_unknown_path_returns_none(self):
        self.assertIsNone(self.sched._segments_for("/nope.wav"))

    def test_missing_map_returns_none(self):
        s = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        self.assertIsNone(s._segments_for("/some.wav"))

    def test_remember_is_bounded(self):
        s = self.sched
        s._seg_map_max = 2
        for i in range(5):
            s._remember_segments(f"a{i}", [f"a{i}", f"b{i}"])
        self.assertEqual(2, len(s._seg_map))
        self.assertEqual(["a3", "a4"], list(s._seg_map))


if __name__ == "__main__":
    unittest.main(verbosity=2)
