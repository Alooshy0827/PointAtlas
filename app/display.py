"""显示器枚举与无边框全屏窗口。

Windows 用 ctypes 取显示器坐标；pygame 通过 SDL_VIDEO_WINDOW_POS 定位。
落地要点：复制模式、索引越界、无边框窗口被驱动拒绝时都不能让程序起不来。
"""

import ctypes
import ctypes.wintypes as wt
import os

import pygame


_dpi_done = False


def _ensure_dpi_awareness():
    """枚举显示器/建窗口前必须声明 DPI 感知，且每进程只能设一次。

    Windows 默认 DPI-unaware：EnumDisplayMonitors 返回的是系统缩放后的逻辑
    分辨率（150% 缩放下 1920×1080 会被报成 1280×720），窗口定位与幅面几何全偏。
    必须在任何 EnumDisplayMonitors / 建窗调用**之前**设置，事后补设无效。
    """
    global _dpi_done
    if _dpi_done:
        return
    _dpi_done = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor DPI Aware
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        print("[display] DPI 感知设置失败：系统缩放非 100% 时几何可能偏移")


def list_monitors():
    """返回 [(x, y, w, h), ...]，按 x 排序；重复 origin 视为复制模式并去重。"""
    _ensure_dpi_awareness()
    found = []
    proc_t = ctypes.WINFUNCTYPE(
        ctypes.c_int, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM
    )

    def cb(hmon, hdc, lprect, lparam):
        r = lprect.contents
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(0, 0, proc_t(cb), 0)
    found.sort(key=lambda m: (m[0], m[1]))
    unique = []
    for m in found:
        if m not in unique:
            unique.append(m)
    if len(unique) < len(found):
        # 复制模式下两块屏坐标完全重叠：窗口会盖到主屏，投影几何全错
        print("[display] 检测到坐标重复的显示器：可能处于复制模式，"
              "请改成扩展模式并重新标定")
    return unique


def print_monitors():
    for i, (x, y, w, h) in enumerate(list_monitors()):
        print(f"  [{i}] {w}x{h}  origin=({x},{y})")


def fit_frame(size, frame_size=(1920, 1080)):
    """把 16:9 幅面等比放进任意窗口，返回 (ox, oy, fw, fh)。

    投影仪不是 1920×1080 时必须用这个，否则所有几何坐标都会偏。
    """
    w, h = size
    fw, fh = frame_size
    scale = min(w / fw, h / fh)
    out_w, out_h = int(fw * scale), int(fh * scale)
    return (w - out_w) // 2, (h - out_h) // 2, out_w, out_h


def open_on_monitor(index, fill=(0, 0, 0)):
    """在第 index 个显示器上开无边框全屏窗口，返回 (screen, size)。"""
    mons = list_monitors()
    if not mons:
        raise RuntimeError("未找到显示器")
    if index < 0 or index >= len(mons):
        fallback = max(0, min(index, len(mons) - 1))
        # 现场只接了一块屏、或换了机器后 --display 1 不再存在：回落到可用屏
        print(f"[display] 显示器索引 {index} 越界（共 {len(mons)} 块），"
              f"回落到 [{fallback}]")
        index = fallback
    x, y, w, h = mons[index]

    # DPI 感知已在 list_monitors() 里、枚举之前设好，这里拿到的就是物理分辨率。
    if (w, h) != (1920, 1080):
        print(f"[display] 当前显示器 {w}x{h} 不是 1920x1080，"
              "请用 fit_frame 复核幅面与缩放")

    os.environ["SDL_VIDEO_WINDOW_POS"] = f"{x},{y}"
    pygame.display.init()
    pygame.font.init()
    pygame.mouse.set_visible(False)
    try:
        screen = pygame.display.set_mode((w, h), pygame.NOFRAME)
    except Exception as exc:
        # 部分驱动/远程桌面拒绝 NOFRAME：退到 FULLSCREEN 仍能演示
        print(f"[display] 无边框窗口失败，回退 FULLSCREEN：{exc}")
        screen = pygame.display.set_mode((w, h), pygame.FULLSCREEN)
    pygame.display.set_caption("pico-reader")
    screen.fill(fill)
    pygame.display.flip()
    return screen, (w, h)


def wait_quit():
    """阻塞直到按下 ESC 或关闭窗口。"""
    clock = pygame.time.Clock()
    while True:
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                return
            if e.type == pygame.KEYDOWN and e.key in (pygame.K_ESCAPE, pygame.K_q):
                return
        clock.tick(60)
