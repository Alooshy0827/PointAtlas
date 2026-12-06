"""CPU TTS 引擎选择：Kokoro 升级路径的降级不变量。

锁住的核心承诺：**升级是锦上添花，绝不能把声音搞没**。
  - 没配开关 → 一定走 vits（行为与历史版本逐字节一致）
  - 配了开关但权重缺失 → 一定回落 vits
  - 合成中途抛异常 → 回落 vits，而不是向上抛
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

from backend.agents import tts_cpu as T


class TestEngineSelect(unittest.TestCase):
    def setUp(self):
        os.environ.pop(T.KOKORO_ENGINE_ENV, None)
        os.environ.pop(T.KOKORO_DIR_ENV, None)
        os.environ.pop(T.KOKORO_SPEAKERS_ENV, None)

    def tearDown(self):
        os.environ.pop(T.KOKORO_ENGINE_ENV, None)
        os.environ.pop(T.KOKORO_DIR_ENV, None)
        os.environ.pop(T.KOKORO_SPEAKERS_ENV, None)

    def test_default_is_vits(self):
        """不配开关 = 历史行为。"""
        self.assertEqual("vits", T.engine())

    def test_flag_without_weights_falls_back(self):
        """配了开关但权重缺失 → 仍回落 vits。"""
        with mock.patch.object(T, "kokoro_available", return_value=False):
            os.environ[T.KOKORO_ENGINE_ENV] = "kokoro"
            self.assertEqual("vits", T.engine())

    def test_flag_with_weights_uses_kokoro(self):
        with mock.patch.object(T, "kokoro_available", return_value=True):
            os.environ[T.KOKORO_ENGINE_ENV] = "kokoro"
            self.assertEqual("kokoro", T.engine())

    def test_case_insensitive_flag(self):
        with mock.patch.object(T, "kokoro_available", return_value=True):
            os.environ[T.KOKORO_ENGINE_ENV] = " Kokoro "
            self.assertEqual("kokoro", T.engine())


class TestSpeakerMap(unittest.TestCase):
    def test_builtin_mapping(self):
        self.assertIn(T._kokoro_speaker("xiao_ya"), range(0, 512))
        self.assertIn(T._kokoro_speaker("chaowen"), range(0, 512))

    def test_unknown_voice_gets_default(self):
        self.assertEqual(T._kokoro_speaker("不存在"),
                         T._kokoro_speaker(T.DEFAULT_VOICE))

    def test_env_override(self):
        with mock.patch.dict(os.environ,
                             {T.KOKORO_SPEAKERS_ENV: "xiao_ya=77,chaowen=14"}):
            self.assertEqual(77, T._kokoro_speaker("xiao_ya"))
            self.assertEqual(14, T._kokoro_speaker("chaowen"))
            self.assertEqual(T._kokoro_speaker("xiao_ya"),
                             T._kokoro_speaker("谁也不是"))

    def test_bad_env_value_falls_to_builtin(self):
        with mock.patch.dict(os.environ,
                             {T.KOKORO_SPEAKERS_ENV: "xiao_ya=abc"}):
            self.assertEqual(T.KOKORO_SPEAKERS["xiao_ya"],
                             T._kokoro_speaker("xiao_ya"))


class TestSynthFallback(unittest.TestCase):
    """合成中途失败必须回落 vits，不能没有声音。"""

    def setUp(self):
        os.environ[T.KOKORO_ENGINE_ENV] = "kokoro"

    def tearDown(self):
        os.environ.pop(T.KOKORO_ENGINE_ENV, None)

    def test_kokoro_failure_falls_back_to_vits(self):
        import tempfile
        import numpy as np
        calls = []

        def fake_kokoro(*a, **k):
            calls.append("kokoro")
            raise RuntimeError("权重损坏")

        class FakeVits:
            def generate(self, *a, **k):
                calls.append("vits")

                class A:
                    samples = np.zeros(2205, dtype="float32")
                    sample_rate = 22050
                return A()

        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(T, "engine", return_value="kokoro"), \
                 mock.patch.object(T, "_kokoro_synth",
                                   side_effect=fake_kokoro), \
                 mock.patch.object(T, "load", return_value=FakeVits()):
                out = T.synthesize_to_file("测试一句", f"{d}/x.wav")
            self.assertTrue(os.path.isfile(out), "回落 vits 后应产出 wav")
        self.assertIn("kokoro", calls, "kokoro 分支应被尝试")
        self.assertIn("vits", calls, "kokoro 失败后必须回落 vits")


if __name__ == "__main__":
    unittest.main(verbosity=2)
