"""拼音注音演示：原位注音（像小学教材，拼音贴在原字正上方）+ 读完后出教学卡片。

用法：
    python run_pinyin.py --image data/books/page.jpg --layout ocr   # 原图逐字原位
    python run_pinyin.py --text "小兔子跑。"                        # 底部注音条（默认）
    python run_pinyin.py --layout page                              # 整页教学卡片
    python run_pinyin.py --image page.jpg --layout ocr --out data/output/inplace.png \
        --card-out data/output/card.png --no-show

窗口里的操作：
    点汉字        → CPU TTS 朗读这个字（约 0.4 s）
    C / Enter     → 生成并显示教学卡片（把这一页的字重排成一页注音卡），再按返回原位
    L             → 注音条 / 教学卡片互切（非 OCR 模式）
    S             → 存当前画面     ESC / Q → 退出

OCR 走 rapidocr-onnxruntime（CPU，不占显存），首次加载约 0.3 s，整页约 0.6 s。
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from PIL import Image  # noqa: E402

from backend.agents import pinyin_label  # noqa: E402

SAMPLE = "小兔子在草地上跑，风把它的耳朵吹得摇摇晃晃。"
WIN = (1280, 720)
_ADDITIVE = True          # 投影口径：只加光；--alpha 时改为普通透明合成


def _comp(base, ann):
    return pinyin_label.compose(base, ann, additive=_ADDITIVE)


def _speak(char: str):
    from backend.agents import speech

    out = Path(tempfile.gettempdir()) / "pointatlas_pinyin.wav"
    try:
        path, engine = speech.speak_to_file(char, out)
        print(f"[拼音] 朗读「{char}」→ {engine}")
        return path
    except Exception as exc:
        print(f"[拼音] 朗读失败：{exc}")
        return None


def _build(a, layout=None):
    layout = layout or a.layout
    return pinyin_label.annotate(a.text, layout=layout, per_line=a.per_line,
                                 size=a.size, hint=a.hint)


def _build_card(text, a):
    return pinyin_label.annotate(text, layout="page", size=a.size,
                                 hint="点字朗读", title=a.card_title)


def _show(ann, base, card_ann, args):
    import pygame

    pygame.init()
    try:
        pygame.mixer.init()
        audio = True
    except Exception:
        audio = False

    screen = pygame.display.set_mode(WIN)
    pygame.display.set_caption("PointAtlas · 拼音注音")
    try:
        hud = pygame.font.SysFont("microsoftyahei", 20)
    except Exception:
        hud = None

    def to_surface(im):
        surf = pygame.image.frombuffer(im.convert("RGB").tobytes(), im.size, "RGB")
        try:
            surf = surf.convert()
        except pygame.error:
            pass
        return surf

    def fit(im):
        k = min(WIN[0] / im.size[0], WIN[1] / im.size[1])
        return to_surface(im), int(im.size[0] * k), int(im.size[1] * k), k

    view = {"ann": ann, "card": card_ann, "on_card": False}
    surf, dw, dh, k = fit(_comp(base, view["ann"]))
    ox, oy = (WIN[0] - dw) // 2, (WIN[1] - dh) // 2

    def show_card(im):
        nonlocal surf, dw, dh, k, ox, oy
        surf, dw, dh, k = fit(im)
        ox, oy = (WIN[0] - dw) // 2, (WIN[1] - dh) // 2

    black = Image.new("RGB", args.size, (0, 0, 0))
    clock = pygame.time.Clock()
    running = True
    while running:
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_ESCAPE, pygame.K_q):
                    running = False
                elif e.key in (pygame.K_c, pygame.K_RETURN):
                    if view["on_card"]:
                        view["on_card"] = False
                        view["ann"] = ann
                        show_card(_comp(base, ann))
                    else:
                        card = view["card"] or _build_card(args.card_text, args)
                        view["card"] = card
                        view["on_card"] = True
                        view["ann"] = card
                        show_card(_comp(black, card))
                        p = args.card_out or f"data/output/pinyin_card_{int(time.time())}.png"
                        pinyin_label.save(_comp(black, card), p)
                        print(f"[拼音] 教学卡片 → {p}（{len(card.glyphs)} 字）")
                elif e.key == pygame.K_l and not args.layout == "ocr":
                    layout = "page" if view["ann"].layout == "bar" else "bar"
                    args.layout = layout
                    ann2 = _build(args, layout)
                    view["ann"] = ann2
                    show_card(_comp(base, ann2))
                    print(f"[拼音] 版式 → {layout}")
                elif e.key == pygame.K_s:
                    p = args.out or f"data/output/pinyin_{int(time.time())}.png"
                    pinyin_label.save(_comp(
                        black if view["on_card"] else base, view["ann"]), p)
                    print(f"[拼音] 已保存 {p}")
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                g = view["ann"].glyph_at((e.pos[0] - ox) / k, (e.pos[1] - oy) / k)
                if g:
                    print(f"[拼音] {g.char}  {g.pinyin}")
                    if audio:
                        path = _speak(g.char)
                        if path:
                            try:
                                pygame.mixer.music.load(path)
                                pygame.mixer.music.play()
                            except Exception as exc:
                                print(f"[拼音] 播放失败：{exc}")
                else:
                    print("[拼音] 没点中字")

        screen.fill((0, 0, 0))
        screen.blit(surf, (ox, oy))
        if hud:
            tip = ("教学卡片 · C 回原位" if view["on_card"] else
                   f"{view['ann'].layout} · 点字朗读 · C 出教学卡片 · S 存图 · ESC 退出")
            screen.blit(hud.render(tip, True, (120, 116, 104)), (ox, max(0, oy - 28)))
        pygame.display.flip()
        clock.tick(30)

    pygame.quit()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=SAMPLE, help="要注音的文字（ocr 模式下仅作备用）")
    ap.add_argument("--layout", default="bar", choices=["bar", "page", "ocr"],
                    help="bar 注音条 / page 教学卡片 / ocr 原图逐字原位")
    ap.add_argument("--per-line", type=int, default=None, help="每行字数（默认自动）")
    ap.add_argument("--size", default="1920x1080", help="画布像素 WxH")
    ap.add_argument("--image", default=None, help="底图（书页/相机帧）；ocr 模式必填")
    ap.add_argument("--out", default=None, help="存图路径")
    ap.add_argument("--card-out", default=None, help="教学卡片存图路径")
    ap.add_argument("--card-title", default="读一读", help="教学卡片标题")
    ap.add_argument("--hint", default="点字朗读", help="底部提示文字，传空串则不画")
    ap.add_argument("--alpha", action="store_true",
                    help="用普通 alpha 叠加（亮书页照片用）；默认加色，符合投影只能加光")
    ap.add_argument("--no-show", action="store_true", help="只出图，不开窗口")
    a = ap.parse_args(argv)

    w, h = (int(v) for v in a.size.lower().split("x"))
    a.size = (w, h)
    a.hint = a.hint or None

    global _ADDITIVE
    _ADDITIVE = not a.alpha

    base = Image.open(a.image).convert("RGB") if a.image \
        else Image.new("RGB", a.size, (0, 0, 0))

    if a.layout == "ocr":
        if not a.image:
            ap.error("--layout ocr 需要 --image（要贴的是原图上的字）")
        t0 = time.perf_counter()
        ann = pinyin_label.annotate_inplace(base)
        print(f"[拼音] OCR {time.perf_counter() - t0:.2f}s，{len(ann.glyphs)} 字 / "
              f"{len(ann.lines)} 行")
        a.card_text = "".join(ann.lines)
    else:
        ann = _build(a)
        a.card_text = a.text
        print(f"[拼音] {len(ann.glyphs)} 个汉字 / {len(ann.lines)} 行 / 版式 {ann.layout}")
    print("[拼音] " + "  ".join(f"{g.char}{g.pinyin}" for g in ann.glyphs[:12]) + " ...")
    a.text = ann.text

    if a.out or a.no_show:
        out = a.out or f"data/output/pinyin_{int(time.time())}.png"
        pinyin_label.save(_comp(base, ann), out)
        print(f"[拼音] 已保存 {out}")

    if a.card_out:
        card = _build_card(a.card_text, a)
        pinyin_label.save(_comp(
            Image.new("RGB", a.size, (0, 0, 0)), card), a.card_out)
        print(f"[拼音] 教学卡片 {a.card_out}（{len(card.glyphs)} 字）")

    if a.no_show:
        return 0
    return _show(ann, base, None, a)


if __name__ == "__main__":
    sys.exit(main())
