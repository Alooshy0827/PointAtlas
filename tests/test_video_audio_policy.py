"""R14：任何对外发布的视频，音轨只能来自受控 TTS。

用 ffmpeg 合成纯测试信号（蓝底画面 + 440/880 Hz 正弦），验证实际输出
轨道，不依赖真实生成模型，也不使用任何儿童录音。
"""
import contextlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backend import resource
from backend.agents import video_comfy, video_router


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _make_video(path: Path, freq: float | None = 440.0, seconds: float = 1.0):
    cmd = [_ffmpeg(), "-y", "-f", "lavfi",
           "-i", f"color=c=blue:s=160x160:d={seconds}:r=12"]
    if freq is not None:
        cmd += ["-f", "lavfi", "-i",
                f"sine=frequency={freq}:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if freq is not None:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)


def _make_wav(path: Path, freq: float = 880.0, seconds: float = 1.0):
    import numpy as np
    import soundfile as sf
    sr = 16000
    t = np.arange(int(sr * seconds)) / sr
    sf.write(str(path), (0.4 * np.sin(2 * np.pi * freq * t)).astype("float32"), sr)


def _dominant_freq(video: Path, tmp: Path) -> float:
    import numpy as np
    import soundfile as sf
    wav = tmp / "extract.wav"
    subprocess.run([_ffmpeg(), "-y", "-i", str(video), "-vn", "-ac", "1",
                    "-ar", "16000", str(wav)],
                   check=True, capture_output=True, timeout=60)
    data, sr = sf.read(str(wav))
    spec = np.abs(np.fft.rfft(data))
    return float(np.fft.rfftfreq(len(data), 1.0 / sr)[int(np.argmax(spec))])


class VideoAudioPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            _ffmpeg()
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"ffmpeg 不可用：{exc}")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_tts_output_is_silent(self):
        src = self.dir / "src.mp4"
        _make_video(src, freq=440.0)
        self.assertTrue(video_router.has_audio_track(src))
        out = video_router._strip_audio(src, self.dir / "silent.mp4")
        self.assertFalse(video_router.has_audio_track(out),
                         "没有 TTS 时不得保留模型原音轨")

    def test_tts_replaces_model_audio(self):
        src = self.dir / "src.mp4"
        tts = self.dir / "tts.wav"
        _make_video(src, freq=440.0, seconds=1.0)
        _make_wav(tts, freq=880.0, seconds=1.4)
        out = video_router._mux_audio(src, tts, self.dir / "out.mp4")
        self.assertTrue(video_router.has_audio_track(out))
        freq = _dominant_freq(Path(out), self.dir)
        self.assertAlmostEqual(freq, 880.0, delta=40.0,
                               msg=f"输出音轨应来自 TTS(880Hz)，实际 {freq:.0f}Hz")

    def test_invalid_tts_strips_instead_of_keeping_model_audio(self):
        src = self.dir / "src.mp4"
        _make_video(src, freq=440.0)
        out = video_router._mux_audio(
            src, self.dir / "missing.wav", self.dir / "out.mp4")
        self.assertFalse(video_router.has_audio_track(out))

    def test_mux_failure_falls_back_to_silent_not_original(self):
        src = self.dir / "src.mp4"
        tts = self.dir / "tts.wav"
        _make_video(src, freq=440.0)
        _make_wav(tts, freq=880.0)
        real_run = subprocess.run

        def flaky(cmd, *a, **kw):
            if any("filter_complex" in str(c) for c in cmd):
                raise subprocess.CalledProcessError(1, cmd)
            return real_run(cmd, *a, **kw)

        with mock.patch.object(video_router.subprocess, "run",
                               side_effect=flaky):
            out = video_router._mux_audio(src, tts, self.dir / "out.mp4")
        self.assertFalse(video_router.has_audio_track(out),
                         "混音失败不能回落到带模型原声的原片")

    def test_audio_probe_failure_returns_unknown(self):
        """F13：探测异常必须返回 None（未知），不能当成“确认无声”。"""
        with mock.patch.object(video_router.subprocess, "run",
                               side_effect=RuntimeError("probe boom")):
            self.assertIsNone(video_router.has_audio_track(
                self.dir / "whatever.mp4"))

    def test_verify_refuses_unknown_audio_without_tts(self):
        """F13：旧片音轨未知且没有 TTS 时不得发布（可能带模型原声）。"""
        import asyncio
        from backend import media_state, scheduler
        from backend.agents import video_qa
        from backend.agents.retrieval import PageContent

        video = self.dir / "pX_video.mp4"
        _make_video(video, freq=440.0)
        content = PageContent(page_id="pX", story="故事",
                              image_path=str(self.dir / "page.jpg"),
                              content_revision="revX")
        sig = media_state.file_sig(video)
        video_qa.save_verdict(self.dir, "pX", {
            "ok": True, "file_sig": sig, "attempts": 1,
            "revision": "revX", "render_id": "rX"})
        with mock.patch.object(scheduler, "OUTPUT_DIR", self.dir), \
             mock.patch.object(scheduler.cache, "get",
                               return_value=content), \
             mock.patch.object(video_router, "has_audio_track",
                               return_value=None), \
             mock.patch.object(media_state, "playable", return_value=True), \
             mock.patch("backend.agents.video_qa.check") as check:
            res = asyncio.run(
                scheduler.Scheduler()._verify_existing_video("pX", content))

        self.assertTrue(res.get("degraded"))
        self.assertEqual(res.get("reason_code"), "audio_probe_failed")
        check.assert_not_called()
        self.assertFalse(
            (self.dir / "pX_video.mp4.published.json").exists(),
            "音轨未知时不能写发布记录")

    def test_mux_false_generation_strips_model_audio(self):
        src = self.dir / "src.mp4"
        _make_video(src, freq=440.0, seconds=0.5)
        dest = self.dir / "page_video.mp4"

        def fake_generate(image, prompt, output_path=None, **kw):
            shutil.copyfile(src, output_path)
            return str(output_path)

        with mock.patch.object(video_router, "_route_order",
                               return_value=["local"]), \
             mock.patch.object(video_comfy, "model_files_present",
                               return_value=True), \
             mock.patch.object(video_comfy, "wan14_available",
                               return_value=False), \
             mock.patch.object(video_comfy, "generate_comfy_video",
                               side_effect=fake_generate), \
             mock.patch.object(video_router.video_cloud, "cloud_status",
                               return_value={"configured": False,
                                             "provider": "none"}), \
             mock.patch.object(resource, "COMFY",
                               SimpleNamespace(running=lambda: True)), \
             mock.patch.object(resource, "gpu_lease",
                               return_value=contextlib.nullcontext()), \
             mock.patch.object(resource, "ensure_comfy"), \
             mock.patch.object(resource, "comfy_job",
                               return_value=contextlib.nullcontext()), \
             mock.patch("backend.agents.local_llm.unload",
                        return_value={}):
            out = video_router.generate_page_video(
                self.dir / "page.jpg", "小和尚挥手", audio_path=None,
                output_path=dest, prefer="local", mux=False)

        self.assertEqual(Path(out), dest)
        self.assertFalse(video_router.has_audio_track(out),
                         "mux=False 也必须移除模型原音轨")


if __name__ == "__main__":
    unittest.main()
