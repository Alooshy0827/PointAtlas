"""背景乐：程序化合成无缝循环、峰值/响度护栏，控制器状态门控与降级。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app import music


class TestRenderAmbient(unittest.TestCase):
    def test_shape_dtype_peak(self):
        sig = music.render_ambient(seconds=4.0, sr=24000)
        self.assertEqual(sig.shape, (4 * 24000,))
        self.assertEqual(sig.dtype, np.float32)
        self.assertAlmostEqual(float(np.max(np.abs(sig))), music._PEAK, places=5)

    def test_seamless_loop(self):
        sig = music.render_ambient(seconds=4.0, sr=24000)
        # 信号以循环时长为周期：拼接处跳变 == 末尾一个样本步长，
        # 必然不超过内部最大相邻差；若出现断点尖峰会远超此值。
        steps = np.abs(np.diff(sig))
        boundary = abs(float(sig[0]) - float(sig[-1]))
        self.assertLessEqual(boundary, float(np.max(steps)) * 1.05 + 1e-6)

    def test_quiet_below_noise_floor(self):
        sig = music.render_ambient(seconds=4.0, sr=24000)
        rms = float(np.sqrt(np.mean(np.square(sig, dtype=np.float64))))
        self.assertGreater(rms, 0.0)
        # 远低于麦克风本底 ≈0.09 RMS，确保不会触发常开 VAD
        self.assertLess(rms, 0.09)

    def test_deterministic(self):
        a = music.render_ambient(seconds=2.0, sr=16000)
        b = music.render_ambient(seconds=2.0, sr=16000)
        self.assertTrue(np.array_equal(a, b))


class TestMusicController(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.track = Path(self.tmp.name) / "amb.wav"
        self._patches = [
            mock.patch.object(music.voice, "play_music", return_value=True),
            mock.patch.object(music.voice, "stop_music"),
            mock.patch.object(music.voice, "set_music_volume"),
        ]
        self.play, self.stop, self.setvol = [p.start() for p in self._patches]

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _music(self, **kw):
        return music.Music(track_path=self.track, enabled=True, **kw)

    def test_disabled_never_plays(self):
        m = music.Music(track_path=self.track, enabled=False)
        m.update(True, False, False)
        self.play.assert_not_called()
        self.assertFalse(m.playing)
        self.assertFalse(self.track.exists())

    def test_ambient_starts_and_generates_track(self):
        m = self._music()
        m.update(True, False, False)
        self.play.assert_called_once()
        self.assertTrue(m.playing)
        self.assertTrue(self.track.exists())

    def test_no_restart_while_playing(self):
        m = self._music()
        m.update(True, False, False)
        m.update(True, False, False)
        self.play.assert_called_once()
        self.setvol.assert_called_once()

    def test_tts_ducks(self):
        m = self._music()
        m.update(True, False, False)
        m.update(True, True, False)
        self.stop.assert_called()
        self.assertFalse(m.playing)

    def test_muted_stops(self):
        m = self._music()
        m.update(True, False, False)
        m.update(True, False, True)
        self.stop.assert_called()
        self.assertFalse(m.playing)

    def test_non_ambient_stops(self):
        m = self._music()
        m.update(True, False, False)
        m.update(False, False, False)
        self.stop.assert_called()
        self.assertFalse(m.playing)

    def test_resume_after_duck(self):
        m = self._music()
        m.update(True, False, False)
        m.update(True, True, False)
        m.update(True, False, False)
        self.assertEqual(self.play.call_count, 2)
        self.assertTrue(m.playing)

    def test_play_failure_stays_stopped(self):
        self.play.return_value = False
        m = self._music()
        m.update(True, False, False)
        self.assertFalse(m.playing)

    def test_play_failure_not_retried_forever(self):
        """轨道损坏时不能每帧重新加载 16 s wav：重试 3 次仍失败就停。"""
        self.play.return_value = False
        m = self._music()
        for _ in range(8):
            m.update(True, False, False)
        self.assertEqual(self.play.call_count, 3)
        self.assertFalse(m.playing)

    def test_generation_failure_not_retried_every_frame(self):
        """合成失败后不能每帧重跑 render_ambient（16s×24kHz numpy 会拖垮帧率）。"""
        with mock.patch.object(music, "render_ambient",
                               side_effect=RuntimeError("boom")) as gen:
            m = self._music()
            m.update(True, False, False)
            m.update(True, False, False)
            m.update(True, False, False)
        self.assertEqual(gen.call_count, 1)
        self.assertFalse(m.playing)


if __name__ == "__main__":
    unittest.main()