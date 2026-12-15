"""TTS 暖存与三级路由的回归测试。

铁律：
  1. 暖存休眠（未开 kokoro 引擎）时零副作用——不开线程、不写文件；
  2. 实时路径永远不被暖存阻塞（锁分离）；
  3. 失败有记忆，不无限重试；
  4. 覆盖目标文件必须原子（os.replace），失败只跳过不抛出。

Kokoro 真模型不进单测（174 MB 加载太重）：合成函数一律 mock，
只验证路由/排队/覆盖/清理这些纯逻辑。
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import tts_cpu as _tts_cpu
from backend.agents import tts_warm as W


def _fake_synth(text: str, out_path, voice: str = "",
                speed: float | None = None) -> None:
    """假的 Kokoro 合成：写一个足够大的伪 wav（>1000 B 让 lookup 认可）。"""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"RIFFfake" + b"\x00" * 2000)


class _WarmCase(unittest.TestCase):
    """每个用例独立的暖存目录 + kokoro 引擎环境。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="tts_warm_test_")
        self._dir = Path(self._tmp) / "warm"
        self._env = {
            "TTS_CPU_ENGINE": "kokoro",
            "TTS_WARM_DIR": str(self._dir),
            "TTS_WARM_MAX_MB": "50",
            "TTS_WARM_MAX_CHARS": "300",
            "POINTATLAS_TTS_WARM": "1",
        }
        patcher = mock.patch.dict(os.environ, self._env)
        patcher.start()
        self._patches = [patcher]
        # 权重检查 mock 成齐全（本机权重在不在不影响纯逻辑测试）
        p = mock.patch.object(_tts_cpu, "kokoro_available", return_value=True)
        p.start()
        self._patches.append(p)
        # 合成函数替换成假实现（worker 线程也用它）
        p = mock.patch.object(W, "_kokoro_synth", side_effect=_fake_synth)
        p.start()
        self._patches.append(p)
        # 重置模块状态，避免上一用例的队列/失败记忆泄漏
        W._queued.clear()
        W._failed.clear()
        while not W._queue.empty():
            W._queue.get_nowait()
            W._queue.task_done()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()


class TestGate(_WarmCase):

    def test_enabled_with_kokoro_engine(self):
        self.assertTrue(W.enabled())

    def test_disabled_without_kokoro_engine(self):
        os.environ.pop("TTS_CPU_ENGINE", None)
        self.assertFalse(W.enabled())

    def test_disabled_by_switch(self):
        os.environ["POINTATLAS_TTS_WARM"] = "0"
        self.assertFalse(W.enabled())

    def test_dormant_zero_side_effect(self):
        """休眠时不排队、不写文件、不开线程。"""
        os.environ.pop("TTS_CPU_ENGINE", None)
        self.assertEqual(0, W.submit_fixed(["你好呀"]))
        self.assertFalse(W.note("你好呀"))
        self.assertIsNone(W.lookup("你好呀"))
        self.assertTrue(W._queue.empty())


class TestKeyAndLookup(_WarmCase):

    def test_key_stable_and_distinct(self):
        k1 = W.key("同一段话")
        self.assertEqual(k1, W.key("同一段话"))
        self.assertNotEqual(k1, W.key("同一段话", voice="chaowen"))
        self.assertNotEqual(k1, W.key("同一段话", speed=1.2))
        self.assertNotEqual(k1, W.key("另一段话"))

    def test_lookup_miss_then_hit(self):
        self.assertIsNone(W.lookup("城堡搭好了"))
        k = W.key("城堡搭好了")
        p = W.path_for(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 2000)
        self.assertEqual(str(p), W.lookup("城堡搭好了"))

    def test_lookup_rejects_tiny_file(self):
        """<1 KB 的文件当成无效（写坏/占位）。"""
        k = W.key("太小的文件")
        p = W.path_for(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 10)
        self.assertIsNone(W.lookup("太小的文件"))


class TestQueueing(_WarmCase):

    def test_submit_fixed_enqueues_and_dedupes(self):
        n1 = W.submit_fixed(["第一句", "第二句"])
        self.assertEqual(2, n1)
        n2 = W.submit_fixed(["第一句", "第二句", "第三句"])
        self.assertEqual(1, n2)              # 只有新的一条入队

    def test_submit_skips_existing_warm(self):
        k = W.key("已在暖存")
        W.path_for(k).parent.mkdir(parents=True, exist_ok=True)
        W.path_for(k).write_bytes(b"x" * 2000)
        self.assertEqual(0, W.submit_fixed(["已在暖存"]))

    def test_submit_skips_oversize(self):
        self.assertEqual(0, W.submit_fixed(["字" * 400]))

    def test_worker_completes_job(self):
        W.submit_fixed(["排队后会被合成"])
        self.assertTrue(W.flush(timeout=10))
        self.assertIsNotNone(W.lookup("排队后会被合成"))
        self.assertEqual(0, W._queue.qsize())


