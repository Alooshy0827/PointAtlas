"""C09：官方素材清单导入（顺序/必选/点击步骤/双 wav 命名）。"""
import json
import tempfile
import unittest
from pathlib import Path

from tools import import_official_suite


class TestOfficialSuite(unittest.TestCase):
    def test_script_order_required_click_and_double_wav(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "绘本素材"
            folder = root / "中文绘本01"
            folder.mkdir(parents=True)
            (root / "中文绘本01.pdf").write_bytes(b"%PDF-1.4 test")
            (root / "中文绘本01.txt").write_text(
                "01. 播放\n"
                "02. 找到小兔子 （必选）\n"
                "    [点击] 点击小兔子 | 暂停并展示信息 （必选）\n"
                "03. Continue\n",
                encoding="utf-8")
            for name in ("01.wav", "02(必选).wav", "03(必选)wav.wav"):
                (folder / name).write_bytes(b"RIFF" + b"\0" * 64)
            out = Path(td) / "suite.json"
            m = import_official_suite.import_suite(Path(td), out)
            self.assertEqual(m["summary"]["errors"], 0)
            self.assertEqual(m["summary"]["queries"], 3)
            rows = m["rows"]
            self.assertEqual([r["query_id"] for r in rows],
                             ["中文绘本01_001", "中文绘本01_002",
                              "中文绘本01_003"])
            self.assertEqual(rows[1]["task_type"], "locate")
            self.assertTrue(rows[1]["required"])
            self.assertTrue(rows[1]["has_click"])
            self.assertIn("点击小兔子", rows[1]["click_text"])
            self.assertTrue(rows[2]["audio_path"].endswith("03(必选)wav.wav"))
            self.assertTrue(out.is_file())
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))
                             ["summary"]["queries"], 3)


if __name__ == "__main__":
    unittest.main()
