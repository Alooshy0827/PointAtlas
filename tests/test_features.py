"""功能包注册表测试。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import features


class FeaturePackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name) / "feature_packs.json"
        self.patch = mock.patch.object(features, "STORE", self.store)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_defaults_and_counts(self):
        snap = features.snapshot()
        self.assertIs(snap["ok"], True)
        self.assertIs(snap["enabled"]["core"], True)
        self.assertIs(snap["enabled"]["quiet_bedtime"], False)
        self.assertIs(snap["enabled"]["lit_learning"], True)
        self.assertEqual(snap["available_count"], 4)
        self.assertEqual(len(snap["packs"]), len(features.PACKS))

    def test_toggle_persists(self):
        snap = features.set_enabled("quiet_bedtime", True)
        self.assertIs(snap["enabled"]["quiet_bedtime"], True)
        raw = json.loads(self.store.read_text(encoding="utf-8"))
        self.assertIs(raw["enabled"]["quiet_bedtime"], True)
        self.assertIs(features.is_enabled("quiet_bedtime"), True)
        snap = features.set_enabled("quiet_bedtime", False)
        self.assertIs(snap["enabled"]["quiet_bedtime"], False)

    def test_core_cannot_be_disabled(self):
        with self.assertRaises(ValueError):
            features.set_enabled("core", False)
        self.assertIs(features.snapshot()["enabled"]["core"], True)

    def test_planned_cannot_be_toggled(self):
        with self.assertRaises(ValueError):
            features.set_enabled("bilingual", True)
        self.assertIs(features.snapshot()["enabled"]["bilingual"], False)

    def test_unknown_pack(self):
        with self.assertRaises(KeyError):
            features.set_enabled("no_such_pack", True)

    def test_corrupt_store_falls_back(self):
        self.store.write_text("{not json", encoding="utf-8")
        snap = features.snapshot()
        self.assertIs(snap["enabled"]["core"], True)
        self.assertIs(snap["enabled"]["lit_learning"], True)


if __name__ == "__main__":
    unittest.main()