class TestUpgrade(_WarmCase):

    def test_note_replaces_target_after_synth(self):
        target = Path(self._tmp) / "answer.wav"
        target.write_bytes(b"piper-version" + b"\x00" * 1900)
        self.assertTrue(W.note("这句刚用 piper 念过", str(target)))
        self.assertTrue(W.flush(timeout=10))
        self.assertIsNotNone(W.lookup("这句刚用 piper 念过"))
        # 目标文件被覆盖成"Kokoro 版本"（假合成的字节）
        self.assertEqual(b"RIFFfake", target.read_bytes()[:8])

    def test_note_hits_warm_immediately(self):
        k = W.key("暖存里已经有了")
        p = W.path_for(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"RIFFwarm" + b"\x00" * 2000)
        target = Path(self._tmp) / "now.wav"
        target.write_bytes(b"old")
        self.assertTrue(W.note("暖存里已经有了", str(target)))
        self.assertEqual(b"RIFFwarm", target.read_bytes()[:8])

    def test_note_skips_oversize(self):
        self.assertFalse(W.note("字" * 400))

    def test_failed_job_not_retried(self):
        def boom(*a, **k):
            raise RuntimeError("权重损坏")
        with mock.patch.object(W, "_kokoro_synth", side_effect=boom):
            W.note("会失败的句子")
            self.assertTrue(W.flush(timeout=10))
            self.assertFalse(W.note("会失败的句子"))  # 记忆了失败，不再排队


class TestWarmPage(_WarmCase):

    def _content(self):
        import types
        return types.SimpleNamespace(
            crowd=[{"text": "小熊为什么哭呀？"}, {"text": "后来怎么了？"}],
            objects=[{"name": "小狗", "description": "黄色的小狗"},
                     {"name": "积木", "description": "高高的积木城堡"}],
        )

    def test_warm_page_submits_crowd_and_sfx(self):
        n = W.warm_page(self._content())
        # 2 句 crowd + 小狗(叫) + 积木(不叫) = 4
        self.assertEqual(4, n)
        self.assertTrue(W.flush(timeout=10))
        self.assertIsNotNone(W.lookup("小熊为什么哭呀？"))
        self.assertIsNotNone(W.lookup("后来怎么了？"))

    def test_warm_page_matches_touch_format(self):
        """预生成句式必须与 scheduler touch 的构造逐字一致。"""
        from backend.agents import object_sfx
        c = self._content()
        W.warm_page(c)
        self.assertTrue(W.flush(timeout=10))
        # touch 第一次指到小狗时 decorate 会产出的句子：
        expected = object_sfx.decorate("小狗", "黄色的小狗", page_id="fresh")
        object_sfx.reset("fresh")
        self.assertIsNotNone(W.lookup(expected))

    def test_warm_page_dedupes_on_repeat(self):
        self.assertEqual(4, W.warm_page(self._content()))
        W.flush(timeout=10)
        self.assertEqual(0, W.warm_page(self._content()))  # 全部已在暖存


class TestPrune(_WarmCase):

    def test_prune_deletes_oldest_beyond_cap(self):
        # _max_mb 下限 5：两份 3 MB 共 6 MB 超 5 MB 上限，最旧的应被删
        os.environ["TTS_WARM_MAX_MB"] = "5"
        d = W.warm_dir()
        d.mkdir(parents=True, exist_ok=True)
        old = d / "old.wav"
        new = d / "new.wav"
        old.write_bytes(b"\x00" * (3 * 1024 * 1024))
        new.write_bytes(b"\x00" * (3 * 1024 * 1024))
        past = time.time() - 3600
        os.utime(old, (past, past))
        W._prune()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())


class TestIdleBackoff(_WarmCase):

    def test_worker_waits_after_live(self):
        W.mark_live()
        started = threading.Event()

        def spy(text, out_path, voice="", speed=None):
            started.set()
            _fake_synth(text, out_path, voice, speed)

        with mock.patch.object(W, "_kokoro_synth", side_effect=spy):
            W.submit_fixed(["让路测试"])
            t0 = time.monotonic()
            self.assertTrue(started.wait(10))
            elapsed = time.monotonic() - t0
            # 实时刚发生，worker 至少让出 IDLE_GAP_S 的大部分
            self.assertGreaterEqual(elapsed, W.IDLE_GAP_S - 0.3)


class TestSpeechContract(_WarmCase):
    """speech.speak_to_file 暖存命中必须把文件放到调用方要的路径。

    老调用方（_speak_answer / 分段合成）不理会返回值、只认自己传入的
    output_path——命中时若只回暖存路径，投影端会拿到一个不存在的文件。
    """

    def test_warm_hit_writes_output_path(self):
        from backend.agents import speech
        text = "这句在暖存里"
        k = W.key(text)
        p = W.path_for(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"RIFFwarm" + b"\x00" * 2000)
        out = Path(self._tmp) / "answer.wav"
        path, eng = speech.speak_to_file(text, out)
        self.assertEqual("warm", eng)
        self.assertTrue(Path(out).is_file(), "output_path 必须有文件")
        self.assertEqual(b"RIFFwarm", Path(path).read_bytes()[:8])

    def test_warm_hit_survives_copy_failure(self):
        """复制失败（如目录不可写）时退回暖存原路径，不能没声音。"""
        from backend.agents import speech
        text = "复制会失败的句子"
        k = W.key(text)
        p = W.path_for(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"RIFFwarm" + b"\x00" * 2000)
        # output_path 指向一个"文件"目录，copyfile 必失败
        bad_dir = Path(self._tmp) / "not_a_dir"
        bad_dir.mkdir()
        path, eng = speech.speak_to_file(text, bad_dir)
        self.assertEqual("warm", eng)
        self.assertEqual(str(p), path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
