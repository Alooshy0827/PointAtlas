"""原位注音：OCR 字框切分 + 拼音贴到原字上方。

切分逻辑纯离线；整页识别需要 rapidocr-onnxruntime（本机已装，缺依赖时跳过）。
"""
import unittest

from PIL import Image, ImageDraw, ImageFont

from backend.agents import ocr_text
from backend.agents import pinyin_label as P

TEXT_LINES = ["小兔子在草地上跑，", "风把它的耳朵吹得", "摇摇晃晃。"]


def cjk_font(size):
    path = P.font_path()
    if path is None:
        raise unittest.SkipTest("渲染 OCR 样本需要系统中文字体或 PINYIN_FONT")
    return ImageFont.truetype(str(path), size)


def page_image():
    img = Image.new("RGB", (900, 700), (246, 243, 236))
    d = ImageDraw.Draw(img)
    f = cjk_font(52)
    y = 140
    for ln in TEXT_LINES:
        d.text((120, y), ln, font=f, fill=(30, 28, 26))
        y += 100
    return img


def _iou(a, b) -> float:
    """两个 (x,y,w,h) 的交并比。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def rendered_line(text: str, spacing: int = 0, size: int = 64):
    """渲染一行字，返回 (图, 行四边形, 每字真值框)。"""
    img = Image.new("RGB", (1600, 260), (250, 248, 243))
    d = ImageDraw.Draw(img)
    f = cjk_font(size)
    x, y = 60, 50
    truth, left = [], 60 - spacing / 2
    for ch in text:
        adv = f.getlength(ch)
        right = x + adv + spacing / 2
        # 真值 = 版面字格（含半个字距），与"字框可点击/贴拼音"的口径一致
        truth.append((int(round(left)), y, int(round(right - left)),
                      int(round(size * 1.2))))
        d.text((x, y), ch, font=f, fill=(25, 25, 25))
        x += adv + spacing
        left = right
    box = d.textbbox((60, 50), text, font=f)
    quad = [(box[0] - 8, box[1] - 10), (x + 6, box[1] - 10),
            (x + 6, box[3] + 12), (box[0] - 8, box[3] + 12)]
    return img, quad, truth


def rendered_column(text: str, size: int = 64):
    """渲染一列竖排字，返回 (图, 列四边形, 每字真值框)。"""
    img = Image.new("RGB", (300, 760), (250, 248, 243))
    d = ImageDraw.Draw(img)
    f = cjk_font(size)
    x, y = 90, 60
    truth = []
    for ch in text:
        truth.append((x - 6, y, int(size * 1.2), int(size * 1.2)))
        d.text((x, y), ch, font=f, fill=(25, 25, 25))
        y += size + 18
    quad = [(x - 18, 46.0), (x + size + 12, 46.0),
            (x + size + 12, y - 4.0), (x - 18, y - 4.0)]
    return img, quad, truth


class TestSplit(unittest.TestCase):
    def test_boxes_inside_quad_and_ordered(self):
        quad = [(100.0, 200.0), (500.0, 200.0), (500.0, 260.0), (100.0, 260.0)]
        cells = ocr_text.split_chars(quad, "小兔子在")
        self.assertEqual(len(cells), 4)
        xs = [c["box"][0] for c in cells]
        self.assertEqual(xs, sorted(xs))
        for c in cells:
            x, y, w, h = c["box"]
            self.assertTrue(100 <= x and x + w <= 500)
            self.assertTrue(200 <= y and y + h <= 260)

    def test_fullwidth_punct_takes_one_cell(self):
        """中文标点是全角的，占满一格——早先按半格算，逗号一多字框就越切越偏。"""
        quad = [(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)]
        cells = ocr_text.split_chars(quad, "字，")
        self.assertEqual(cells[0]["box"][2], cells[1]["box"][2])

    def test_ascii_takes_half_cell(self):
        quad = [(0.0, 0.0), (150.0, 0.0), (150.0, 50.0), (0.0, 50.0)]
        cells = ocr_text.split_chars(quad, "字A")
        self.assertLess(cells[1]["box"][2], cells[0]["box"][2])

    def test_unit_weights(self):
        self.assertEqual(ocr_text._units("字"), [1.0])
        self.assertEqual(ocr_text._units("，"), [1.0])
        self.assertEqual(ocr_text._units("A1"), [0.5, 0.5])

    def test_book_title_marks_are_fullwidth(self):
        """《》 是 U+300A/B，不在旧 PUNCT 集合里，曾按 0.6 格算导致整行左移一格。"""
        self.assertEqual(ocr_text._units("《给》"), [1.0, 1.0, 1.0])
        self.assertEqual(ocr_text._units("、"), [1.0])
        self.assertEqual(ocr_text._units("“好”"), [1.0, 1.0, 1.0])

    def test_ink_gap_locates_single_glyph(self):
        """有灰度图时按真实墨迹分块：四块墨迹对应四个字框，且首尾相接。"""
        import numpy as np
        gray = np.full((100, 400), 255, np.uint8)
        ink = ((10, 45), (55, 90), (100, 135), (150, 185))
        for a, b in ink:
            gray[35:65, a:b] = 0
        quad = [(10.0, 20.0), (200.0, 20.0), (200.0, 80.0), (10.0, 80.0)]
        cells = ocr_text.split_chars(quad, "字字字字", gray)
        for cell, (a, b) in zip(cells, ink):
            x, _y, w, _h = cell["box"]
            self.assertLessEqual(x, a + 1, cell)          # 字框从缝里开始
            self.assertGreaterEqual(x + w, b - 1, cell)   # 且把墨迹包住
        # 相邻字框首尾相接，点字命中不会漏缝
        for left, right in zip(cells, cells[1:]):
            edge = left["box"][0] + left["box"][2]
            self.assertLessEqual(abs(edge - right["box"][0]), 2)

    def test_without_gray_keeps_estimate(self):
        quad = [(10.0, 20.0), (310.0, 20.0), (310.0, 80.0), (10.0, 80.0)]
        cells = ocr_text.split_chars(quad, "字字字字")
        right_edge = cells[0]["box"][0] + cells[0]["box"][2]
        self.assertEqual(right_edge, 85)

    def test_glyph_iou_on_rendered_page(self):
        """渲染页 + 真实字身宽：单字框与照片级真值的 IoU 要不低于 0.45。

        宽字距是旧实现最容易翻车的场景——按字数等分时切点整块偏到
        下一个字上，IoU 会掉到 0.1 附近。
        """
        import numpy as np
        text = "小兔子跑"
        img, quad, truth = rendered_line(text, spacing=46)
        cells = ocr_text.split_chars(quad, text, np.asarray(img.convert("L")))
        ious = [_iou(c["box"], t) for c, t in zip(cells, truth)]
        self.assertGreater(min(ious), 0.45, ious)

    def test_vertical_line_located_in_order(self):
        """竖排：字序沿列方向，字框必须逐字向下排。"""
        import numpy as np
        text = "山谷"
        img, quad, truth = rendered_column(text)
        cells = ocr_text.split_chars(quad, text, np.asarray(img.convert("L")))
        self.assertLess(cells[0]["box"][1], cells[1]["box"][1])
        ious = [_iou(c["box"], t) for c, t in zip(cells, truth)]
        self.assertGreater(min(ious), 0.4, ious)


@unittest.skipUnless(ocr_text.available(), "未安装 rapidocr-onnxruntime")
class TestInplace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = page_image()

    def test_lines_recognised(self):
        rows = ocr_text.lines(self.img)
        joined = "".join(r["text"] for r in rows)
        self.assertIn("小兔子", joined)
        self.assertGreaterEqual(len(rows), 2)

    def test_annotate_inplace(self):
        ann = P.annotate_inplace(self.img)
        self.assertEqual(ann.layout, "ocr")
        self.assertEqual(ann.image.size, self.img.size)
        self.assertGreater(len(ann.glyphs), 10)
        for g in ann.glyphs:
            x, y, w, h = g.box
            self.assertTrue(0 <= x and x + w <= self.img.size[0])
            self.assertTrue(0 <= y and y + h <= self.img.size[1])
            self.assertIsNotNone(g.pinyin)
        # 拼音贴在字上方：字框中心上方应有像素
        g = ann.glyphs[0]
        x, y, w, h = g.box
        band = ann.image.crop((x, max(0, y - h), x + w, y))
        self.assertGreater(band.getextrema()[3][1], 0)

    def test_no_text_raises(self):
        blank = Image.new("RGB", (400, 300), (255, 255, 255))
        with self.assertRaises(ValueError):
            P.annotate_inplace(blank)


class _FakeOCR:
    def __init__(self, rows):
        self.rows = rows

    def __call__(self, arr):
        return self.rows, 0.0


class TestLinesRobust(unittest.TestCase):
    def test_bad_rows_do_not_kill_page(self):
        """引擎换版本/半坏行时，只丢坏行，不能让整页 OCR 抛崩。"""
        img, quad, _ = rendered_line("小兔")
        rows = [
            "garbage",
            [[0, 0], [1, 0], [1, 1]],          # 非四边形
            [quad, "小兔", 0.92],
            [sum(([x, y] for x, y in quad), []), "小兔", 0.88],  # 扁平 8 坐标
            [quad, "坏分", "not-a-number"],     # 分数不是数
            [[0, 0], [1, 0], [1, 1], [0, 1]],   # 缺 text/score
        ]
        old = ocr_text._ENGINE
        ocr_text._ENGINE = _FakeOCR(rows)
        try:
            out = ocr_text.lines(img)
        finally:
            ocr_text._ENGINE = old
        self.assertEqual([r["text"] for r in out], ["小兔", "小兔"])
        for r in out:
            self.assertEqual(len(r["chars"]), len(r["text"]))


if __name__ == "__main__":
    unittest.main()
