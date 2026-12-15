"""固定话术语音包：覆盖、命中复制、关闭回落。

这些用例要求 `assets/voice/fixed/manifest.json` 已构建；构建命令：
  python tools/build_voice_pack.py
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.agents import voice_pack as V
from tools import build_voice_pack as B


class TestVoicePack(unittest.TestCase):
    def test_all_fixed_texts_covered(self):
        texts = B.collect_texts()
        missing = V.missing_all(texts, speeds=(0.8, 1.0, 1.2))
        self.assertEqual(missing, [],
                         "固定话术缺语音包；先跑 tools/build_voice_pack.py")

    def test_character_voice_covered(self):
        text = B.collect_texts()[0]
        self.assertIn("chaowen", V.voices())
        hit = V.lookup(text, voice="chaowen", speed=1.0)
        self.assertIsNotNone(hit)
        self.assertGreater(Path(hit).stat().st_size, 1000)

    def test_lookup_and_copy(self):
        text = B.collect_texts()[0]
        hit = V.lookup(text, voice="", speed=1.0)
        self.assertIsNotNone(hit)
        self.assertGreater(Path(hit).stat().st_size, 1000)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "say.wav"
            got = V.copy_to(text, out, voice="", speed=1.0)
            self.assertEqual(got, str(out))
            self.assertGreater(out.stat().st_size, 1000)

    def test_speech_uses_pack_without_tts(self):
        from backend.agents import speech
        text = B.collect_texts()[0]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "say.wav"
            with mock.patch("backend.agents.tts_cpu.synthesize_to_file",
                            side_effect=AssertionError("不应调用 TTS")):
                path, engine = speech.speak_to_file(text, out)
            self.assertEqual(engine, "pack")
            self.assertEqual(path, str(out))
            self.assertGreater(out.stat().st_size, 1000)

    def test_nearest_speed_still_hits_pack(self):
        text = B.collect_texts()[0]
        # 孩子调语速后是连续值；0.9 应回落到最近的 0.8/1.0 档，而不是实时合成。
        hit = V.lookup(text, voice="", speed=0.9)
        self.assertIsNotNone(hit)
        self.assertGreater(Path(hit).stat().st_size, 1000)

    def test_speech_uses_pack_even_gpu_requested(self):
        from backend.agents import speech
        text = B.collect_texts()[0]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "say.wav"
            path, engine = speech.speak_to_file(text, out, engine="gpu")
            self.assertEqual(engine, "pack")
            self.assertEqual(path, str(out))

    def test_miss_returns_none(self):
        self.assertIsNone(V.lookup("这句话不在语音包里。", speed=1.0))

    def test_disabled_returns_none(self):
        text = B.collect_texts()[0]
        with mock.patch.dict(os.environ, {"POINTATLAS_VOICE_PACK": "0"}):
            self.assertIsNone(V.lookup(text, speed=1.0))


if __name__ == "__main__":
    unittest.main()
