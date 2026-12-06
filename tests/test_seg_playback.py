"""投影端分段续播的状态机测试。

守住的语义：
  1. 开关关闭 → 播放清单就是单个 audio_path，行为与旧版一致；
  2. 开启 → 按预先生成的路径顺序续播，一段播完接下一段；
  3. 下一段还没合成好 → **等**，但不能把本轮回答提前判成讲完；
  4. 等太久（后台任务已作废）→ 就此结束，不让孩子对着无声书页干等；
  5. 静音/家长静音 → 不推进（否则会空转几帧就闪完）。

不碰 pygame：voice.play / voice.is_playing 全部 mock。
"""
from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from app import config as C
from app import main as main_mod


def _stub_app(args_no_audio: bool = False, muted: bool = False):
    app = types.SimpleNamespace(
        args=types.SimpleNamespace(no_audio=args_no_audio),
        _parent_muted=muted,
        answer_audio=None,
        answer_text="",
        answer_segments=[],
        _seg_i=0,
        _seg_wait_t=None,
        _answer_received=False,
        _answer_hint_shown=False,
        _answer_started=False,
        _answer_no_audio_t=None,
    )
    for name in ("_set_answer_segments", "_answer_playlist",
                 "_advance_answer_segment", "_on_qa", "_reset_answer",
                 "_set_answer"):
        setattr(app, name, types.MethodType(getattr(main_mod.App, name), app))
    return app


class TestPlaylist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.segs = []
        for i in range(3):
            p = self.dir / f"seg{i}.wav"
            p.write_bytes(b"RIFF0000")
            self.segs.append(str(p))

    def test_switch_off_playlist_is_single(self):
        app = _stub_app()
        app.answer_audio = self.segs[0]
        app._set_answer_segments(self.segs)
        with mock.patch.object(C, "QA_SEG_PLAY", False):
            self.assertEqual([self.segs[0]], app._answer_playlist())

    def test_switch_on_playlist_is_all_segments(self):
        app = _stub_app()
        app.answer_audio = self.segs[0]
        app._set_answer_segments(self.segs)
        with mock.patch.object(C, "QA_SEG_PLAY", True):
            self.assertEqual(self.segs, app._answer_playlist())

    def test_no_audio_path_gives_empty_playlist(self):
        app = _stub_app()
        app._set_answer_segments(None)
        with mock.patch.object(C, "QA_SEG_PLAY", True):
            self.assertEqual([], app._answer_playlist())

    def test_single_segment_stays_single(self):
        app = _stub_app()
        app.answer_audio = self.segs[0]
        app._set_answer_segments([self.segs[0]])
        with mock.patch.object(C, "QA_SEG_PLAY", True):
            self.assertEqual([self.segs[0]], app._answer_playlist())


class TestAdvance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.segs = []
        for i in range(3):
            p = self.dir / f"s{i}.wav"
            p.write_bytes(b"RIFF0000")
            self.segs.append(str(p))
        self.played: list[str] = []
        p = mock.patch("app.main.voice.play",
                       side_effect=lambda path, *a, **k: self.played.append(
                           str(path)))
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(C, "QA_SEG_PLAY", True)
        q.start()
        self.addCleanup(q.stop)
        r = mock.patch.object(C, "T_SEG_WAIT", 8.0)
        r.start()
        self.addCleanup(r.stop)

        self.app = _stub_app()
        self.app.answer_audio = self.segs[0]
        self.app._set_answer_segments(self.segs)

    def test_plays_next_segment_in_order(self):
        self.assertTrue(self.app._advance_answer_segment(0.0))
        self.assertEqual(self.segs[1], self.played[-1])
        self.assertEqual(1, self.app._seg_i)
        self.assertTrue(self.app._advance_answer_segment(0.1))
        self.assertEqual(self.segs[2], self.played[-1])

    def test_returns_false_after_last(self):
        self.app._seg_i = 2
        self.assertFalse(self.app._advance_answer_segment(0.0))
        self.assertEqual([], self.played)

    def test_waits_when_next_not_ready(self):
        Path(self.segs[1]).unlink()
        self.assertTrue(self.app._advance_answer_segment(0.0),
                        "还没合成好时必须返回 True，不能提前判讲完")
        self.assertIsNotNone(self.app._seg_wait_t)
        self.assertEqual([], self.played)

    def test_gives_up_after_deadline(self):
        Path(self.segs[1]).unlink()
        self.assertTrue(self.app._advance_answer_segment(0.0))
        with mock.patch.object(C, "T_SEG_WAIT", 2.0):
            self.assertFalse(self.app._advance_answer_segment(3.0))
        self.assertEqual(len(self.segs), self.app._seg_i, "放弃后不再重试")

    def test_segment_appears_while_waiting(self):
        Path(self.segs[1]).unlink()
        self.assertTrue(self.app._advance_answer_segment(0.0))
        Path(self.segs[1]).write_bytes(b"RIFF0000")
        self.assertTrue(self.app._advance_answer_segment(0.5))
        self.assertEqual(self.segs[1], self.played[-1])
        self.assertIsNone(self.app._seg_wait_t, "播到后要清掉等待计时")

    def test_no_audio_does_not_advance(self):
        app = _stub_app(args_no_audio=True)
        app.answer_audio = self.segs[0]
        app._set_answer_segments(self.segs)
        self.assertFalse(app._advance_answer_segment(0.0))
        self.assertEqual([], self.played)

    def test_parent_muted_does_not_advance(self):
        app = _stub_app(muted=True)
        app.answer_audio = self.segs[0]
        app._set_answer_segments(self.segs)
        self.assertFalse(app._advance_answer_segment(0.0))

    def test_legacy_single_file_never_advances(self):
        app = _stub_app()
        app.answer_audio = self.segs[0]
        app._set_answer_segments(None)
        self.assertFalse(app._advance_answer_segment(0.0))


class TestWiring(unittest.TestCase):
    """结果落地：清单要跟着回答一起清、一起设。"""

    def test_on_qa_records_segments(self):
        app = _stub_app()
        app._on_qa({"audio_path": "/a.wav", "answer": "你好",
                    "audio_segments": ["/a.wav", "/b.wav"]})
        self.assertEqual(["/a.wav", "/b.wav"], app.answer_segments)
        self.assertEqual(0, app._seg_i)
        self.assertTrue(app._answer_received)

    def test_on_qa_without_segments_is_clean(self):
        app = _stub_app()
        app._on_qa({"audio_path": "/a.wav", "answer": "你好"})
        self.assertEqual([], app.answer_segments)

    def test_reset_clears_segments(self):
        app = _stub_app()
        app._set_answer_segments(["/a.wav", "/b.wav"])
        app._reset_answer()
        self.assertEqual([], app.answer_segments)
        self.assertIsNone(app.answer_audio)
        self.assertEqual(0, app._seg_i)

    def test_set_answer_clears_segments(self):
        app = _stub_app()
        app._set_answer_segments(["/a.wav", "/b.wav"])
        app._set_answer("/c.wav")
        self.assertEqual([], app.answer_segments)
        self.assertIsNone(app._seg_wait_t)

    def test_segments_coerced_to_str(self):
        app = _stub_app()
        app._set_answer_segments([Path("/a.wav"), Path("/b.wav")])
        self.assertTrue(all(isinstance(s, str) for s in app.answer_segments))


if __name__ == "__main__":
    unittest.main(verbosity=2)
