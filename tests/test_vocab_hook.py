"""识字卡点字 → 生词本：验证投影端 _card_tap 真的把点读的字收进生词本。

不构造完整 App（pygame/相机太重），只用桩对象驱动真实的 App._card_tap 方法，
覆盖"点中汉字才收藏、没停留不收藏、收藏落盘"三条。
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import config as C
from app import main as main_mod
from backend.agents import pinyin_label, vocab


class _Ann:
    def __init__(self, glyph):
        self._g = glyph

    def glyph_at(self, x, y):
        return self._g


def _stub(glyph, fired=True):
    return SimpleNamespace(
        card_ann=_Ann(glyph), card_surf=object(), dwell_fired=fired,
        dwell_pos_px=(5, 5), page_id="p10", _card_fit=(1.0, 0.0, 0.0),
        page_text="", story="",
        machine=SimpleNamespace(state_t0=0.0),
        backend=SimpleNamespace(say=lambda *a, **k: None),
        _submit=lambda *a, **k: None,
        _voice_hint=lambda *a, **k: None,
        _say_async=lambda *a, **k: None,
        _say_queue=[], _say_wait_t=None, _char_expl={}, _dict_char="",
    )


class TestVocabHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_path = vocab.VOCAB_PATH
        vocab.VOCAB_PATH = Path(self.tmp.name) / "vocab.json"

    def tearDown(self):
        vocab.VOCAB_PATH = self._old_path
        self.tmp.cleanup()

    def test_tap_collects_char(self):
        calls = []
        old_add = vocab.add
        vocab.add = lambda *a, **k: calls.append((a, k))
        try:
            g = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
            main_mod.App._card_tap(_stub(g), 1000.0)
        finally:
            vocab.add = old_add
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(args[0], "你")
        self.assertEqual(kwargs.get("pinyin"), "nǐ")
        self.assertEqual(kwargs.get("page_id"), "p10")

    def test_no_dwell_no_collect(self):
        g = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
        main_mod.App._card_tap(_stub(g, fired=False), 1000.0)
        self.assertEqual(vocab.load(), {})

    def test_tap_persists_to_disk(self):
        g = pinyin_label.Glyph(char="好", pinyin="hǎo", box=(0, 0, 10, 10))
        main_mod.App._card_tap(_stub(g), 1000.0)
        main_mod.App._card_tap(_stub(g), 2000.0)
        data = vocab.load()
        self.assertIn("好", data)
        self.assertEqual(data["好"]["count"], 2)
        self.assertEqual(data["好"]["pinyin"], "hǎo")

    def test_quick_point_reads_once_per_cell(self):
        """卡片快速点字：同一格停 0.4 s 即读，手指不离开不重复读。"""
        g = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
        stub = _stub(g, fired=False)
        stub._card_pos_px = (5.0, 5.0)
        stub._card_pos_t = 1000.0
        with mock.patch.object(main_mod.App, "_read_card_glyph") as read:
            main_mod.App._card_tap(stub, 1000.0)
            read.assert_not_called()
            t_fire = 1000.0 + C.T_CARD_TAP_HOLD / 1000.0 + 0.01
            main_mod.App._card_tap(stub, t_fire)
            self.assertEqual(read.call_count, 1)
            main_mod.App._card_tap(stub, t_fire + 0.5)
            self.assertEqual(read.call_count, 1)


    def test_missing_hand_frame_does_not_reset_focus(self):
        """手检漏帧不清点字焦点：累计停留仍要能触发（卡片很亮时常见漏帧）。"""
        g = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
        stub = _stub(g, fired=False)
        stub._card_pos_px = (5.0, 5.0)
        stub._card_pos_t = 1000.0
        with mock.patch.object(main_mod.App, "_read_card_glyph") as read:
            main_mod.App._card_tap(stub, 1000.0)          # 建立焦点
            stub._card_pos_px = None                      # 这一帧没检出手
            stub.dwell_pos_px = None
            main_mod.App._card_tap(stub, 1000.2)
            read.assert_not_called()
            stub._card_pos_px = (5.0, 5.0)
            stub._card_pos_t = 1000.4
            main_mod.App._card_tap(stub, 1000.45)          # 累计 >0.4s → 读一次
            read.assert_called_once()

    def test_same_glyph_not_read_twice_within_debounce(self):
        """停留边沿偶发连续两帧为真（实测 80 ms 读两遍）：同格防抖只读一遍。"""
        g = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
        stub = _stub(g, fired=True)
        stub._card_pos_px = (5.0, 5.0)
        stub._card_pos_t = 1000.0
        with mock.patch.object(main_mod.App, "_read_card_glyph") as read:
            main_mod.App._card_tap(stub, 1000.0)
            main_mod.App._card_tap(stub, 1000.08)   # 防抖窗口内：不重复读
            self.assertEqual(read.call_count, 1)
            main_mod.App._card_tap(stub, 1000.5)    # 过了窗口再点：可以再读
            self.assertEqual(read.call_count, 2)

    def test_different_glyph_not_debounced(self):
        """防抖只压同一格：换一个字仍然立即读。"""
        g1 = pinyin_label.Glyph(char="你", pinyin="nǐ", box=(0, 0, 10, 10))
        g2 = pinyin_label.Glyph(char="好", pinyin="hǎo", box=(20, 0, 10, 10))
        stub = _stub(g1, fired=True)
        stub._card_pos_px = (5.0, 5.0)
        stub._card_pos_t = 1000.0
        with mock.patch.object(main_mod.App, "_read_card_glyph") as read:
            main_mod.App._card_tap(stub, 1000.0)
            stub.card_ann = _Ann(g2)
            stub._card_pos_px = (25.0, 5.0)
            stub._card_pos_t = 1000.06
            main_mod.App._card_tap(stub, 1000.06)
            self.assertEqual(read.call_count, 2)

    def test_pointer_between_cells_snaps_to_nearest(self):
        """指在字格边缘/格间留白：吸附到最近一格，不再"差几毫米没反应"。"""
        ann = pinyin_label.annotate("小白兔", layout="grid", size=(420, 300))
        stub = _stub(ann.glyphs[0])
        stub.card_ann = ann
        box = ann.glyphs[0].box
        g = main_mod.App._card_glyph_near(
            stub, box[0] + box[2] / 2, box[1] + box[3] + 6)
        self.assertIsNotNone(g)
        self.assertEqual(g.char, "小")
        self.assertIsNone(main_mod.App._card_glyph_near(stub, -500.0, -500.0))


if __name__ == "__main__":
    unittest.main()