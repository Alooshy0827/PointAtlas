"""投影端音频下载：只落完整 wav，失败不留残片，重复请求不互相截断。"""
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from app import main as main_mod


class _Resp:
    def __init__(self, chunks, error=None):
        self._chunks = chunks
        self._error = error

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        return None

    def iter_bytes(self):
        for c in self._chunks:
            yield c
        if self._error is not None:
            raise self._error


class _Client:
    def __init__(self, resp):
        self.resp = resp
        self.urls = []

    def stream(self, method, url, timeout=None):
        self.urls.append(url)
        return self.resp


def _client(resp):
    c = main_mod.BackendClient(mode="off")
    fake = _Client(resp)
    c._httpx = fake
    return c, fake


def _audio_dir() -> Path:
    return Path(tempfile.gettempdir()) / "pointatlas_audio"


def _cleanup(page_id: str):
    d = _audio_dir()
    for p in list(d.glob(f"{page_id}*")) if d.exists() else []:
        p.unlink(missing_ok=True)


class TestFetchAudio(unittest.TestCase):
    def test_success_writes_complete_file(self):
        pid = f"t_{uuid.uuid4().hex[:8]}"
        c, fake = _client(_Resp([b"RIFF", b"abcd"]))
        try:
            out = c._fetch_audio("/outputs/x.wav", pid)
            self.assertIsNotNone(out)
            self.assertEqual(Path(out).read_bytes(), b"RIFFabcd")
            self.assertFalse(list(_audio_dir().glob("*.part")))
            self.assertTrue(fake.urls[0].endswith("/outputs/x.wav"))
        finally:
            _cleanup(pid)

    def test_interrupted_download_leaves_nothing(self):
        pid = f"t_{uuid.uuid4().hex[:8]}"
        c, _ = _client(_Resp([b"RIFF"], error=OSError("network down")))
        try:
            out = c._fetch_audio("/outputs/x.wav", pid)
            self.assertIsNone(out)
            self.assertFalse((_audio_dir() / f"{pid}.wav").exists())
            self.assertFalse(list(_audio_dir().glob(f"{pid}*.part")))
        finally:
            _cleanup(pid)

    def test_empty_body_rejected(self):
        pid = f"t_{uuid.uuid4().hex[:8]}"
        c, _ = _client(_Resp([]))
        try:
            self.assertIsNone(c._fetch_audio("/outputs/x.wav", pid))
            self.assertFalse((_audio_dir() / f"{pid}.wav").exists())
        finally:
            _cleanup(pid)

    def test_page_id_cannot_escape_temp_dir(self):
        c, _ = _client(_Resp([b"RIFF"]))
        out = c._fetch_audio("/outputs/x.wav", "..\\..\\evil")
        self.assertIsNotNone(out)
        self.assertEqual(Path(out).parent, _audio_dir())
        self.assertNotIn("..", Path(out).name)
        Path(out).unlink(missing_ok=True)

    def test_locked_old_file_still_returns_playable_audio(self):
        """替换被旧句柄挡住时，同页已有完整音频可直接播，不让孩子没声音。"""
        pid = f"t_{uuid.uuid4().hex[:8]}"
        dest = _audio_dir() / f"{pid}.wav"
        _audio_dir().mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"OLD-COMPLETE")
        c, _ = _client(_Resp([b"NEW"]))
        try:
            with mock.patch.object(main_mod.os, "replace",
                                   side_effect=PermissionError("locked")):
                out = c._fetch_audio("/outputs/x.wav", pid)
            self.assertEqual(out, str(dest))
            self.assertEqual(dest.read_bytes(), b"OLD-COMPLETE")
            self.assertFalse(list(_audio_dir().glob(f"{pid}*.part")))
        finally:
            _cleanup(pid)


if __name__ == "__main__":
    unittest.main()
