"""家长语音批注：存储 / 边界 / 投影端播放顺序。

要锁住的不变量：
1. **单页最多 5 条、单条最长 30 秒**——多了会变成"每翻一页先听三分钟妈妈
   说话"，反而打断阅读。
2. **静音/家长静音时批注必须一起跳过**：不能出现"故事没声、批注有声"
   这种半残状态。
3. **批注排在故事之前**，且指读高亮要等故事真正开口才起算（否则光会
   提前跑完大半页）。
4. 音频只落本机 `data/annotations/`，不写日志、不进缓存。
"""
from __future__ import annotations

import os
import tempfile
import types
import unittest
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from backend.agents import annotations as A  # noqa: E402


def _make_wav(path: Path, seconds: float = 1.0, sr: int = 16000) -> Path:
    import numpy as np
    import soundfile as sf
    n = int(sr * seconds)
    sf.write(str(path), (np.zeros(n, dtype="float32")), sr)
    return path


class TestAnnotationStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = A.ANNOT_DIR
        A.ANNOT_DIR = Path(self.tmp.name)
        self.wav = _make_wav(Path(self.tmp.name) / "src.wav", 2.0)

    def tearDown(self):
        A.ANNOT_DIR = self._old
        self.tmp.cleanup()

    def test_add_and_list(self):
        meta = A.add("pageAAA", self.wav, text="看一看这里")
        self.assertTrue(meta["id"])
        self.assertAlmostEqual(2.0, meta["duration_s"], places=1)
        items = A.list_for("pageAAA")
        self.assertEqual(1, len(items))
        self.assertEqual("看一看这里", items[0]["text"])
        self.assertTrue(Path(items[0]["wav"]).is_file())

    def test_primary_is_latest(self):
        A.add("pageAAA", self.wav, text="第一条")
        A.add("pageAAA", self.wav, text="第二条")
        self.assertEqual("第二条", A.primary("pageAAA")["text"])

    def test_pages_are_isolated(self):
        A.add("pageAAA", self.wav, text="A 的")
        A.add("pageBBB", self.wav, text="B 的")
        self.assertEqual(1, len(A.list_for("pageAAA")))
        self.assertEqual(1, len(A.list_for("pageBBB")))
        self.assertEqual("B 的", A.primary("pageBBB")["text"])

    def test_duration_limit(self):
        long_wav = _make_wav(Path(self.tmp.name) / "long.wav", A.MAX_SECONDS + 3)
        with self.assertRaises(ValueError) as ctx:
            A.add("pageAAA", long_wav)
        self.assertIn("太长", str(ctx.exception))

    def test_per_page_limit(self):
        for i in range(A.MAX_PER_PAGE):
            A.add("pageAAA", self.wav, text=f"第{i}条")
        with self.assertRaises(ValueError) as ctx:
            A.add("pageAAA", self.wav, text="多出来的")
        self.assertIn(str(A.MAX_PER_PAGE), str(ctx.exception))

    def test_remove_only_what_exists(self):
        meta = A.add("pageAAA", self.wav)
        self.assertTrue(A.remove("pageAAA", meta["id"]))
        self.assertFalse(A.remove("pageAAA", meta["id"]))
        self.assertEqual([], A.list_for("pageAAA"))

    def test_bad_audio_rejected(self):
        bad = Path(self.tmp.name) / "bad.wav"
        bad.write_bytes(b"not a wav at all")
        with self.assertRaises(ValueError):
            A.add("pageAAA", bad)

    def test_path_traversal_is_neutralised(self):
        """page_id 里带 ../ 不能把文件写到 annotations 目录之外。"""
        meta = A.add("../../evil", self.wav)
        self.assertTrue(meta["id"])
        target = Path(A.list_for("../../evil")[0]["wav"]).resolve()
        self.assertTrue(str(target).startswith(str(Path(self.tmp.name).resolve())))

    def test_missing_page_returns_empty(self):
        self.assertEqual([], A.list_for("nope"))
        self.assertIsNone(A.primary("nope"))


class _FakeApp:
    """只提供 _story_playlist / _advance_story_segment 需要的字段。"""

    def __init__(self, story, ann=None, no_audio=False, muted=False):
        self.story_audio = story
        self.annotation_audio = ann
        self._story_i = 0
        self.args = types.SimpleNamespace(no_audio=no_audio)
        self._parent_muted = muted
        self.cues_built = 0
        self.played: list[str] = []


class TestStoryPlaylist(unittest.TestCase):
    def setUp(self):
        from app import main as main_mod
        self.main = main_mod
        self._backup = main_mod.voice.play
        main_mod.voice.play = lambda p, *a, **k: True

    def tearDown(self):
        self.main.voice.play = self._backup

    def _app(self, **kw):
        app = _FakeApp(**kw)
        app._story_playlist = types.MethodType(
            self.main.App._story_playlist, app)
        app._advance_story_segment = types.MethodType(
            self.main.App._advance_story_segment, app)
        app._build_cues = types.MethodType(
            lambda s: setattr(s, "cues_built", s.cues_built + 1), app)
        return app

    def test_annotation_comes_before_story(self):
        app = self._app(story="story.wav", ann="ann.wav")
        self.assertEqual(["ann.wav", "story.wav"], app._story_playlist())

    def test_no_annotation_story_only(self):
        app = self._app(story="story.wav")
        self.assertEqual(["story.wav"], app._story_playlist())

    def test_no_story_annotation_only(self):
        app = self._app(story=None, ann="ann.wav")
        self.assertEqual(["ann.wav"], app._story_playlist())

    def test_muted_skips_annotation_too(self):
        """静音时不能出现"故事没声、批注有声"。"""
        app = self._app(story="story.wav", ann="ann.wav", muted=True)
        self.assertEqual(["story.wav"], app._story_playlist())
        app2 = self._app(story="story.wav", ann="ann.wav", no_audio=True)
        self.assertEqual(["story.wav"], app2._story_playlist())

    def test_advance_builds_cues_only_when_story_starts(self):
        """批注播完推进到故事时才起算指读时间轴。"""
        app = self._app(story="story.wav", ann="ann.wav")
        self.assertTrue(app._advance_story_segment())     # → story
        self.assertEqual(1, app.cues_built)
        self.assertFalse(app._advance_story_segment())    # 没有下一段了
        self.assertEqual(1, app.cues_built)

    def test_advance_from_annotation_does_not_build_cues(self):
        app = self._app(story="story.wav", ann="ann.wav")
        app._story_i = -1            # 强制下一次推进落在批注上
        self.assertTrue(app._advance_story_segment())
        self.assertEqual(0, app.cues_built, "播批注时不该起算故事高亮")


if __name__ == "__main__":
    unittest.main(verbosity=2)
