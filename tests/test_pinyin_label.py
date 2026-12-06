"""拼音注音：逐字对齐、多音字、折行、出图与叠加。

不加载模型、不开窗口；只验排版逻辑与 PNG 产物。
"""
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from backend.agents import pinyin_label as P

TEXT = "小兔子在草地上跑，风把它的耳朵吹得摇摇晃晃。"
LONG_TEXT = ("小猫戴着黑框眼镜，穿着白衬衫和黑裤子，手里拿着一个放大镜，好奇地盯着桌子上的玩具熊。"
             "玩具熊旁边坐着一个毛茸茸的小圆圈，它正愉快地转着圈。"
             "这时，小红和小明带着他们的动物玩具跑了过来，他们看到小和尚手中的书发出淡黄色的光芒，"
             "眼中闪烁着好奇的光芒。")


class TestTokens(unittest.TestCase):
    def test_len_matches_source(self):
        s = "小兔子，跑！ABC 123。"
        toks = P.tokens(s)
        self.assertEqual([t["char"] for t in toks], list(s))


class TestSaveAtomic(unittest.TestCase):
    def test_save_commits_and_leaves_no_part(self):
        img = Image.new("RGB", (40, 20), (255, 255, 255))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "card.png"
            P.save(img, p)
            self.assertEqual(list(Path(d).glob("*.part*")), [])
            with Image.open(p) as got:
                self.assertEqual(got.size, (40, 20))

    def test_failure_keeps_old_file(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "card.png"
            p.write_bytes(b"OLD-COMPLETE")
            with mock.patch.object(Image.Image, "save",
                                   side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    P.save(Image.new("RGB", (10, 10)), p)
            self.assertEqual(p.read_bytes(), b"OLD-COMPLETE")
            self.assertEqual(list(Path(d).glob("*.part*")), [])

    def test_non_han_not_annotated(self):
        toks = P.tokens("兔1，")
        self.assertTrue(toks[0]["pinyin"])
        self.assertIsNone(toks[1]["pinyin"])
        self.assertIsNone(toks[2]["pinyin"])

    def test_polyphone_by_phrase(self):
        self.assertEqual([t["pinyin"] for t in P.tokens("长大")], ["zhǎng", "dà"])
        self.assertEqual([t["pinyin"] for t in P.tokens("长度")], ["cháng", "dù"])

    def test_number_style(self):
        got = [t["pinyin"] for t in P.tokens("长大", tone="number")]
        self.assertEqual(got, ["zhang3", "da4"])

    def test_empty(self):
        self.assertEqual(P.tokens(""), [])


class TestSpell(unittest.TestCase):
    """点字朗读的拼读：声母 → 韵母 → 整音节。"""

    def test_strip_tone(self):
        self.assertEqual(P.strip_tone("zhuàng"), "zhuang")
        self.assertEqual(P.strip_tone("lǜ"), "lv")
        self.assertEqual(P.strip_tone("ma1"), "ma")

    def test_split(self):
        self.assertEqual(P.split_syllable("zhuàng"), ("zh", "uang", "zhuang"))
        self.assertEqual(P.split_syllable("wǒ"), ("w", "o", "wo"))

    def test_whole_syllable_not_split(self):
        ini, fin, whole = P.split_syllable("zhī")
        self.assertEqual((ini, whole), ("", "zhi"))

    def test_letters_mode(self):
        self.assertEqual(P.spell_syllable("zhuàng"), "zh，uang，zhuang")

    def test_hanzi_mode(self):
        self.assertEqual(P.spell_syllable("zhǎng", mode="hanzi"), "知，昂，zhang")

    def test_empty(self):
        self.assertEqual(P.spell_syllable(""), "")

    def test_speech_has_no_latin(self):
        """拼读话术不能含拉丁字母：本机中文 TTS 读字母会静音（点字"没声音"）。"""
        out = P.spell_for_speech("布", "bù", "hanzi")
        self.assertEqual(out, "布。玻，乌，布")
        self.assertIsNone(re.search(r"[A-Za-z]", out))

    def test_whole_syllable_reads_char(self):
        self.assertEqual(P.spell_for_speech("衣", "yī", "hanzi"), "衣")

    def test_letters_mode_falls_back_to_char(self):
        """配置仍是 letters 时也不能把纯字母串交给 TTS。"""
        self.assertEqual(P.spell_for_speech("布", "bù", "letters"), "布")


class TestWrap(unittest.TestCase):
    def test_preserves_text(self):
        lines = P.wrap(TEXT, 6)
        self.assertEqual("".join(lines), TEXT)

    def test_no_line_starts_with_punct(self):
        for ln in P.wrap(TEXT, 6):
            self.assertNotIn(ln[0], "，。！？；、")

    def test_line_width_bounded(self):
        for ln in P.wrap(TEXT, 6):
            self.assertLessEqual(len(ln), 7)      # 允许标点跟在行尾多一个

    def test_sentence_only_does_not_cut_at_comma(self):
        toks = P.tokens(TEXT)
        lines = P.wrap_tokens(toks, 6, sentence_only=True)
        self.assertLessEqual(len(lines), 4)
        self.assertEqual("".join(t["char"] for ln in lines for t in ln), TEXT)


class TestAnnotate(unittest.TestCase):
    def test_bar_shape_and_glyphs(self):
        ann = P.annotate(TEXT, layout="bar", size=(960, 540))
        self.assertEqual(ann.image.mode, "RGBA")
        self.assertEqual(ann.image.size, (960, 540))
        self.assertEqual(len(ann.glyphs), 20)          # 20 个汉字，标点不注音
        for g in ann.glyphs:
            x, y, w, h = g.box
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(x + w, 960)
            self.assertLessEqual(y + h, 540)
            self.assertIsNotNone(g.pinyin)

    def test_page_layout(self):
        ann = P.annotate(TEXT, layout="page", size=(960, 540))
        self.assertEqual(ann.layout, "page")
        self.assertEqual(len(ann.glyphs), 20)

    def test_grid_layout_flattens_lines_and_enlarges_pinyin(self):
        """识字卡不继承原书换行：压成均匀字格，拼音字号明显放大。"""
        text = "小白兔，白又白。\n两只耳朵竖起来。"
        ann = P.annotate(text, layout="grid", size=(1228, 907))
        self.assertEqual(ann.layout, "grid")
        self.assertEqual("".join(ann.lines), "小白兔，白又白。两只耳朵竖起来。")
        self.assertEqual(len(ann.glyphs), 13)          # 13 个汉字（标点不注音）
        self.assertGreaterEqual(ann.pinyin_size, int(ann.font_size * 0.46))
        for g in ann.glyphs:
            x, y, w, h = g.box
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(x + w, ann.size[0])
            self.assertLessEqual(y + h, ann.size[1])

    def test_grid_text_never_clipped(self):
        """识字格按真实字墨排版：任何长度下字形都不能被画到图外（现场"字被裁切"）。"""
        text = "春眠不觉晓处处闻啼鸟夜来风雨声花落知多少" * 2
        ann = P.annotate(text, layout="grid", size=(1289, 907))
        bbox = ann.image.split()[3].getbbox()
        self.assertIsNotNone(bbox)
        self.assertGreater(bbox[0], 2)
        self.assertGreater(bbox[1], 2)
        self.assertLess(bbox[2], ann.size[0] - 2)
        self.assertLess(bbox[3], ann.size[1] - 2)

    def test_grid_pages_short_text_stays_single_page(self):
        pages, metrics = P.grid_pages("小白兔，白又白。", (1228, 907))
        self.assertEqual(len(pages), 1)
        self.assertGreaterEqual(metrics["hz_size"], P.GRID_MIN_HZ)
        self.assertEqual("".join(t["char"] for t in pages[0]), "小白兔，白又白。")

    def test_grid_pages_long_text_splits_at_readable_size(self):
        """一页放不下就分页：不再把 200 多字压成 20 px 挤在一条窄栏里。"""
        text = "从前有座山，山里有座庙，庙里有个小和尚。"
        pages, metrics = P.grid_pages(text * 10, (1290, 907))
        self.assertGreater(len(pages), 1)
        self.assertGreaterEqual(metrics["hz_size"], P.GRID_MIN_HZ)
        joined = "".join(t["char"] for c in pages for t in c)
        self.assertEqual(joined, text * 10)

    def test_grid_pages_fill_safe_area(self):
        """分页后的每页仍要铺满安全区：宽度不被浪费在一条窄栏。"""
        text = ("从前有座山，山里有座庙，庙里有个小和尚。" * 10)
        pages, metrics = P.grid_pages(text, (1290, 907))
        ann = P.render_grid(pages[0], (1290, 907), metrics)
        xs = [g.box[0] for g in ann.glyphs]
        xe = [g.box[0] + g.box[2] for g in ann.glyphs]
        self.assertGreater((max(xe) - min(xs)) / 1290, 0.85)

    def test_grid_pages_reserve_room_for_turn_buttons(self):
        text = "从前有座山，山里有座庙，庙里有个小和尚。" * 10
        pages, padded = P.grid_pages(text, (1290, 907), side_pad=118)
        self.assertGreaterEqual(padded["pad"], 110)
        ann = P.render_grid(pages[0], (1290, 907), padded)
        xs = [g.box[0] for g in ann.glyphs]
        xe = [g.box[0] + g.box[2] for g in ann.glyphs]
        self.assertGreaterEqual(min(xs), padded["pad"] - 2)
        self.assertLessEqual(max(xe), 1290 - padded["pad"] + 2)

    def test_grid_page_render_never_clipped(self):
        text = "春眠不觉晓处处闻啼鸟夜来风雨声花落知多少" * 6
        pages, metrics = P.grid_pages(text, (1289, 907))
        for chunk in pages:
            ann = P.render_grid(chunk, (1289, 907), metrics)
            bbox = ann.image.split()[3].getbbox()
            self.assertIsNotNone(bbox)
            self.assertGreater(bbox[0], 2)
            self.assertGreater(bbox[1], 2)
            self.assertLess(bbox[2], ann.size[0] - 2)
            self.assertLess(bbox[3], ann.size[1] - 2)

    def test_page_lines_break_at_punct(self):
        # 卡片要像识字卡：3 行大字，行末落在逗号/句号，且「吹得」不被拆开
        ann = P.annotate(TEXT, layout="page", size=(1920, 1080))
        self.assertEqual(len(ann.lines), 3)
        self.assertTrue(ann.lines[0].endswith("，"))
        self.assertTrue(ann.lines[-1].endswith("。"))
        for ln in ann.lines:
            self.assertNotIn(ln[0], "得地了着过们么")

    def test_explicit_per_line(self):
        ann = P.annotate(TEXT, per_line=4, size=(960, 540))
        self.assertTrue(all(len(ln) <= 5 for ln in ann.lines))

    def test_long_text_adds_lines_and_keeps_large_native_glyphs(self):
        ann = P.annotate(LONG_TEXT, layout="page", size=(1228, 907))
        self.assertEqual(len(ann.glyphs), 111)
        self.assertEqual("".join(ann.lines), LONG_TEXT)
        self.assertGreater(len(ann.lines), 3)
        self.assertGreaterEqual(ann.font_size, 52)
        self.assertGreaterEqual(ann.pinyin_size, 18)
        for ln in ann.lines:
            self.assertNotIn(ln[0], "得地了着过们么")
        for g in ann.glyphs:
            x, y, w, h = g.box
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 36)
            self.assertLessEqual(x + w, ann.size[0])
            self.assertLessEqual(y + h, ann.size[1] - 36)

    def test_ocr_layout_not_implemented(self):
        with self.assertRaises(NotImplementedError):
            P.annotate(TEXT, layout="ocr")

    def test_unknown_layout(self):
        with self.assertRaises(ValueError):
            P.annotate(TEXT, layout="nope")

    def test_no_han_raises(self):
        with self.assertRaises(ValueError):
            P.annotate("ABC 123。")

    def test_glyph_hit_test(self):
        ann = P.annotate(TEXT, size=(960, 540))
        g = ann.glyphs[0]
        x, y, w, h = g.box
        self.assertIs(ann.glyph_at(x + w / 2, y + h / 2), g)
        self.assertIsNone(ann.glyph_at(-5, -5))

    def test_draws_pixels(self):
        ann = P.annotate(TEXT, size=(640, 360))
        self.assertGreater(ann.image.getextrema()[3][1], 0)

    def test_to_dict(self):
        d = P.annotate(TEXT, size=(640, 360)).to_dict()
        self.assertEqual(d["glyphs"][0]["char"], "小")
        self.assertEqual(d["size"], [640, 360])
        self.assertEqual(len(d["lines"]), len(P.annotate(TEXT, size=(640, 360)).lines))


class TestCompose(unittest.TestCase):
    def test_additive_keeps_black_background(self):
        ann = P.annotate("兔子", size=(400, 200))
        out = P.compose(Image.new("RGB", (400, 200), (0, 0, 0)), ann)
        self.assertEqual(out.getpixel((0, 0)), (0, 0, 0))
        g = ann.glyphs[0]
        x, y, w, h = g.box
        ink = out.crop((x, y, x + w, y + h)).getextrema()
        self.assertGreater(max(channel[1] for channel in ink), 60)

    def test_base_image_kept(self):
        base = Image.new("RGB", (400, 200), (30, 30, 30))
        out = P.compose(base, P.annotate("兔子", size=(400, 200)))
        self.assertGreaterEqual(min(out.getpixel((0, 0))), 30)

    def test_save_and_info(self):
        with tempfile.TemporaryDirectory() as d:
            p = P.save(P.annotate("兔子", size=(320, 200)).image,
                       Path(d) / "pinyin.png")
            self.assertTrue(Path(p).exists())
            with Image.open(p) as im:
                self.assertEqual(im.mode, "RGBA")
        self.assertIn("bar", P.info()["layouts"])


class TestSpeakForChar(unittest.TestCase):
    """点字朗读：多音字不能单读，要用本页真词锁音。"""

    def test_polyphone_uses_page_word(self):
        self.assertEqual(P.speak_for_char("长", "zhǎng", "他长大了"), "长大")
        self.assertEqual(P.speak_for_char("行", "háng", "去银行"), "银行")

    def test_monophonic_keeps_char(self):
        self.assertEqual(P.speak_for_char("春", "chūn", "春天来了"), "春")
        self.assertEqual(P.speak_for_char("壮", "zhuàng", "很强壮"), "壮")

    def test_no_latin_or_bare_spelling(self):
        out = P.speak_for_char("长", "zhǎng", "")
        self.assertIsNone(re.search(r"[A-Za-z]", out))
        self.assertTrue(out)


class TestWordExample(unittest.TestCase):
    """字→词组词：只教词库里真实存在的双字词，绝不猜假词。"""

    def test_lexicon_loaded(self):
        self.assertGreater(len(P._word_lexicon()), 1000)

    def test_forward_bigram(self):
        self.assertEqual(P.word_example("乌", "乌龟在沙漠里"), "乌龟")

    def test_backward_bigram(self):
        self.assertEqual(P.word_example("龟", "乌龟在沙漠里"), "乌龟")

    def test_known_word_in_context(self):
        self.assertEqual(P.word_example("天", "天空很蓝"), "天空")
        self.assertEqual(P.word_example("沙", "沙漠里很热"), "沙漠")

    def test_fake_word_rejected(self):
        # "小和"看似成词实则不是：词库没有就返回空，不教假词
        self.assertEqual(P.word_example("和", "小和你好"), "")

    def test_particle_returns_empty(self):
        self.assertEqual(P.word_example("了", "他来了"), "")

    def test_empty_and_non_han(self):
        self.assertEqual(P.word_example("", "天空"), "")
        self.assertEqual(P.word_example("天", ""), "")
        self.assertEqual(P.word_example("A", "ABC"), "")

    def test_returned_word_is_real_substring(self):
        text = "小兔子在草地上跑，天空很蓝，乌龟在沙漠里。"
        for ch in "兔草天乌沙":
            w = P.word_example(ch, text)
            if w:
                self.assertEqual(len(w), 2)
                self.assertIn(ch, w)
                self.assertIn(w, text)
                self.assertIn(w, P._word_lexicon())


class TestLessonSentence(unittest.TestCase):
    """点字话术：“这是中间的中，读音叫做中。”"""

    def test_uses_word_from_page(self):
        self.assertEqual(P.lesson_sentence("长", "zhǎng", "他长大了"),
                         "这是长大的长，读音叫做长。")

    def test_common_word_missing_from_lexicon(self):
        # pypinyin 词库没收“中间/春天”，用相邻两字补上，读音必须对得上
        self.assertEqual(P.lesson_sentence("中", "zhōng", "中间有个洞"),
                         "这是中间的中，读音叫做中。")
        self.assertEqual(P.lesson_sentence("春", "chūn", "春天来了"),
                         "这是春天的春，读音叫做春。")

    def test_loose_word_rejects_cross_word_fragment(self):
        # “大和尚”不能因为相邻两字被切成“大和”教给孩子
        self.assertEqual(P.lesson_sentence("大", "dà", "大和尚来了"),
                         "这是大字，读音叫做大。")

    def test_fallback_without_word(self):
        self.assertEqual(P.lesson_sentence("布", "bù", ""),
                         "这是布字，读音叫做布。")

    def test_no_latin_in_sentence(self):
        out = P.lesson_sentence("长", "zhǎng", "他长大了")
        self.assertIsNone(re.search(r"[A-Za-z]", out))

    @unittest.skipUnless(P._tts_lexicon(), "本机缺少 TTS 词库")
    def test_speech_uses_tts_homophone_for_polyphone(self):
        # 本机 TTS 把单字“长”按 cháng 读；zhǎng 必须换成同音“掌”
        self.assertEqual(P._syllable_for("长", "zhǎng"), "掌")
        self.assertEqual(P._syllable_for("长", "cháng"), "长")
        self.assertEqual(P.lesson_speech("长", "zhǎng", "他长大了"),
                         "这是掌大的掌，读音叫做掌。")


if __name__ == "__main__":
    unittest.main()
