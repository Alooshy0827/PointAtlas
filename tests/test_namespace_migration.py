"""PointAtlas 升级必须保留用户配置、已提交的索引和既有画风种子。"""
import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend import config
from backend.agents import style_bible, video_comfy
from tools.migrate_namespace import migrate, translate


class NamespaceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = self.root / ".env"
        self.data = self.root / "data"
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch.object(config, "DATA_DIR", self.data))

    def test_preview_apply_and_repeat_preserve_unrelated_text_and_values(self):
        raw = ("\ufeff# preserved\r\nexport OLD_AUDIO_SR = '44100'\r\n"
               "TOKEN=\"literal OLD_AUDIO_SR\"\r\n"
               "REF=${OLD_AUDIO_SR}\r\nPOINTATLAS_EXPLORE_PORT=18765\r\n"
               "OTHER='multiline\r\nOLD_DB=unchanged'").encode()
        self.env.write_bytes(raw)
        self.assertEqual(migrate(self.root, "OLD"), (2, True))
        self.assertFalse(self.data.exists())
        self.assertEqual(self.env.read_bytes(), raw)
        migrate(self.root, "OLD", apply=True)
        self.assertEqual(self.env.read_bytes(), raw.replace(b"export OLD_", b"export POINTATLAS_")
                         .replace(b"${OLD_", b"${POINTATLAS_"))
        self.assertEqual((self.root / ".env.pre-pointatlas").read_bytes(), raw)
        self.assertEqual(migrate(self.root, "OLD", apply=True), (0, False))

    def test_conflicting_keys_do_not_print_values_or_write_files(self):
        raw = b"POINTATLAS_PORT=12345\nOLD_PORT=54321"
        self.env.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "POINTATLAS_PORT") as error:
            migrate(self.root, "OLD", apply=True)
        self.assertNotIn("54321", str(error.exception))
        self.assertFalse(self.data.exists())
        self.assertEqual(self.env.read_bytes(), raw)

    def test_disabled_settings_in_template_use_new_keys(self):
        self.assertEqual(translate(b"# OLD_DB_PATH=data/old.sqlite3\r\n", "OLD"),
                         b"# POINTATLAS_DB_PATH=data/pointatlas.sqlite3\r\n")

    def test_external_configuration_must_be_migrated_at_source(self):
        with patch.dict(os.environ, OLD_DB="auto"), self.assertRaises(ValueError):
            migrate(self.root, "OLD", apply=True)
        self.assertFalse(self.data.exists())

    def test_committed_wal_data_and_custom_data_dir_survive(self):
        self.env.write_text('OLD_DATA_DIR="library files"\nOLD_DB=sqlite\n', encoding="utf-8")
        library = self.root / "library files"
        library.mkdir()
        src = library / "old.sqlite3"
        with closing(sqlite3.connect(src)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE pages(n INTEGER)")
            db.execute("INSERT INTO pages VALUES(7)")
            db.commit()
            self.assertGreater(Path(str(src) + "-wal").stat().st_size, 0)
            migrate(self.root, "old", apply=True)
        dst = library / "pointatlas.sqlite3"
        self.assertTrue(src.exists())
        with closing(sqlite3.connect(dst)) as db:
            self.assertEqual(db.execute("SELECT n FROM pages").fetchall(), [(7,)])
        self.assertEqual(migrate(self.root, "OLD_", apply=True), (0, False))
        self.assertFalse(self.data.exists())

    def test_custom_db_path_and_default_filename(self):
        self.assertEqual(translate(b"OLD_DB_PATH=archive/special.db", "OLD"),
                         b"POINTATLAS_DB_PATH=archive/special.db")
        self.env.write_bytes(b"OLD_DB_PATH='old.sqlite3' # index")
        with closing(sqlite3.connect(self.root / "old.sqlite3")) as db:
            db.execute("CREATE TABLE books(n INTEGER)")
        migrate(self.root, "OLD", apply=True)
        self.assertEqual(self.env.read_bytes(), b"POINTATLAS_DB_PATH='pointatlas.sqlite3' # index")
        self.assertTrue((self.root / "pointatlas.sqlite3").is_file())

    def test_database_conflict_does_not_replace_or_switch_config(self):
        self.data.mkdir()
        self.env.write_bytes(b"OLD_DB=sqlite")
        for filename,table in (("old.sqlite3", "books"), ("pointatlas.sqlite3", "pages")):
            with closing(sqlite3.connect(self.data / filename)) as db:
                db.execute(f"CREATE TABLE {table}(n INTEGER)")
        with self.assertRaisesRegex(ValueError, "pointatlas.sqlite3"):
            migrate(self.root, "OLD", apply=True)
        self.assertEqual(self.env.read_bytes(), b"OLD_DB=sqlite")
        self.assertFalse((self.data / ".video-seed-v1").exists())

    def test_cache_copies_complete_audio_only_and_refuses_conflict(self):
        cache = self.root / "old_audio"
        cache.mkdir()
        (cache / "p.wav").write_bytes(b"RIFF")
        (cache / "p.wav.part").write_bytes(b"unfinished")
        (self.root / "old_pinyin.wav").write_bytes(b"example")
        migrate(self.root, "OLD", cache_dir=self.root, apply=True)
        dest = self.root / "pointatlas_audio"
        self.assertEqual([f.name for f in dest.iterdir()], ["p.wav"])
        self.assertEqual((dest / "p.wav").read_bytes(), b"RIFF")
        self.assertEqual((self.root / "pointatlas_pinyin.wav").read_bytes(), b"example")
        (dest / "p.wav").write_bytes(b"new")
        with self.assertRaises(ValueError):
            migrate(self.root, "OLD", cache_dir=self.root, apply=True)
        self.assertEqual((dest / "p.wav").read_bytes(), b"new")

    def test_replay_old_seed_with_current_marker_and_no_duplicate_style(self):
        img = self.root / "page.png"
        img.write_bytes(b"test page")
        text = style_bible.apply("翻书")
        original = text.replace("[pointatlas-style-v1]", "[old-style-v1]")
        self.assertNotEqual(text, original)
        def expected(prompt):
            digest = hashlib.sha256(img.read_bytes() + b"\x00" + prompt.encode()).digest()
            return int.from_bytes(digest[:4], "big") & 0x7fffffff
        self.assertEqual(video_comfy.stable_seed(img, text), expected(text))
        migrate(self.root, "OLD", apply=True)
        self.assertEqual(style_bible.apply(original), text)
        self.assertEqual(style_bible.apply(text), text)
        self.assertEqual(video_comfy.stable_seed(img, text), expected(original))
        self.assertEqual(video_comfy.stable_seed(img, original), expected(original))
        self.assertEqual(video_comfy.stable_seed(img, "未加画风"), expected("未加画风"))

    def test_reject_invalid_prefix(self):
        for prefix in ("../other", "", "POINTATLAS"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                migrate(self.root, prefix, apply=True)

    def test_unreadable_seed_metadata_does_not_block_video(self):
        prompt = style_bible.apply("翻页")
        self.data.mkdir()
        (self.data / ".video-seed-v1").write_bytes(b"\xff")
        with self.assertWarns(RuntimeWarning):
            self.assertEqual(style_bible.seed_text(prompt), prompt)
