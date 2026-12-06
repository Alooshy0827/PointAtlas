"""语音引擎路由：短句走 CPU、GPU 忙就回退、ASR 默认吃 CPU。

全程 mock：不加载任何真模型，也不碰显卡。
"""
import os
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

import backend.agents as agents_pkg
from backend import config as backend_config
from backend import resource
from backend.agents import asr_cpu, speech, tts_cpu

SHORT = "这是小兔子。"
# 33 字 x4 = 132 字，超过 TTS_CPU_MAX_CHARS(120)，auto 下应走 GPU
LONG = "太阳暖洋洋地照在草地上，把兔子的耳朵照得红红的，我们一起数一数。" * 4

# 本文件验证「回滚=0」的旧路由契约（长文走 GPU）。GUIDE_V2 的 CPU 全程
# 行为由下面的 TestGuideV2CpuEverywhere 单独覆盖。
_SAVED = {}


def setUpModule():
    _SAVED["guide_v2"] = backend_config.GUIDE_V2
    backend_config.GUIDE_V2 = False


def tearDownModule():
    backend_config.GUIDE_V2 = _SAVED["guide_v2"]


def _fake_gpu_tts():
    mod = types.ModuleType("backend.agents.tts")
    mod.synthesize_to_file = lambda text, out, voice="default": str(out)
    return mod


def _fake_gpu_asr():
    mod = types.ModuleType("backend.agents.asr")
    mod.transcribe_text = lambda path: "听到的句子"
    return mod


def _gpu_tts_patch():
    """替掉真 torch 模块：patch 包的属性，`from backend.agents import tts` 才会拿到假的。"""
    return mock.patch.object(agents_pkg, "tts", _fake_gpu_tts(), create=True)


def _gpu_asr_patch():
    return mock.patch.object(agents_pkg, "asr", _fake_gpu_asr(), create=True)


class TestTtsRouting(unittest.TestCase):
    def setUp(self):
        self.out = "out.wav"
        self._patches = [
            mock.patch.object(tts_cpu, "available", return_value=True),
            mock.patch.object(tts_cpu, "synthesize_to_file",
                              side_effect=lambda t, o, speed=None: str(o)),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def test_short_text_goes_cpu(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}):
            path, engine = speech.speak_to_file(SHORT, self.out)
        self.assertEqual(engine, "cpu")
        self.assertEqual(path, self.out)

    def test_long_text_goes_gpu(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}), \
             _gpu_tts_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            path, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "gpu")

    def test_explicit_cpu_wins(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "cpu"}):
            _, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "cpu")

    def test_gpu_busy_falls_back_to_cpu(self):
        """视频占着卡时不能让配音消失，必须退回 CPU。"""
        def busy(kind, timeout=None):
            raise resource.ResourceBusy("GPU 正被 comfy 占用")

        with mock.patch.dict(os.environ, {"TTS_ENGINE": "gpu"}), \
             mock.patch.object(resource, "gpu_lease", side_effect=busy):
            _, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "cpu")

    def test_cpu_missing_uses_gpu(self):
        # 显式固定 TTS_ENGINE=auto：不依赖环境洁净（开发机或上游模块
        # 若设了 TTS_ENGINE=cpu 会直接改写路由，与本用例的断言无关）
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}), \
             mock.patch.object(tts_cpu, "available", return_value=False), \
             _gpu_tts_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            _, engine = speech.speak_to_file(SHORT, self.out)
        self.assertEqual(engine, "gpu")


