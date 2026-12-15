"""契约：运行时代码读取的环境变量必须在 .env.example 中登记。

防止再次出现「交接命令写 OLLAMA_MODEL、代码却读 OLLAMA_VLM_MODEL」这类漂移。
只扫描字面量键；动态拼接的变量名不在范围内。
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _runtime_keys() -> set[str]:
    keys: set[str] = set()
    for group in ("app", "backend"):
        for path in sorted((ROOT / group).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            keys |= set(re.findall(
                r'os\.(?:getenv|environ\.get)\(\s*["\']([A-Z][A-Z0-9_]+)["\']',
                text))
            # 封装函数（video_cloud._env / app.config._env_float 等）同样算登记范围
            keys |= set(re.findall(
                r'_env(?:_float|_int|_bool)?\(\s*["\']([A-Z][A-Z0-9_]+)["\']',
                text))
    return keys


class TestEnvExample(unittest.TestCase):
    def test_all_runtime_keys_documented(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8-sig")
        documented = set(re.findall(r'([A-Z][A-Z0-9_]+)\s*=', text))
        missing = sorted(_runtime_keys() - documented)
        self.assertEqual([], missing, f".env.example 未登记：{missing}")

    def test_critical_keys_are_active_lines(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8-sig")
        for key in ("OLLAMA_VLM_MODEL", "OLLAMA_LLM_MODEL", "POINTATLAS_AUDIO_SR",
                    "BOOK_VIDEO_MIN_W", "BOOK_VIDEO_MIN_H", "BOOK_VIDEO_FPS",
                    "BOOK_VIDEO_MAX_S", "POINTATLAS_VIDEO_PREFETCH",
                    "WAN14_TARGET_PX", "WAN14_FRAMES_FAST"):
            with self.subTest(key=key):
                self.assertRegex(text, rf"(?m)^{key}=", f"{key} 必须是生效行")

    def test_invalid_ollama_model_not_advertised(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8-sig")
        self.assertNotRegex(text, r"(?m)^OLLAMA_MODEL=",
                            "OLLAMA_MODEL 不是代码读取的变量，不能写成生效配置")
        # 2026-11-15 真机最终口径：3B VLM + 7B LLM；8B thinking 版已实测否决。
        expected = {"OLLAMA_VLM_MODEL": "qwen25vl3b",
                    "OLLAMA_LLM_MODEL": "qwen25-7b"}
        for key, val in expected.items():
            with self.subTest(key=key):
                self.assertRegex(text, rf"(?m)^{key}={re.escape(val)}$",
                                 f"{key} 真机默认必须是 {val}")
        cfg = (ROOT / "backend/config.py").read_text(encoding="utf-8-sig")
        for key, val in expected.items():
            with self.subTest(key=key):
                self.assertIn(f'os.getenv("{key}", "{val}")', cfg,
                              f"backend/config.py 的 {key} 默认值未同步")
        self.assertNotRegex(text, r"(?m)^OLLAMA_(?:VLM|LLM)_MODEL=qwen3-vl:8b$",
                            "8B thinking 版已真机否决，不能写成生效默认")


if __name__ == "__main__":
    unittest.main()
