"""家长语音批注的存储、边界和路径校验。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
