"""角色音色选择、模型目录与触点播报调用。"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents import char_voice as V  # noqa: E402
from backend.agents import tts_cpu  # noqa: E402


class TestCharVoiceMap(unittest.TestCase):
    def test_parse_map_tolerates_space_and_junk(self):
        got = V.parse_voice_map(" 小和尚 = chaowen , 小鱼=xiao_ya ,bad,=x,=,中文音色=男声 ")
        self.assertEqual("chaowen", got["小和尚"])
        self.assertEqual("xiao_ya", got["小鱼"])
        # 非法音色 id（中文）被正则清空后丢弃，不留幽灵键
        self.assertNotIn("中文音色", got)
        self.assertNotIn("bad", got)
        self.assertEqual({}, V.parse_voice_map(None))

    def test_explicit_map_exact_then_longest_substring(self):
        table = {"小乌龟": "chaowen", "小": "xiao_ya", "小鱼": "xiao_ya"}
        self.assertEqual("chaowen", V.voice_for_character("小乌龟", "", table))
        # "绿色小乌龟" 同时命中 "小乌龟" 与 "小"，取更长键
        self.assertEqual("chaowen", V.voice_for_character("绿色小乌龟", "", table))
        # 名字反包含：地图写"小乌龟"，VLM 给"小乌龟"，仍精确命中
        self.assertEqual("chaowen", V.voice_for_character("小乌龟", "", table))

    def test_gender_heuristic(self):
        self.assertEqual(V.MALE_VOICE, V.gender_voice("一个穿蓝衣服的小男孩"))
        self.assertEqual(V.DEFAULT_VOICE, V.gender_voice("扎辫子的小女孩"))
        self.assertEqual("", V.gender_voice("黑色的小鱼在水里游"))
        # 男女线索同时出现时按命中次数多的一方，平票不判
        self.assertEqual("", V.gender_voice("他和她"))

    def test_unknown_character_falls_back_to_default(self):
        self.assertEqual(V.DEFAULT_VOICE, V.voice_for_character("路人甲", "", {}))
        self.assertEqual("", V.voice_for_character("", "", {}))

    def test_available_filter_never_returns_missing_voice(self):
        self.assertEqual(V.DEFAULT_VOICE, V.voice_for_character(
            "小和尚", "男孩", {"小和尚": "chaowen"},
            available={V.DEFAULT_VOICE}))
        # 连默认音色都不可用：返回空串，由调用方回退"没声音也不要错音色"
        self.assertEqual("", V.voice_for_character(
            "小和尚", "男孩", {"小和尚": "chaowen"}, available=set()))

    def test_match_character_three_levels(self):
        chars = [{"name": "小乌龟", "desc": "一只慢慢爬的乌龟"},
                 {"name": "小鱼", "desc": "水里游"}]
        self.assertEqual("小乌龟", V.match_character("小乌龟", chars)["name"])
        self.assertEqual("小乌龟", V.match_character("绿色小乌龟", chars)["name"])
        self.assertEqual("小鱼", V.match_character("水里游的东西", chars)["name"])
        self.assertIsNone(V.match_character("大树", chars))
        self.assertIsNone(V.match_character("", chars))
        self.assertIsNone(V.match_character("小乌龟", []))

    def test_voice_for_object_only_routes_real_characters(self):
        chars = [{"name": "小和尚", "desc": "一个小男孩"}]
        self.assertEqual("chaowen", V.voice_for_object("小和尚", chars))
        self.assertEqual("", V.voice_for_object("水桶", chars))

    def test_match_character_accepts_plain_string_list(self):
        chars = ["小鱼", "小乌龟"]
        self.assertEqual("小鱼", V.match_character("小鱼", chars)["name"])
        self.assertEqual(["小鱼", "小乌龟"], V.char_names(chars))


class TestTtsCpuVoices(unittest.TestCase):
    def test_normalize_voice(self):
        self.assertEqual("xiao_ya", tts_cpu.normalize_voice(""))
        self.assertEqual("chaowen", tts_cpu.normalize_voice(" chaowen! "))
        # 路径注入字符被清掉：结果里不可能出现路径分隔符或点
        cleaned = tts_cpu.normalize_voice("../etc/passwd")
        self.assertNotIn("/", cleaned)
        self.assertNotIn("\\", cleaned)
        self.assertNotIn(".", cleaned)

    def test_voice_dir_mapping(self):
        default = tts_cpu.voice_model_dir("")
        self.assertEqual(default, tts_cpu.voice_model_dir("xiao_ya"))
        other = tts_cpu.voice_model_dir("chaowen")
        self.assertNotEqual(default, other)
        self.assertIn("chaowen", str(other))
        # 未知音色回退默认目录，绝不返回空路径
        self.assertEqual(default, tts_cpu.voice_model_dir("不会有的音色"))

    def test_voice_dirs_env_override(self):
        absolute = Path(tempfile.gettempdir()).resolve() / "voice"
        relative = Path("voice") / "zh"
        for setting, expected in ((absolute, absolute), (relative, tts_cpu.ROOT / relative)):
            with self.subTest(setting=setting), mock.patch.dict(
                "os.environ", {"TTS_CPU_VOICE_DIRS": f"chaowen={setting}"}
            ):
                self.assertEqual(expected, tts_cpu.voice_model_dir("chaowen"))

    def test_discovers_only_voices_with_all_required_files(self):
        # Only the weight-file discovery contract is exercised; no inference.
        with tempfile.TemporaryDirectory() as td:
            first, second = Path(td) / "xiao_ya", Path(td) / "chaowen"
            for directory in (first, second):
                directory.mkdir()
                for filename in ("model.int8.onnx", "tokens.txt", "lexicon.txt"):
                    (directory / filename).write_bytes(b"file discovery fixture")
            env = {"TTS_CPU_ENGINE": "vits", "TTS_CPU_MODEL_DIR": str(first),
                   "TTS_CPU_VOICE_DIRS": f"chaowen={second}"}
            with mock.patch.dict("os.environ", env):
                self.assertTrue(tts_cpu.voice_available("xiao_ya"))
                self.assertTrue(tts_cpu.voice_available("chaowen"))
                self.assertEqual(["xiao_ya", "chaowen"], tts_cpu.voices())
                for filename in ("model.int8.onnx", "tokens.txt", "lexicon.txt"):
                    with self.subTest(filename=filename):
                        required = second / filename
                        required.unlink()
                        self.assertFalse(tts_cpu.voice_available("chaowen"))
                        required.mkdir()
                        self.assertEqual(["xiao_ya"], tts_cpu.voices())
                        required.rmdir()
                        required.write_bytes(b"file discovery fixture")

    def test_missing_voice_raises_not_silently_wrong(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
            "os.environ", {"TTS_CPU_ENGINE": "vits",
                           "TTS_CPU_VOICE_DIRS": f"chaowen={Path(td) / 'missing'}"}
        ):
            with self.assertRaisesRegex(RuntimeError, "chaowen"):
                tts_cpu.load("", "chaowen")


class TestTouchVoicePassthrough(unittest.TestCase):
    def _run(self, voice):
        from backend import scheduler

        sched = scheduler.Scheduler()
        seen = {}

        def fake_tts(*args, **kwargs):
            seen["args"] = args
            seen["kwargs"] = kwargs
            Path(args[1]).write_bytes(b"RIFF")
            return str(args[1])

        content = types.SimpleNamespace(
            page_id="p" * 8, objects=[], characters=[], scene="",
            image_path="", book_id="")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(scheduler, "OUTPUT_DIR", Path(td)), \
                mock.patch("backend.agents.speech.speak_to_file", fake_tts), \
                mock.patch("backend.scheduler.cache") as mc:
            mc.get.return_value = content
            asyncio.run(sched.touch_recognize("p" * 8, 0.5, 0.5,
                                              name="小鱼", voice=voice))
        return seen

    def test_voice_empty_keeps_old_call_shape(self):
        seen = self._run("")
        self.assertEqual(2, len(seen["args"]))
        self.assertEqual({}, seen["kwargs"])

    def test_voice_set_passes_keyword(self):
        seen = self._run("chaowen")
        self.assertEqual(2, len(seen["args"]))
        self.assertEqual("chaowen", seen["kwargs"].get("voice"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
