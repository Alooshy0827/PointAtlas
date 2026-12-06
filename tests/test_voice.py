"""音频读写统一走 soundfile。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app import voice


class TestAudioIO(unittest.TestCase):
    def test_roundtrip(self):
        sr = 24000
        t = np.arange(int(sr * 0.2)) / sr
        data = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "tone.wav"
            voice.write_audio(path, data, sr)
            got, got_sr = voice.read_audio(path)
            self.assertEqual(got_sr, sr)
            self.assertAlmostEqual(voice.duration(path), 0.2, places=2)
            self.assertGreater(voice.rms(got), 0.05)
            self.assertLess(voice.rms(got), 0.1)


class TestWriteAudioAtomic(unittest.TestCase):
    def test_writes_via_part_then_commits(self):
        data = np.zeros(240, dtype=np.float32)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.wav"
            voice.write_audio(path, data, 24000)
            self.assertEqual(list(Path(d).glob("*.part")), [])
            got, sr = voice.read_audio(path)
        self.assertEqual(sr, 24000)
        self.assertEqual(len(got), 240)

    def test_failure_keeps_old_file_and_no_partial(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.wav"
            path.write_bytes(b"OLD-COMPLETE")
            with mock.patch.object(voice.sf, "write",
                                   side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    voice.write_audio(path, np.zeros(10, dtype=np.float32), 24000)
            self.assertEqual(path.read_bytes(), b"OLD-COMPLETE")
            self.assertEqual(list(Path(d).glob("*.part")), [])


class TestVAD(unittest.TestCase):
    def test_speech_after_calibration(self):
        vad = voice.VoiceActivity(factor=3.0, calibrate_s=0.1)
        silence = np.zeros(800, dtype=np.float32)
        for _ in range(8):
            vad.is_speech(silence)
        self.assertTrue(vad.calibrated)
        self.assertFalse(vad.is_speech(silence))
        loud = (0.2 * np.sin(np.linspace(0, 200, 800))).astype(np.float32)
        self.assertTrue(vad.is_speech(loud))


class TestListenerWorkerResilience(unittest.TestCase):
    """常开麦克风后台线程：单帧处理异常不能把线程弄死。"""

    def test_worker_survives_processing_error(self):
        lst = voice.AlwaysOnListener(samplerate=16000, out_dir=None)
        lst._denoise = None
        calls = {"n": 0}

        class FlakyVad:
            def is_speech(self, block):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("vad boom")
                return False

        lst.vad = FlakyVad()
        lst._running = False
        lst._frames.put((0.0, np.zeros(256, dtype=np.float32)))
        lst._frames.put((0.1, np.zeros(256, dtype=np.float32)))
        lst._worker()          # 不应把异常抛出来
        self.assertEqual(calls["n"], 2)


class TestUtteranceEmit(unittest.TestCase):
    """收句落盘：成功才入队；写失败要清掉半截文件，不能占着磁盘。"""

    def _emit(self, td, write):
        from collections import deque
        from unittest import mock

        lst = voice.AlwaysOnListener(samplerate=16000, out_dir=td)
        buf = deque([(0.0, np.full(16000, 0.2, dtype=np.float32))])
        with mock.patch.object(voice, "write_audio", side_effect=write):
            lst._emit(voice.Utterance(0.0, 0.4), buf)
        return lst

    def test_success_enqueues(self):
        with tempfile.TemporaryDirectory() as d:
            lst = self._emit(d, voice.write_audio)
            self.assertEqual(lst.queue.qsize(), 1)
            cap = lst.queue.get_nowait()
            self.assertTrue(Path(cap.path).exists())
            self.assertAlmostEqual(cap.start, 0.0)
            self.assertAlmostEqual(cap.end, 0.4)

    def test_write_failure_leaves_no_partial_file(self):
        def half_write(path, data, sr):
            Path(path).write_bytes(b"RIFFhalf")
            raise OSError("disk full")

        with tempfile.TemporaryDirectory() as d:
            lst = self._emit(d, half_write)
            self.assertEqual(lst.queue.qsize(), 0)
            self.assertEqual(list(Path(d).glob("utt_*.wav")), [])


class TestUtteranceSegmenter(unittest.TestCase):
    """常开模式切句：不碰麦克风，只喂"这一帧是否有人声"。"""

    def _feed(self, seg, speaking, t, frames):
        out = []
        for _ in range(frames):
            u = seg.push(speaking, t)
            if u is not None:
                out.append(u)
            t += seg.frame_s
        return out, t

    def test_speech_then_silence_emits_one_utterance(self):
        seg = voice.UtteranceSegmenter(min_speech_ms=350, silence_ms=700)
        out, t = self._feed(seg, True, 0.0, 15)      # 0.45 s 人声
        self.assertEqual(out, [])
        out, _ = self._feed(seg, False, t, 30)       # 0.9 s 静音
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].duration, 0.45, places=2)

    def test_short_noise_is_dropped(self):
        seg = voice.UtteranceSegmenter(min_speech_ms=350, silence_ms=700)
        out, t = self._feed(seg, True, 0.0, 5)       # 0.15 s：咳嗽/碰撞
        out2, _ = self._feed(seg, False, t, 30)
        self.assertEqual(out + out2, [])

    def test_long_speech_is_forced_cut(self):
        seg = voice.UtteranceSegmenter(min_speech_ms=350, silence_ms=700,
                                       max_utterance_s=1.0)
        out, _ = self._feed(seg, True, 0.0, 40)
        self.assertEqual(len(out), 1)
        self.assertGreaterEqual(out[0].duration, 0.95)
        self.assertLessEqual(out[0].duration, 1.1)

    def test_short_answer_kept_at_200ms(self):
        # 儿童短答“要/嗯”只有约 0.2 s，不能被当咳嗽丢掉
        seg = voice.UtteranceSegmenter(min_speech_ms=200, silence_ms=700)
        out, t = self._feed(seg, True, 0.0, 7)       # 0.21 s
        out2, _ = self._feed(seg, False, t, 30)
        self.assertEqual(len(out + out2), 1)

    def test_voiced_start_excludes_preroll(self):
        # start 带 0.3 s 预卷，voiced_start 必须是真正开口的那一帧
        seg = voice.UtteranceSegmenter(min_speech_ms=200, silence_ms=700,
                                       preroll_s=0.3)
        out, t = self._feed(seg, True, 10.0, 10)
        out2, _ = self._feed(seg, False, t, 30)
        u = (out + out2)[0]
        self.assertAlmostEqual(u.start, 10.0 - 0.3 - seg.frame_s, places=2)
        self.assertAlmostEqual(u.voiced_start, 10.0, places=2)

    def test_flush_keeps_enough_speech(self):
        seg = voice.UtteranceSegmenter(min_speech_ms=350, silence_ms=700)
        self._feed(seg, True, 0.0, 12)               # 0.36 s
        u = seg.flush(0.4)
        self.assertIsNotNone(u)
        self.assertFalse(seg.in_speech)

    def test_flush_drops_too_short(self):
        seg = voice.UtteranceSegmenter(min_speech_ms=350, silence_ms=700)
        self._feed(seg, True, 0.0, 4)
        self.assertIsNone(seg.flush(0.15))


class TestRecorderStreamLeak(unittest.TestCase):
    """按键重复/漏 KEYUP 会再次 start：旧流必须先 close，否则 PortAudio 泄漏。"""

    def test_double_start_closes_previous_stream(self):
        import sys
        import types
        from unittest import mock

        made = []

        class FakeStream:
            def __init__(self, **kw):
                self.stopped = False
                self.closed = False
                made.append(self)

            def start(self):
                pass

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_devices = lambda kind=None: {}
        fake_sd.InputStream = FakeStream

        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            r = voice.Recorder()
            self.assertTrue(r.available)
            r.start()
            r.start()                       # 第二次 start 必须先关旧流
            self.assertEqual(len(made), 2)
            self.assertTrue(made[0].stopped)
            self.assertTrue(made[0].closed)
            self.assertFalse(made[1].closed)
            r.stop()
            self.assertTrue(made[1].closed)


class TestAlwaysOnLifecycle(unittest.TestCase):
    """B05：常开监听创建/启动/停止失败都必须释放流并可再次启动。"""

    def _patch_sd(self, stream_cls):
        import sys
        import types
        from unittest import mock
        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_devices = lambda kind=None: {}
        fake_sd.InputStream = stream_cls
        return mock.patch.dict(sys.modules, {"sounddevice": fake_sd})

    def test_start_failure_closes_stream_and_resets(self):
        import tempfile
        from pathlib import Path

        made = []

        class BadStart:
            def __init__(self, **kw):
                self.closed = False
                made.append(self)

            def start(self):
                raise RuntimeError("device busy")

            def stop(self):
                pass

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as d, self._patch_sd(BadStart):
            lst = voice.AlwaysOnListener(samplerate=16000, out_dir=Path(d))
            with self.assertRaises(RuntimeError):
                lst.start()
            self.assertFalse(lst._running)
            self.assertIsNone(lst._stream)
            self.assertIsNone(lst._thread)
            self.assertTrue(made and made[0].closed)

    def test_stop_failure_still_closes_and_can_restart(self):
        import tempfile
        from pathlib import Path

        made = []

        class BadStop:
            def __init__(self, **kw):
                self.closed = False
                made.append(self)

            def start(self):
                pass

            def stop(self):
                raise RuntimeError("stop boom")

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as d, self._patch_sd(BadStop):
            lst = voice.AlwaysOnListener(samplerate=16000, out_dir=Path(d))
            lst.start()
            self.assertTrue(lst.stop() is True or lst._thread is None)
            self.assertTrue(made[0].closed)
            self.assertIsNone(lst._stream)
            # 可再次启动（新流）
            lst.start()
            self.assertIsNotNone(lst._stream)
            lst.stop()
            self.assertTrue(made[1].closed)


class TestShortChannelIsolation(unittest.TestCase):
    """短句/提示音必须走独立声道：挤占 music 会让故事/回答被误判"讲完了"。"""

    def test_play_short_does_not_touch_music(self):
        import sys
        import types
        from unittest import mock

        music = mock.MagicMock()
        music.get_busy.return_value = True        # 故事正在播
        channel = mock.MagicMock()
        mixer = mock.MagicMock()
        mixer.get_init.return_value = (24000, -16, 2)
        mixer.get_num_channels.return_value = 8
        mixer.music = music
        mixer.Channel.return_value = channel
        fake_pygame = types.ModuleType("pygame")
        fake_pygame.mixer = mixer

        with mock.patch.dict(sys.modules, {"pygame": fake_pygame}):
            voice._mixer_ok = None
            voice._short_ch = None
            try:
                with tempfile.TemporaryDirectory() as d:
                    p = Path(d) / "s.wav"
                    voice.write_audio(p, np.zeros(2400, dtype=np.float32), 24000)
                    ok = voice.play_short(p)
                self.assertTrue(ok)
                music.load.assert_not_called()
                music.play.assert_not_called()
                music.stop.assert_not_called()
                channel.play.assert_called_once()
                # 短句播放期间 is_playing() 仍只反映 music（故事没被打断）
                self.assertTrue(voice.is_playing())
            finally:
                voice._mixer_ok = None
                voice._short_ch = None


class TestShortPlaying(unittest.TestCase):
    """回声防护必须看短句声道：闲聊回答/短句反馈走 Channel 0，
    被常开麦克风采进去就会自问自答。"""

    def test_reflects_short_channel_busy(self):
        from unittest import mock

        with mock.patch.object(voice, "_short_ch", None):
            self.assertFalse(voice.short_playing())
        ch = mock.MagicMock()
        ch.get_busy.return_value = True
        with mock.patch.object(voice, "_short_ch", ch):
            self.assertTrue(voice.short_playing())
        ch.get_busy.return_value = False
        with mock.patch.object(voice, "_short_ch", ch):
            self.assertFalse(voice.short_playing())

    def test_channel_error_is_safe(self):
        from unittest import mock

        ch = mock.MagicMock()
        ch.get_busy.side_effect = RuntimeError("boom")
        with mock.patch.object(voice, "_short_ch", ch):
            self.assertFalse(voice.short_playing())


class TestMasterVolume(unittest.TestCase):
    """孩子“大声/小声”调总闸：有界 [0.2,1.0]，乘到每个声道的音量上。"""

    def setUp(self):
        self._saved = voice.get_volume()

    def tearDown(self):
        voice.set_volume(self._saved)

    def test_clamped_to_bounds(self):
        self.assertEqual(voice.set_volume(0.0), voice.VOL_MIN)
        self.assertEqual(voice.set_volume(9.0), voice.VOL_MAX)
        self.assertAlmostEqual(voice.set_volume(0.5), 0.5)

    def test_get_reflects_set(self):
        voice.set_volume(0.4)
        self.assertAlmostEqual(voice.get_volume(), 0.4)

    def test_vol_multiplies_master(self):
        voice.set_volume(0.5)
        self.assertAlmostEqual(voice._vol(1.0), 0.5)
        self.assertAlmostEqual(voice._vol(0.5), 0.25)

    def test_vol_clamped_to_unit(self):
        voice.set_volume(1.0)
        self.assertEqual(voice._vol(2.0), 1.0)
        self.assertEqual(voice._vol(-1.0), 0.0)

    def test_set_volume_applies_to_music(self):
        import sys
        import types
        from unittest import mock

        music = mock.MagicMock()
        mixer = mock.MagicMock()
        mixer.music = music
        fake_pygame = types.ModuleType("pygame")
        fake_pygame.mixer = mixer
        with mock.patch.dict(sys.modules, {"pygame": fake_pygame}):
            voice._mixer_ok = True
            try:
                voice.set_volume(0.6)
                music.set_volume.assert_called_once_with(0.6)
            finally:
                voice._mixer_ok = None


class TestSpectralDenoiser(unittest.TestCase):
    SR = 16000
    BLOCK = 480

    def _noise(self, n_blocks):
        rng = np.random.default_rng(0)
        t = np.arange(n_blocks * self.BLOCK) / self.SR
        tonal = (0.06 * np.sin(2 * np.pi * 98 * t)
                 + 0.03 * np.sin(2 * np.pi * 393 * t)
                 + 0.02 * np.sin(2 * np.pi * 1179 * t))
        return tonal + 0.02 * rng.standard_normal(t.size)

    def _run(self, sig, **kw):
        d = voice.SpectralDenoiser(self.SR, self.BLOCK, **kw)
        outs = [d.process(sig[i:i + self.BLOCK])
                for i in range(0, len(sig) - self.BLOCK + 1, self.BLOCK)]
        return np.concatenate(outs)

    def test_stationary_noise_suppressed(self):
        sig = self._noise(120)
        out = self._run(sig)
        warm = 40 * self.BLOCK
        ri = voice.rms(sig[warm:])
        ro = voice.rms(out[warm:])
        self.assertLess(ro, 0.4 * ri)

    def test_speech_burst_preserved(self):
        sig = self._noise(120)
        a, b = 50 * self.BLOCK, 70 * self.BLOCK
        t = np.arange(b - a) / self.SR
        sig[a:b] += 0.5 * np.sin(2 * np.pi * 300 * t)
        out = self._run(sig)
        burst_in = voice.rms(sig[a:b])
        burst_out = voice.rms(out[a:b])
        quiet_out = voice.rms(out[80 * self.BLOCK:100 * self.BLOCK])
        self.assertGreater(burst_out, 0.6 * burst_in)
        self.assertGreater(burst_out, 3 * quiet_out)

    def test_unity_gain_reconstructs(self):
        rng = np.random.default_rng(1)
        sig = 0.2 * rng.standard_normal(40 * self.BLOCK)
        out = self._run(sig, alpha=0.0, floor=1.0)
        # 输出相对输入延迟一个 block
        self.assertTrue(np.allclose(out[self.BLOCK:], sig[:-self.BLOCK], atol=1e-6))

    def test_bypass_flag(self):
        from unittest import mock
        with mock.patch.object(voice.C, "VOICE_DENOISE", False):
            self.assertIsNone(voice.AlwaysOnListener()._denoise)
        with mock.patch.object(voice.C, "VOICE_DENOISE", True):
            self.assertIsNotNone(voice.AlwaysOnListener()._denoise)


if __name__ == "__main__":
    unittest.main()
