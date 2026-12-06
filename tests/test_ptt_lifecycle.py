"""R08：PTT 生命周期必须回到「未录音」状态。

原缺陷：停止 PTT 后 `_ptt` 对象仍非空，常开监听把之后所有录音都当成
"还在按键说话"而丢弃；启动/停止异常与空录音也没有统一清理。
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from app import main as main_mod
from app import voice


class _FakeRecorder:
    available = True

    def __init__(self):
        self.started = 0
        self.stopped = 0
        self.fail_start = False
        self.fail_stop = False

    def start(self):
        self.started += 1
        if self.fail_start:
            raise RuntimeError("mic busy")

    def stop_to_file(self, path):
        self.stopped += 1
        Path(path).write_bytes(b"\0" * 64)
        if self.fail_stop:
            raise RuntimeError("stop boom")


class PttLifecycleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.cache = Path(self._tmp.name)
        self.dropped = []
        self.submitted = []
        self.rec = _FakeRecorder()
        self.stub = SimpleNamespace(
            args=SimpleNamespace(no_audio=False),
            _ptt=None,
            _ptt_active=False,
            listener=SimpleNamespace(drain=lambda: []),
            _asr_pending=False,
            _audio_last_t=100.0,
            calib_wizard=SimpleNamespace(active=False),
            drift=SimpleNamespace(active=False),
            _voice_hint=lambda *a, **k: None,
            _drop_audio=lambda p: self.dropped.append(p),
            _submit_voice=lambda p, **k: self.submitted.append(p),
            machine=SimpleNamespace(state=None, set_paused=mock.Mock()),
            video=SimpleNamespace(paused=False),
        )
        self._patches = [
            mock.patch.object(main_mod, "CACHE", self.cache),
            mock.patch.object(voice, "Recorder", return_value=self.rec),
            mock.patch.object(voice, "is_playing", return_value=False),
            mock.patch.object(voice, "short_playing", return_value=False),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _start(self):
        main_mod.App._start_ptt(self.stub)

    def _stop(self):
        main_mod.App._stop_ptt(self.stub)

    def _capture_after_guard(self):
        cap = voice.Captured("new.wav", self.stub._audio_last_t + 10.0,
                             self.stub._audio_last_t + 11.0)
        self.stub.listener = SimpleNamespace(drain=lambda: [cap])
        main_mod.App._poll_listener(self.stub, cap.end)

    def test_release_restores_always_on_capture(self):
        self._start()
        self.assertTrue(self.stub._ptt_active)
        # 录音期间重叠的 VAD 句子必须丢弃（避免同一句被 PTT 与常开各识别一次）
        overlap = voice.Captured("overlap.wav", 99.0, 101.0)
        self.stub.listener = SimpleNamespace(drain=lambda: [overlap])
        main_mod.App._poll_listener(self.stub, 101.0)
        self.assertEqual(self.dropped, ["overlap.wav"])
        self.assertEqual(self.submitted, [])

        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=10)):
            self._stop()
        self.assertFalse(self.stub._ptt_active)
        self.assertEqual(len(self.submitted), 1, "正常录音应提交一次 ASR")

        # 释放后的新句子不得再被当成 PTT 重叠而丢掉
        self._capture_after_guard()
        self.assertEqual(len(self.submitted), 2)

    def test_late_vad_capture_overlapping_ptt_is_dropped(self):
        """F11：PTT 结束后才送达、但与 PTT 区间重叠的同一句话不得重复识别。"""
        import time
        self._start()
        # 模拟真实按住说话：区间跨约 2 s（测试里 start/stop 是紧挨着执行的）。
        self.stub._ptt_t0 = time.perf_counter() - 2.0
        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=10)):
            self._stop()
        self.assertEqual(len(self.submitted), 1)
        start, end = self.stub._ptt_intervals[-1]

        late = voice.Captured("late.wav", start + 0.01, end + 0.5)
        self.stub.listener = SimpleNamespace(drain=lambda: [late])
        main_mod.App._poll_listener(self.stub, late.end)
        self.assertEqual(self.dropped[-1], "late.wav")
        self.assertEqual(len(self.submitted), 1, "重叠片段不得再次提交")

        fresh = voice.Captured("fresh.wav", end + 2.0, end + 3.0)
        self.stub.listener = SimpleNamespace(drain=lambda: [fresh])
        main_mod.App._poll_listener(self.stub, fresh.end)
        self.assertEqual(len(self.submitted), 2, "不重叠的新句仍要识别")

    def test_start_failure_leaves_inactive(self):
        self.rec.fail_start = True
        self._start()
        self.assertFalse(self.stub._ptt_active)
        self._stop()
        self.assertEqual(self.rec.stopped, 0, "未启动成功就不应尝试 stop")
        self.assertEqual(self.submitted, [])

    def test_stop_failure_leaves_inactive_and_reusable(self):
        self._start()
        self.rec.fail_stop = True
        self._stop()
        self.assertFalse(self.stub._ptt_active, "stop 异常也必须清理 active")

        self.rec.fail_stop = False
        self._start()
        self.assertTrue(self.stub._ptt_active, "异常后仍可再次按键")
        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=10)):
            self._stop()
        self.assertEqual(len(self.submitted), 1)

    def test_empty_recording_discards_and_allows_next_use(self):
        self._start()
        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=0)):
            self._stop()
        self.assertFalse(self.stub._ptt_active)
        self.assertEqual(len(self.dropped), 1)
        self.assertEqual(self.submitted, [])

        self._start()
        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=10)):
            self._stop()
        self.assertEqual(len(self.submitted), 1, "空录音后下一句仍可用")

    def test_key_repeat_starts_only_once(self):
        self._start()
        self._start()
        self._start()
        self.assertEqual(self.rec.started, 1, "按键重复不得反复重启录音")

    def test_stop_is_idempotent(self):
        self._start()
        with mock.patch("soundfile.info",
                        return_value=SimpleNamespace(frames=10)):
            self._stop()
            self._stop()
        self.assertEqual(self.rec.stopped, 1)
        self.assertEqual(len(self.submitted), 1)


if __name__ == "__main__":
    unittest.main()
