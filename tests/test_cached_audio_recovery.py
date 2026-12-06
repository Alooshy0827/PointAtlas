"""R05：缓存页缺配音时的有界恢复。

原缺陷：已有故事但 WAV 缺失的缓存页，两次请求都不提交任何 TTS 任务，
页面永久无声。修复后缓存命中只补 TTS（不重跑视觉/故事），同页同故事
只允许一个任务，失败按冷却退避，regen 后旧任务不能覆盖新配音。
"""
import asyncio
import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from backend import scheduler as sched_mod
from backend.agents.retrieval import PageContent

_DUMMY_WAV = b"RIFF" + b"\0" * 128


def _content(story: str = "故事一", page_id: str = "p_r05") -> PageContent:
    return PageContent(page_id=page_id, text="正文", story=story,
                       book_id="book:r05")


def _write_audio(text: str, path) -> tuple[str, str]:
    Path(path).write_bytes(_DUMMY_WAV)
    return str(path), "fake"


class CachedAudioRecoveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.out = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(sched_mod, "OUTPUT_DIR", self.out),
            mock.patch.object(sched_mod.book_memory, "session_prev",
                              return_value=""),
            mock.patch.object(sched_mod.book_memory, "touch"),
            mock.patch.object(sched_mod.cache, "get"),
            mock.patch.object(sched_mod.cache, "put"),
        ]
        mocks = [p.start() for p in self._patches]
        self.cache_get = mocks[3]

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _speech(self, side_effect):
        return mock.patch("backend.agents.speech.speak_to_file",
                          side_effect=side_effect)

    async def _wait_started(self, started: dict, key: str, timeout: float = 5.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not started.get(key):
            if asyncio.get_running_loop().time() > deadline:
                self.fail(f"TTS 未启动：{key}")
            await asyncio.sleep(0.01)

    def _wav(self, page_id: str = "p_r05") -> Path:
        return self.out / f"{page_id}.wav"

    def _meta(self, page_id: str = "p_r05") -> dict:
        return json.loads(
            (self.out / f"{page_id}.wav.meta.json").read_text(encoding="utf-8"))

    async def test_cache_hit_without_wav_submits_one_tts(self):
        """已有故事、无 WAV：缓存命中补一次 TTS，之后能取到音频。"""
        content = _content()
        self.cache_get.return_value = content
        calls = []

        def speak(text, path):
            calls.append(text)
            return _write_audio(text, path)

        with self._speech(speak), \
             mock.patch.object(sched_mod.orchestrator, "PagePipeline") as pipe:
            sched = sched_mod.Scheduler()
            res1 = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertTrue(res1["cached"])
            self.assertTrue(res1["audio_pending"])
            self.assertIsNone(res1["audio_path"])
            task = sched.tasks["audio:p_r05"]
            await task
            await asyncio.sleep(0.05)

            res2 = await sched.process_page("page.jpg", page_id="p_r05")

        self.assertEqual(res2["audio_path"], str(self._wav()))
        self.assertFalse(res2["audio_pending"])
        self.assertEqual(calls, ["故事一"], "同页缺配音只应提交一次合成")
        self.assertFalse(sched.tasks, "完成后任务表不应残留")
        pipe.assert_not_called()  # 缓存恢复不得重跑视觉/故事

    async def test_failed_tts_cools_down_then_recovers(self):
        """第一次合成失败后进入冷却；冷却结束再次访问能恢复。"""
        content = _content()
        self.cache_get.return_value = content
        calls = []

        def flaky(text, path):
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError("tts temporarily down")
            return _write_audio(text, path)

        with self._speech(flaky):
            sched = sched_mod.Scheduler()
            await sched.process_page("page.jpg", page_id="p_r05")
            failed = sched.tasks["audio:p_r05"]
            await failed
            await asyncio.sleep(0.05)
            self.assertFalse(sched.tasks, "失败任务也应从任务表移除")

            cooling = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertEqual(cooling["audio_error"], "tts_cooldown")
            self.assertFalse(cooling["audio_pending"])
            self.assertEqual(len(calls), 1, "冷却期内不得再次合成")

            sched._audio_retry_at["p_r05"] = 0.0  # 冷却到期
            retry = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertTrue(retry["audio_pending"])
            await sched.tasks["audio:p_r05"]
            await asyncio.sleep(0.05)

            ready = await sched.process_page("page.jpg", page_id="p_r05")

        self.assertEqual(ready["audio_path"], str(self._wav()))
        self.assertEqual(len(calls), 2, "冷却后应允许一次新的尝试")

    async def test_concurrent_cache_hits_share_one_task(self):
        """多个同页请求并发命中缓存时只启动一次合成。"""
        content = _content()
        self.cache_get.return_value = content
        gate = threading.Event()
        started = {}
        calls = []

        def slow(text, path):
            calls.append(text)
            started["go"] = True
            gate.wait(5)
            return _write_audio(text, path)

        with self._speech(slow):
            sched = sched_mod.Scheduler()
            r1 = await sched.process_page("page.jpg", page_id="p_r05")
            await self._wait_started(started, "go")
            r2 = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertTrue(r1["audio_pending"])
            self.assertTrue(r2["audio_pending"])
            self.assertEqual(
                [k for k in sched.tasks if k.startswith("audio:")],
                ["audio:p_r05"], "同页只允许一个在途音频任务")
            self.assertEqual(len(calls), 1)
            gate.set()
            await sched.tasks["audio:p_r05"]
            await asyncio.sleep(0.05)

        self.assertTrue(self._wav().is_file())

    async def test_old_story_task_cannot_overwrite_new_audio(self):
        """旧故事任务晚完成：不回写 WAV、不删除新任务条目。"""
        self.cache_get.return_value = _content("故事A")
        gates = {"故事A": threading.Event(), "故事B": threading.Event()}
        started = {}

        def speak(text, path):
            started[text] = True
            gates[text].wait(5)
            payload = (b"RIFF" + b"A" * 128 if text == "故事A"
                       else b"RIFF" + b"B" * 128)
            Path(path).write_bytes(payload)
            return str(path), "fake"

        with self._speech(speak):
            sched = sched_mod.Scheduler()
            await sched.process_page("page.jpg", page_id="p_r05")
            await self._wait_started(started, "故事A")
            task_a = sched.tasks["audio:p_r05"]

            self.cache_get.return_value = _content("故事B")
            res_b = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertTrue(res_b["audio_pending"])
            await self._wait_started(started, "故事B")
            task_b = sched.tasks["audio:p_r05"]
            self.assertIsNot(task_a, task_b)

            gates["故事A"].set()
            await task_a
            await asyncio.sleep(0.05)
            self.assertIs(sched.tasks.get("audio:p_r05"), task_b,
                          "旧任务的 done 回调不得删除新任务")
            self.assertFalse(self._wav().exists(),
                             "旧故事线程不得发布过期配音")

            gates["故事B"].set()
            await task_b
            await asyncio.sleep(0.05)

        self.assertEqual(self._wav().read_bytes()[4:5], b"B")
        self.assertEqual(self._meta()["version"],
                         sched_mod.Scheduler._audio_version("故事B"))

    async def test_new_story_does_not_inherit_old_tts_cooldown(self):
        """F14：故事 A 的 TTS 失败冷却不能拖住新故事 B 的首次合成。"""
        self.cache_get.return_value = _content("故事A")
        calls = []

        def fail(text, path):
            calls.append(text)
            raise RuntimeError("tts temporarily down")

        with self._speech(fail):
            sched = sched_mod.Scheduler()
            await sched.process_page("page.jpg", page_id="p_r05")
            await sched.tasks["audio:p_r05"]
            await asyncio.sleep(0.05)

            cooling = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertEqual(cooling["audio_error"], "tts_cooldown")

            self.cache_get.return_value = _content("故事B")
            res_b = await sched.process_page("page.jpg", page_id="p_r05")
            self.assertTrue(res_b["audio_pending"], "新故事应立即建立任务")
            self.assertIsNone(res_b.get("audio_error"))
            await sched.tasks["audio:p_r05"]
            await asyncio.sleep(0.05)

        self.assertIn("故事B", calls)

    async def test_legacy_wav_without_meta_is_not_resynthesized(self):
        """旧数据没有版本 sidecar：按既有行为直接可用，不重复合成。"""
        content = _content()
        self.cache_get.return_value = content
        self._wav().write_bytes(_DUMMY_WAV)
        with self._speech(mock.Mock(side_effect=AssertionError("不应合成"))) as sp:
            sched = sched_mod.Scheduler()
            res = await sched.process_page("page.jpg", page_id="p_r05")

        self.assertEqual(res["audio_path"], str(self._wav()))
        self.assertFalse(res["audio_pending"])
        self.assertFalse(sched.tasks)
        sp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