class TestGuideV2CpuEverywhere(unittest.TestCase):
    """GUIDE_V2（默认开）：auto 不论长短都走 CPU，长故事不再甩给慢 GPU。"""

    def setUp(self):
        self.out = "out.wav"
        self._patches = [
            mock.patch.object(backend_config, "GUIDE_V2", True),
            mock.patch.object(tts_cpu, "available", return_value=True),
            mock.patch.object(tts_cpu, "synthesize_to_file",
                              side_effect=lambda t, o, speed=None: str(o)),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def test_long_text_stays_cpu(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}), \
             mock.patch.object(resource, "gpu_lease",
                               side_effect=AssertionError("CPU 全程不该碰 GPU")):
            _, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "cpu")

    def test_short_text_stays_cpu(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}):
            _, engine = speech.speak_to_file(SHORT, self.out)
        self.assertEqual(engine, "cpu")

    def test_explicit_gpu_still_wins(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "gpu"}), \
             _gpu_tts_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            _, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "gpu")

    def test_cpu_missing_falls_to_gpu(self):
        with mock.patch.dict(os.environ, {"TTS_ENGINE": "auto"}), \
             mock.patch.object(tts_cpu, "available", return_value=False), \
             _gpu_tts_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            _, engine = speech.speak_to_file(LONG, self.out)
        self.assertEqual(engine, "gpu")


class TestAsrRouting(unittest.TestCase):
    def test_auto_prefers_cpu(self):
        with mock.patch.object(asr_cpu, "available", return_value=True), \
             mock.patch.object(asr_cpu, "transcribe_text", return_value="小猪在跑"), \
             mock.patch.object(resource, "gpu_lease", side_effect=AssertionError("不该碰 GPU")):
            text, engine = speech.transcribe_text("a.wav")
        self.assertEqual((text, engine), ("小猪在跑", "cpu"))

    def test_forced_gpu(self):
        with mock.patch.dict(os.environ, {"ASR_ENGINE": "gpu"}), \
             _gpu_asr_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            text, engine = speech.transcribe_text("a.wav")
        self.assertEqual((text, engine), ("听到的句子", "gpu"))

    def test_cpu_missing_falls_to_gpu(self):
        with mock.patch.dict(os.environ, {"ASR_ENGINE": "auto"}), \
             mock.patch.object(asr_cpu, "available", return_value=False), \
             _gpu_asr_patch(), \
             mock.patch.object(resource, "gpu_lease", return_value=nullcontext()):
            _, engine = speech.transcribe_text("a.wav")
        self.assertEqual(engine, "gpu")


class TestModelProbe(unittest.TestCase):
    def test_missing_dir_is_not_available(self):
        with mock.patch.dict(os.environ, {"TTS_CPU_MODEL_DIR": r"C:\nope\tts"}), \
             mock.patch.dict(os.environ, {"ASR_CPU_MODEL_DIR": r"C:\nope\asr"}):
            self.assertFalse(tts_cpu.available())
            self.assertFalse(asr_cpu.available())
            self.assertFalse(tts_cpu.info()["available"])

    def test_real_weights_present(self):
        """本机已用 tools/fetch_cpu_voices.py 下过权重，应当可用。"""
        if not tts_cpu.available():
            self.skipTest("CPU TTS 权重未下载")
        info = tts_cpu.info()
        self.assertTrue(info["dir"].endswith("int8"))
        self.assertGreater(info["size_mb"], 5)


class TestAsrAudioFormat(unittest.TestCase):
    """浏览器 MediaRecorder 的 webm/opus 必须能喂进 CPU ASR。

    libsndfile 读不了 webm，修复前 CPU ASR 一遇 webm 就抛错回退 GPU；
    现在 _read_16k 会用 ffmpeg 转 16k 单声道 wav。只用真 ffmpeg，不加载模型。
    """

    def test_webm_read_via_ffmpeg(self):
        try:
            import imageio_ffmpeg
            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("缺少 imageio_ffmpeg / soundfile / numpy")
        import subprocess
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "tone.wav"
            webm = Path(td) / "tone.webm"
            t = np.linspace(0, 0.5, 8000, endpoint=False)
            sf.write(str(wav), (0.2 * np.sin(2 * np.pi * 440 * t)).astype("float32"),
                     16000)
            ff = imageio_ffmpeg.get_ffmpeg_exe()
            subprocess.run([ff, "-y", "-i", str(wav), "-c:a", "libopus", str(webm)],
                           check=True, capture_output=True, timeout=60)
            samples = asr_cpu._read_16k(webm)   # 修复前此处抛 LibsndfileError
            self.assertEqual(samples.dtype, np.float32)
            self.assertEqual(samples.ndim, 1)
            self.assertGreater(len(samples), 0)
            # wav 仍走 soundfile 原路径，不受影响
            self.assertGreater(len(asr_cpu._read_16k(wav)), 0)

    def test_empty_recording_returns_no_samples(self):
        """空录音（0 帧、44.1k）不能在 np.interp 里抛 ValueError。"""
        try:
            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("缺少 soundfile / numpy")
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "empty.wav"
            sf.write(str(wav), np.zeros(0, dtype="float32"), 44100)
            samples = asr_cpu._read_16k(wav)
            self.assertEqual(samples.dtype, np.float32)
            self.assertEqual(samples.ndim, 1)
            self.assertEqual(len(samples), 0)
            with mock.patch.object(asr_cpu, "load", return_value=mock.Mock()):
                self.assertEqual(asr_cpu.transcribe(wav), [])


