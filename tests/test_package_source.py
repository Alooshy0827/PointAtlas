"""离线包应能运行现有网页，不夹带本机数据或旧设备入口。"""
import re
import unittest
from pathlib import Path

from tools.package_source import GUIDE, ROOT, START, VIDEO, iter_files


class TestExperiencePackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {p.relative_to(ROOT).as_posix() for p in iter_files(ROOT)}

    def test_web_and_guide_assets(self):
        required = {START, GUIDE, VIDEO, "tools/launch_experience.py", "run_explore.py",
                    "backend/explore_web.py", "backend/explore_limits.py", "frontend/explore.html", "frontend/assets/explore.js",
                    "frontend/home/index.html", "pointatlas-home/src/components/MaterialCredits.vue"}
        guide = (ROOT / GUIDE).read_text(encoding="utf-8")
        required.update(re.findall(r'(?:src|href)="(frontend/[^"]+)"', guide))
        self.assertFalse(required - self.files)
        for name in self.files:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_exclude_local_data_and_device_code(self):
        for name in self.files:
            self.assertFalse(name.startswith(("app/", "data/", ".git/", "backend/main.py")), name)
            self.assertNotIn(Path(name).name, {"run_web.py", "launcher.py", "calib.json", ".env"})
            self.assertFalse({"__pycache__", "node_modules", ".venv"} & set(Path(name).parts), name)
            self.assertNotIn(Path(name).suffix, {".pem", ".key", ".db", ".log", ".pyc"}, name)
