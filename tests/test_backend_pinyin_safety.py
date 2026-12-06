"""/api/pinyin 的 layout=ocr 分支必须过 content_safety（与 bar/page 同口径）。

OCR 原位注音会把识别出的书页原文连同拼音一起投给孩子看。旧实现只让
layout=bar/page 的 text 过儿童安全审查，OCR 文本直接 ann.to_dict() 返回，
印刷原文可绕过故事层审查。这里用桩锁住：OCR 文本未经审查不得放行。
"""
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.agents import pinyin_label


def _fake_annotation(text):
    """annotate_inplace 返回的最小 Annotation 桩：to_dict() 带指定 OCR 文本。"""
    return pinyin_label.Annotation(
        text=text, layout="ocr", size=(16, 16), image=None,
        glyphs=[], lines=[text])


class TestPinyinOcrSafety(unittest.TestCase):
    def _post(self, ocr_text):
        ann = _fake_annotation(ocr_text)
        calls = []
        real = main_mod.content_safety.check_text

        def spy(text, **kwargs):
            calls.append((text, dict(kwargs)))
            return real(text, **kwargs)

        # 桩掉所有可能触碰外部资源/真实渲染的点，只验证安全审查这条线：
        #   _save_upload / PIL.Image.open: 不写磁盘、不留打开的文件句柄；
        #   annotate_inplace: 不跑真实 OCR（需要 rapidocr）；
        #   compose / save: 不出图、不落盘。
        with mock.patch.object(main_mod, "_save_upload",
                               return_value=Path("stub.png")), \
             mock.patch("PIL.Image.open", return_value=mock.MagicMock()), \
             mock.patch.object(pinyin_label, "annotate_inplace",
                               return_value=ann), \
             mock.patch.object(pinyin_label, "compose",
                               return_value=mock.MagicMock()), \
             mock.patch.object(pinyin_label, "save", return_value="stub.png"), \
             mock.patch.object(main_mod.content_safety, "check_text", spy):
            client = TestClient(main_mod.app)
            r = client.post(
                "/api/pinyin",
                data={"layout": "ocr", "text": ""},
                files={"image": ("page.png", b"\x89PNG\r\n\x1a\n", "image/png")},
            )
        return r, calls

    def test_ocr_unsafe_text_is_rejected_with_400(self):
        r, calls = self._post("这是一段色情内容")
        self.assertEqual(r.status_code, 400)
        self.assertIn("安全审查", r.json()["detail"])
        # 审查确实针对 OCR 文本、且以 output 口径执行过（不是 400 被误吞/漏审）
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "这是一段色情内容")
        self.assertEqual(calls[0][1].get("stage"), "output")

    def test_ocr_safe_text_passes_and_check_runs(self):
        r, calls = self._post("小兔子在草地上跑")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "小兔子在草地上跑")
        self.assertEqual(calls[0][1].get("stage"), "output")


if __name__ == "__main__":
    unittest.main()