class TestTtsAtomicWrite(unittest.TestCase):
    """asyncio 取消不掉已在跑的 to_thread：同一页重复合成可能并发写同一 wav，
    必须写独立 tmp 再原子替换，失败时保留旧文件。"""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.td, ignore_errors=True))

    def _fake_tts(self):
        class _Audio:
            samples = [0.0] * 32
            sample_rate = 22050

        tts = mock.Mock()
        tts.generate.return_value = _Audio()
        return tts

    def test_cpu_commits_via_tmp(self):
        import soundfile as sf
        out = self.td / "p.wav"
        with mock.patch.object(tts_cpu, "load", return_value=self._fake_tts()):
            tts_cpu.synthesize_to_file("你好", out, speed=1.0)
        data, sr = sf.read(str(out))
        self.assertEqual(sr, 22050)
        self.assertEqual(len(data), 32)
        self.assertEqual(list(self.td.glob(".*.tmp.wav")), [])

    def test_cpu_failure_keeps_previous_wav(self):
        out = self.td / "p.wav"
        out.write_bytes(b"old-audio")
        with mock.patch.object(tts_cpu, "load", return_value=self._fake_tts()), \
                mock.patch("soundfile.write", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                tts_cpu.synthesize_to_file("你好", out, speed=1.0)
        self.assertEqual(out.read_bytes(), b"old-audio")
        self.assertEqual(list(self.td.glob(".*.tmp.wav")), [])


class TestSpeedControl(unittest.TestCase):
    """语速总闸：有界 [0.6,1.6]，speak_to_file 把它透传给 CPU 引擎。"""

    def setUp(self):
        self._saved = speech.get_speed()

    def tearDown(self):
        speech.set_speed(self._saved)

    def test_clamped_to_bounds(self):
        self.assertEqual(speech.set_speed(0.0), speech.SPEED_MIN)
        self.assertEqual(speech.set_speed(9.0), speech.SPEED_MAX)
        self.assertAlmostEqual(speech.set_speed(1.2), 1.2)

    def test_get_reflects_set(self):
        speech.set_speed(0.8)
        self.assertAlmostEqual(speech.get_speed(), 0.8)

    def test_speak_forwards_global_speed_to_cpu(self):
        speech.set_speed(0.8)
        with mock.patch.object(tts_cpu, "available", return_value=True), \
             mock.patch.object(tts_cpu, "synthesize_to_file",
                               return_value="out.wav") as synth, \
             mock.patch.dict(os.environ, {"TTS_ENGINE": "cpu"}):
            path, engine = speech.speak_to_file(SHORT, "out.wav")
        self.assertEqual((path, engine), ("out.wav", "cpu"))
        synth.assert_called_once()
        self.assertAlmostEqual(synth.call_args.kwargs["speed"], 0.8)

    def test_explicit_speed_overrides_global(self):
        speech.set_speed(1.0)
        with mock.patch.object(tts_cpu, "available", return_value=True), \
             mock.patch.object(tts_cpu, "synthesize_to_file",
                               return_value="out.wav") as synth, \
             mock.patch.dict(os.environ, {"TTS_ENGINE": "cpu"}):
            speech.speak_to_file(SHORT, "out.wav", speed=1.4)
        self.assertAlmostEqual(synth.call_args.kwargs["speed"], 1.4)


if __name__ == "__main__":
    unittest.main()
