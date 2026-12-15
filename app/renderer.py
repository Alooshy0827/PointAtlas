"""渲染器：状态机光效、文字提示、粒子、过渡态叠加（2026-11-14 自 app/main.py 拆出）。

代码逐字迁移，未改逻辑。所有阈值来自 app/config.py；本模块不新增物理常量。
渲染只叠加发光图元（BLEND_RGB_ADD），不覆盖书页印刷内容。
"""
from __future__ import annotations

import math

import pygame

from . import config as C
from . import (char_anim, glow, page, particles, read_along, state, ui_anim)


class Renderer:
    def __init__(self, screen, size, origin, scale, debug=False):
        self.screen = screen
        self.size = size
        self.ox, self.oy, self.fw, self.fh = origin
        self.scale = scale
        self.debug = debug
        # 粒子光场：只在非阅读态发射；POINTATLAS_PARTICLES=0 时根本不建
        self.particles = particles.ParticleField() if C.PARTICLES_ENABLED else None
        self._prev_state = None
        self._last_draw = None
        # 字号层级（config FONT_SIZE_*，POINTATLAS_FONT_V2=0 回滚旧单一 26px）：
        # self.font = HINT 级（儿童主要反馈文字）；_get_font() 按需取其它层级。
        # 字体常驻：探索分支旁白、标定漂移提示都要用，不能只在 debug 下建。
        self._fonts: dict[int, "pygame.font.Font"] = {}
        self.font = self._get_font(C.FONT_SIZE_HINT)
        # 统一视觉层：开机/待机；不建翻页加载动画（避免光效落在书页上）。
        self.ui = (ui_anim.UILayer(scale, (self.ox, self.oy))
                   if C.UI_ANIM else None)

    def _get_font(self, px: int):
        """按层级取字体（缓存，避免每帧 SysFont 查找）。"""
        f = self._fonts.get(px)
        if f is None:
            try:
                f = pygame.font.SysFont("microsoftyahei", px)
            except Exception:
                f = pygame.font.Font(None, px + 2)
            self._fonts[px] = f
        return f

    def s(self, pt):
        """幅面坐标 → 窗口坐标。"""
        return (int(self.ox + pt[0] * self.scale),
                int(self.oy + pt[1] * self.scale))

    def frame_center(self):
        return (C.OUT_W / 2, C.OUT_H / 2)

    def safe_rect(self):
        """重要内容安全区（画布 px）；普通提示可用顶部/底部中央清晰带。"""
        if not C.PROJ_SAFE_AREA_ENABLED:
            return (0.0, 0.0, float(C.OUT_W), float(C.OUT_H))
        left, top, right, bottom = C.PROJ_SAFE_INSETS
        return (C.OUT_W * left, C.OUT_H * top,
                C.OUT_W * (1.0 - left - right),
                C.OUT_H * (1.0 - top - bottom))

    def fit_safe(self, w: float, h: float):
        """把 w×h 内容等比收进安全区，返回 (缩放 k, 画布偏移 ox, oy)。"""
        sx, sy, sw, sh = self.safe_rect()
        k = min(sw / w, sh / h)
        return k, sx + (sw - w * k) / 2.0, sy + (sh - h * k) / 2.0

    def book_rect(self):
        w, h = C.BOOK_PX_W, C.BOOK_PX_H
        return ((C.OUT_W - w) / 2 + C.BOOK_OFFSET_X * C.PX_PER_M,
                (C.OUT_H - h) / 2 + C.BOOK_OFFSET_Y * C.PX_PER_M, w, h)

    def page_uv_to_frame(self, uv, quad, calib):
        """页归一化坐标 → 幅面像素；有 quad+标定时跟随实际书位。"""
        if quad is not None and calib is not None:
            cam = page.page_to_camera(quad, [uv])[0]
            return tuple(calib.camera_to_frame([cam])[0])
        bx, by, bw, bh = self.book_rect()
        return (bx + uv[0] * bw, by + uv[1] * bh)

    def camera_to_frame(self, pt, calib):
        if calib is None:
            return None
        return tuple(calib.camera_to_frame([pt])[0])

    def clear(self):
        self.screen.fill((0, 0, 0))

    def _wave(self, t, y):
        for i in range(24):
            x = C.OUT_W * 0.24 + i * C.OUT_W * 0.022
            r = 4 + 7 * (0.5 + 0.5 * math.sin(t * 8 + i * 0.7))
            glow.dot(self.screen, self.s((x, y)), int(r * self.scale), "L2", C.AMBER)

    def draw(self, app, now):
        st = app.machine.state
        t = app.machine.elapsed(now)
        dt = 0.0 if self._last_draw is None else min(0.05, max(0.0, now - self._last_draw))
        self._last_draw = now
        video_shown = False
        self.clear()

        if st == state.State.S0:
            phase = 0.5 + 0.5 * math.sin(2 * math.pi * t / (C.T_BREATH / 1000.0))
            c = self.s((C.OUT_W / 2, C.OUT_H * 0.68))
            glow.halo(self.screen, c, int((90 + 40 * phase) * self.scale),
                      "L1", C.AMBER)

        elif st == state.State.S1:
            quad = app.obs.quad if app.obs else None
            corners = app.book_corners_frame(quad)
            idx = int(t / (C.T_CORNER_SEQ / 1000.0)) % 4
            for i, c in enumerate(corners):
                lvl = "L2" if i <= idx else "L1"
                glow.dot(self.screen, self.s(c), int(9 * self.scale), lvl, C.WARM_WHITE)
            # 四角追逐很轻，孩子容易以为“没反应”：补一句常显等待字幕。
            if not Renderer._voice_hint_visible(app, now):
                self._bottom_line("正在翻看这一页…", (206, 192, 168), 170)

        elif st == state.State.S2:
            quad = app.obs.quad if app.obs else None
            corners = app.book_corners_frame(quad)
            p = min(1.0, t / (C.T_READY_COLLAPSE / 1000.0))
            cx, cy = self.frame_center()
            for c in corners:
                x = c[0] + (cx - c[0]) * p
                y = c[1] + (cy - c[1]) * p
                glow.dot(self.screen, self.s((x, y)), int(max(3, 8 * (1 - p)) * self.scale),
                         "L2", C.WARM_WHITE)
            glow.ring(self.screen, self.s((cx, cy)),
                      max(2, int(120 * (1 - p) * self.scale)), "L2", C.AMBER)

        elif st == state.State.S3:
            self._anchor_halo(app, "L3")
            self._wave(t, C.OUT_H * 0.94)

        elif st == state.State.S4:
            self._page_halo(app)
            if app.last_hand_t and now - app.last_hand_t < 1.0 and app.last_tip is not None:
                p = app.calib.camera_to_frame([app.last_tip])[0] if app.calib else None
                if p is not None:
                    glow.halo(self.screen, self.s(tuple(p)),
                              int(55 * self.scale), "L1", C.WARM_WHITE)
            self._progress_arc(app)

        elif st == state.State.S4A:
            self._anchor_halo(app, "L4", pulse=True, t=t)
            self._progress_arc(app)

        elif st == state.State.S5:
            for i in range(3):
                phase = (t * 1.5 + i / 3.0) % 1.0
                x = C.OUT_W * (0.42 + 0.08 * i)
                y = C.OUT_H * 0.9 + 10 * math.sin(2 * math.pi * phase)
                glow.dot(self.screen, self.s((x, y)),
                         int((8 + 4 * phase) * self.scale), "L2", C.TEAL)
            self._wave(t, C.OUT_H * 0.94)

        elif st == state.State.S6:
            p = min(1.0, t / (C.T_EXPLORE_FADEIN / 1000.0))
            self._edge_particles(p, t)
            # 探索出片可能等很久：空屏会让孩子以为坏了，常显一句等待语。
            if not Renderer._voice_hint_visible(app, now):
                self._bottom_line("正在打开想象的世界…", (206, 192, 168), 170)

        elif st == state.State.S7:
            surf = app.video.read(now) if app.video else None
            if surf is not None:
                video_shown = True
                # 探索视频也是"要看清的内容"：等比收进安全区，四周留给粒子
                k, vx, vy = self.fit_safe(*surf.get_size())
                if k < 1.0:
                    surf = pygame.transform.scale(
                        surf, (max(1, int(surf.get_width() * k)),
                               max(1, int(surf.get_height() * k))))
                self.screen.blit(surf, (int(self.ox + vx * self.scale),
                                        int(self.oy + vy * self.scale)),
                                 special_flags=pygame.BLEND_RGB_ADD)
            else:
                self._field_particles(t)
            self._branch_caption(app)

        elif st == state.State.S8:
            side = app.machine.branch_side
            self._branch(side, app, t)

        elif st == state.State.S9:
            p = min(1.0, t / (C.T_RETURN_COLLAPSE / 1000.0))
            quad = app.obs.quad if app.obs else None
            target = self.book_rect()
            cx = target[0] + target[2] / 2
            cy = target[1] + target[3] / 2
            r = int((1 - p) * 260 * self.scale) + 2
            glow.ring(self.screen, self.s((cx, cy)), r, "L2", C.AMBER)
            for c in app.book_corners_frame(quad):
                x = c[0] + (cx - c[0]) * p
                y = c[1] + (cy - c[1]) * p
                glow.dot(self.screen, self.s((x, y)), int(7 * self.scale), "L2",
                         C.WARM_WHITE)

        # 角色活化：只在阅读/指认/答问态给被指角色加一层呼吸光与口型。
        # 必须画在粒子之前：角色光效是"内容的一部分"，粒子是氛围。
        self._draw_read_along(app, now)
        self._draw_character(app, now)
        # 粒子光效：只服务非阅读态（摆放/指读引导/待机探索），阅读态不打扰
        self._draw_particles(app, st, dt, video_shown)
        # 护眼提醒柔光：连续阅读满时长后的一次柔和呼吸（加色，≤800ms）
        self._eye_rest_glow(app, now)
        tutorial_active = (getattr(app, "tutorial", None) is not None
                           and app.tutorial.active)
        finger_active = (getattr(app, "finger_calib", None) is not None
                         and app.finger_calib.active)
        guide_active = tutorial_active or finger_active
        # 教程/手指校准激活时底部由引导字幕独占：普通提示字幕/过渡态若同时
        # 画在底部，会形成两层文字。
        if not guide_active:
            # 语音交互提示：翻页箭头、没听清/被拒绝的文字、开机用法引导
            self._voice_hints(app, now)
        # 过渡态叠在最上层：它们要能盖过正常内容，否则孩子看不见"系统卡了"
        if not guide_active:
            self._overlay_status(app, now)
            # 左上角清晰度/把握提示：只在真的低置信时出现，平时不占画面
            self._low_conf_badge(app, now)
        # 书推走后的玩法关键词卡：只显示、不出声，也不抢底部字幕。
        if not guide_active:
            self._keyword_card(app, now)
        # 统一视觉层：待机呼吸框 / 开机动画。翻页加载不再投影动画，
        # 等待提示只由语音承担，避免光效落在书页上干扰识别。
        if self.ui is not None:
            if st == state.State.S0:
                self.ui.standby(self.screen, self.book_rect(), now)
            boot_t0 = getattr(app, "_boot_t0", None)
            if boot_t0 is not None:
                self.ui.boot(self.screen, now - boot_t0, C.UI_BOOT_S)
        # 投影端交互教程/手指校准：底部引导字幕 + 目标光圈（不弹第二个窗口）
        finger = getattr(app, "finger_calib", None)
        if finger is not None and finger.active:
            self._draw_finger_calib(app, now)
        elif getattr(app, "tutorial", None) is not None and app.tutorial.active:
            self._draw_tutorial(app, now)

        if self.debug and self.font:
            diff = (f"{app.obs.page_diff:.3f}"
                    if app.obs and app.obs.page_diff is not None else "-")
            info = (f"{st.value}  fps={app.fps:.0f}  page={app.page_id or '-'}  "
                    f"diff={diff}")
            self.screen.blit(
                self._get_font(C.FONT_SIZE_SMALL).render(
                    info, True, (120, 120, 120)),
                (self.ox + 24, self.oy + 20))

    def draw_card_overlay(self, app, now):
        """S10 识字卡的标题/操作提示：必须画在卡片位图之上。

        卡面是覆盖整块安全区的位图，先画文字再贴卡，卡顶会把标题下半截
        盖掉（现场表现就是"读一读"被裁切）。标题同时上移到卡片上方的
        顶部清晰带内，居中放，避免压在首行拼音上。
        """
        if app.machine.state != state.State.S10 or app.card_surf is None:
            return
        tutorial_active = (getattr(app, "tutorial", None) is not None
                           and app.tutorial.active)
        finger_active = (getattr(app, "finger_calib", None) is not None
                         and app.finger_calib.active)
        guide_active = tutorial_active or finger_active
        # 识字是学习关键时刻：标题用 TITLE 级，操作提示用 BODY 级。
        # 64 px 时标题高约 76 px，在 108 px 顶部带里只能贴到 y≈16，梯形
        # 校正先切掉上半截；降到 48 px 并下移到 40 px，整行仍落在卡面上方。
        title_font = self._get_font(min(48, C.FONT_SIZE_TITLE))
        _sx, safe_top, _sw, _sh = self.safe_rect()
        title_y = max(40.0,
                      (safe_top - title_font.get_linesize()) / 2.0)
        self._text_center("读一读", title_y, (255, 212, 137), 230,
                          font=title_font)
        self._card_page_buttons(app, now)
        if not guide_active and not self._voice_hint_visible(app, now):
            self._text_center("点字朗读 · 说“退出拼音”结束", C.OUT_H * 0.955,
                              (255, 226, 180), 200,
                              font=self._get_font(C.FONT_SIZE_BODY))

    # --- 识字卡分页按钮（幅面坐标；绘制与手指命中共用） ---
    CARD_TURN_SIZE = 88.0
    CARD_TURN_INSET = 14.0

    def card_page_rects(self):
        sx, sy, sw, sh = self.safe_rect()
        size = Renderer.CARD_TURN_SIZE
        y = sy + sh / 2.0 - size / 2.0
        return {"prev": (sx + Renderer.CARD_TURN_INSET, y, size, size),
                "next": (sx + sw - Renderer.CARD_TURN_INSET - size,
                         y, size, size)}

    def card_page_gutter(self):
        """多页卡时单侧要留给按钮的宽度（字格不压在按钮下面）。"""
        return int(Renderer.CARD_TURN_INSET + Renderer.CARD_TURN_SIZE + 16)

    def card_page_hit(self, pos):
        if pos is None:
            return None
        for key, (x, y, w, h) in self.card_page_rects().items():
            if x <= pos[0] <= x + w and y <= pos[1] <= y + h:
                return key
        return None

    def _card_page_buttons(self, app, now):
        """多页识字卡的左右翻页按钮 + 右上角页码。单页时不占画面。"""
        pages = int(getattr(app, "card_page_count", 1) or 1)
        if pages <= 1:
            return
        index = max(0, min(int(getattr(app, "card_page_index", 0) or 0),
                           pages - 1))
        s = self.scale
        for key, (x, y, w, h) in self.card_page_rects().items():
            on = (index > 0) if key == "prev" else (index < pages - 1)
            r = pygame.Rect(self.s((x, y)), (int(w * s), int(h * s)))
            box = pygame.Surface(r.size, pygame.SRCALPHA)
            box.fill((22, 16, 9, 168 if on else 96))
            pygame.draw.rect(box, (255, 200, 120, 225 if on else 90),
                             box.get_rect(), max(2, int(2 * s)),
                             border_radius=int(18 * s))
            # 箭头：左边「‹」右边「›」，居中方块内
            cx, cy = r.size[0] / 2.0, r.size[1] / 2.0
            arm = min(cx, cy) * 0.34
            sign = -1.0 if key == "prev" else 1.0
            color = (255, 214, 150) if on else (150, 130, 100)
            pygame.draw.polygon(box, color, [
                (cx + sign * arm, cy),
                (cx - sign * arm, cy - arm),
                (cx - sign * arm, cy + arm)])
            self.screen.blit(box, r.topleft)
        body = self._get_font(C.FONT_SIZE_BODY)
        surf = body.render(f"{index + 1}/{pages}", True, (255, 226, 180))
        surf.set_alpha(215)
        sx, _sy, sw, _sh = self.safe_rect()
        self.screen.blit(surf, (int(self.ox + (sx + sw) * s
                                    - surf.get_width() - 8 * s),
                                int(self.oy + 34 * s)))

    # --- 开机 Max 试用模式询问 ---
    _MAX_PANEL_W, _MAX_PANEL_H = 1120.0, 580.0

    def _max_panel_tl(self):
        return ((C.OUT_W - self._MAX_PANEL_W) / 2.0,
                (C.OUT_H - self._MAX_PANEL_H) / 2.0)

    def max_prompt_rects(self):
        """两个按钮的幅面坐标（绘制与手指命中共用同一组框）。

        纵向留白排布（面板内相对 y）：
          40 标题 / 136 副标题 / 186 限制说明 / 262 按钮(124 高) /
          430 操作提示 / 480 倒计时
        提示行必须排在按钮下沿(386)之外，否则会和按钮框叠在一起。
        """
        px, py = self._max_panel_tl()
        w, h = 360.0, 124.0
        cx = C.OUT_W / 2
        y = py + 262.0
        return {"skip": (cx - w - 36.0, y, w, h),
                "enter": (cx + 36.0, y, w, h)}

    def max_prompt_hit(self, pos):
        """幅面坐标 → "skip"/"enter"/None（手指停留时用）。"""
        if pos is None:
            return None
        for key, (x, y, w, h) in self.max_prompt_rects().items():
            if x <= pos[0] <= x + w and y <= pos[1] <= y + h:
                return key
        return None

    def draw_max_prompt(self, app, now):
        """开机询问是否进入 Max 试用模式：两个大按钮 + 倒计时。

        只在启动阶段覆盖一屏，不参与阅读态；按钮命中框与语音/键盘回答
        共用 app._max_gate 的同一套判定。
        """
        remaining = max(0.0, float(getattr(app, "_max_gate_left", 0.0)))
        dim = pygame.Surface(self.screen.get_size(), pygame.SRCALPHA)
        dim.fill((0, 0, 0, 170))
        self.screen.blit(dim, (0, 0))

        panel_w, panel_h = self._MAX_PANEL_W, self._MAX_PANEL_H
        px, py = self._max_panel_tl()
        box = pygame.Surface((int(panel_w * self.scale),
                              int(panel_h * self.scale)), pygame.SRCALPHA)
        box.fill((20, 15, 8, 228))
        pygame.draw.rect(box, (255, 190, 110, 235), box.get_rect(),
                         max(2, int(2 * self.scale)),
                         border_radius=int(18 * self.scale))
        self.screen.blit(box, self.s((px, py)))

        self._text_center("进入 Max 试用模式？", py + 40, (255, 216, 150), 255,
                          font=self._get_font(C.FONT_SIZE_TITLE))
        self._text_center("云端 dpsk 认页 · wan2.6 场景动画",
                          py + 136, (255, 236, 200), 245,
                          font=self._get_font(C.FONT_SIZE_BODY))
        self._text_center("严格限制：本次运行只生成 1 条 5 秒视频",
                          py + 186, (240, 220, 190), 220,
                          font=self._get_font(C.FONT_SIZE_SMALL))

        body = self._get_font(C.FONT_SIZE_BODY)
        for key, label, color in (("skip", "跳过", (210, 195, 170)),
                                  ("enter", "进入", (255, 212, 137))):
            x, y, w, h = self.max_prompt_rects()[key]
            r = pygame.Rect(self.s((x, y)),
                            (int(w * self.scale), int(h * self.scale)))
            pygame.draw.rect(self.screen, (36, 28, 16), r,
                             border_radius=int(14 * self.scale))
            pygame.draw.rect(self.screen, color, r,
                             max(2, int(2 * self.scale)),
                             border_radius=int(14 * self.scale))
            surf = body.render(label, True, color)
            self.screen.blit(surf, (r.centerx - surf.get_width() // 2,
                                    r.centery - surf.get_height() // 2))

        self._text_center("说“要/不要”，或按 Y / N，也可以把手指停在按钮上",
                          py + 430, (230, 214, 190), 210,
                          font=self._get_font(C.FONT_SIZE_SMALL))
        self._text_center(f"{int(math.ceil(remaining))} 秒后自动跳过",
                          py + 480, (200, 180, 150), 190,
                          font=self._get_font(C.FONT_SIZE_SMALL))

    # --- 投影端交互教程 ---
    def _low_conf_badge(self, app, now):
        """左上角一行小提示：画面模糊 / 这一页没认出 / 指得不够准。

        孩子看不到“置信度”这种抽象量，但能看到一句可行动的下一步；
        正常识别时不出现，避免长期占画面。
        """
        text = getattr(app, "low_conf_text", "")
        if not text:
            return
        font = self._get_font(C.FONT_SIZE_SMALL)
        surf = font.render(text, True, (255, 224, 178))
        pad_x = max(8, int(10 * self.scale))
        pad_y = max(4, int(6 * self.scale))
        x = int(self.ox + 20 * self.scale)
        y = int(self.oy + (44 if self.debug else 18) * self.scale)
        box = pygame.Surface((surf.get_width() + pad_x * 2,
                              surf.get_height() + pad_y * 2), pygame.SRCALPHA)
        box.fill((18, 14, 8, 185))
        pygame.draw.rect(box, (255, 190, 110, 220), box.get_rect(),
                         max(1, int(2 * self.scale)), border_radius=8)
        box.blit(surf, (pad_x, pad_y))
        self.screen.blit(box, (x, y))

    def _draw_finger_calib(self, app, now):
        """手指偏移校准：书页中心投十字，让孩子指住，底部只留一行字幕。"""
        target = getattr(app.finger_calib, "target", None)
        if target is None:
            return
        s = self.scale
        sx, sy = self.s(target)
        pulse = 0.5 + 0.5 * math.sin(now * 4.0)
        glow.ring(self.screen, (sx, sy), int((54 + 10 * pulse) * s),
                  "L3", C.AMBER)
        glow.dot(self.screen, (sx, sy), max(3, int(6 * s)), "L4", C.WARM_WHITE)
        arm = max(18, int(28 * s))
        width = max(2, int(2 * s))
        pygame.draw.line(self.screen, C.WARM_WHITE,
                         (sx - arm, sy), (sx + arm, sy), width)
        pygame.draw.line(self.screen, C.WARM_WHITE,
                         (sx, sy - arm), (sx, sy + arm), width)
        self._draw_guide_subtitle("把食指指到十字中心，停一下")

    def _draw_guide_subtitle(self, text: str) -> float:
        """教程/校准用的单行底部字幕：落在安全区内，不越过投影底边。

        旧实现用 OUT_H-44≈1036，安全区底只到 1015；梯形校正后整条引导
        会被裁掉。这里按 safe_rect 底边反推 y，并返回给进度点复用。
        """
        font = self._get_font(22)
        sx, sy, sw, sh = self.safe_rect()
        lines = self._wrap_text(text, sw, font)
        line = lines[0] if lines else text
        if len(lines) > 1:
            line = line.rstrip("，。；;、 ") + "…"
        line_h = font.get_linesize()
        y = sy + sh - line_h - 8
        self._text_center(line, y, (255, 226, 180), 240, font=font)
        return y

    def _draw_tutorial(self, app, now):
        """教程只占底部一行字幕 + 目标光圈，不再用会盖住书页的大纸卡。"""
        tut = app.tutorial
        step = tut.current
        if step is None:
            return
        s = self.scale
        total = 7
        text = (f"{min(tut.step + 1, total)}/{total}  "
                f"{step.title}：{step.prompt}")
        sub_y = self._draw_guide_subtitle(text)
        # 进度点放在字幕下方、安全区底边之上；旧 y=OUT_H-14 已被裁掉。
        dot_y = sub_y + self._get_font(22).get_linesize() + 3
        for i in range(total):
            dx = C.OUT_W / 2.0 - (total - 1) * 10.0 + i * 20.0
            color = C.AMBER_DEEP if i <= tut.step else (210, 195, 170)
            pygame.draw.circle(self.screen, color, self.s((dx, dot_y)),
                               max(2, int(3 * s)))
        # 操作提示：右上角，避开底部字幕与进度点
        tip = self._get_font(int(16 * s)).render(
            "N 下一步 · ESC 跳过", True, (150, 130, 105))
        tip.set_alpha(200)
        sx, sy, sw, _sh = self.safe_rect()
        self.screen.blit(
            tip, (int(self.ox + (sx + sw) * s) - tip.get_width(),
                  int(self.oy + (sy + 8) * s)))
        # 目标光圈
        if step.key == "place":
            bx, by, bw, bh = self.book_rect()
            pulse = 0.5 + 0.5 * math.sin(now * 4.0)
            glow.ring(self.screen, self.s((bx + bw / 2, by + bh / 2)),
                      int((min(bw, bh) * 0.52 + 8 * pulse) * s),
                      "L2", C.AMBER)
        elif step.key == "point":
            pos = getattr(app, "dwell_pos_px", None)
            if pos is None:
                bx, by, bw, bh = self.book_rect()
                pos = (bx + bw * 0.55, by + bh * 0.55)
            pulse = 0.5 + 0.5 * math.sin(now * 5.0)
            glow.ring(self.screen, self.s(pos),
                      int((46 + 8 * pulse) * s), "L2", C.TEAL)
        elif step.key == "done":
            bx, by, bw, bh = self.book_rect()
            for i in range(3):
                glow.dot(self.screen,
                         self.s((bx + bw * (0.35 + 0.15 * i),
                                 by + bh * 0.5)),
                         int((10 + 3 * i) * s), "L3", C.AMBER)

    # --- 图元 ---
    def _progress_arc(self, app):
        """指物停留进度环：12 点起顺时针生长，走满一圈即选中。

        为什么必须画：停留本身不可见，孩子只会觉得"我指了但没反应"。
        进度环是"系统收到你了"的唯一证据，也是 1200 ms 能被忍受的原因。
        """
        p = app.dwell_pos_px
        frac = app.dwell_progress
        if not p or frac <= 0.0:
            return
        frac = min(1.0, frac)
        c = self.s(p)
        # 环半径 = 命中半径（15 mm ≈ 48 px）：光环就是"还差多远"的边界
        r = C.POINT_HIT_RADIUS_MM * C.PX_PER_M / 1000.0 * self.scale
        n = max(12, int(96 * frac))
        for i in range(n + 1):
            a = -math.pi / 2 + 2 * math.pi * frac * (i / n)
            glow.dot(self.screen,
                     (int(c[0] + r * math.cos(a)), int(c[1] + r * math.sin(a))),
                     max(2, int(3 * self.scale)),
                     "L4" if frac >= 1.0 else "L3", C.WARM_WHITE)
        # 起手位置留一颗淡星：告诉孩子"从这里开始计时"
        glow.dot(self.screen, (int(c[0]), int(c[1] - r)),
                 max(2, int(3 * self.scale)), "L1", C.AMBER)

    def _eye_rest_glow(self, app, now):
        """护眼提醒：画面中央一次柔和暖光呼吸，0.8 s 内起落（加色，不盖内容）。"""
        flash = getattr(app, "_eye_rest_flash", None)
        if flash is None:
            return
        age = now - flash
        dur = C.EYE_REST_FLASH_MS / 1000.0
        if age < 0 or age >= dur:
            return
        k = math.sin(math.pi * age / dur)   # 0→1→0：柔和起落，不突闪
        r = int(160 * self.scale * k)
        if r < 4:
            return
        glow.halo(self.screen, self.s((C.OUT_W / 2, C.OUT_H / 2)),
                  r, "L1", C.AMBER)

    def _overlay_status(self, app, now):
        """过渡态光效：遮挡 / 失败。

        两者都不改业务状态，只回答一个问题："现在为什么不往下走？"
        等待页档案不再投影任何动画（三颗绕圈点已删除），避免光效落到
        书页上干扰识别，等待反馈只由语音承担。
        """
        # 1) 遮挡：连续 T_OCCLUDE_HINT 看不见书 —— 一圈缓慢呼吸的青环
        #    亮度压到 L1：它是"提示"不是"确认"，必须弱于选中反馈（L4）。
        if (app.occlude_since is not None
                and now - app.occlude_since >= C.T_OCCLUDE_HINT / 1000.0):
            bx, by, bw, bh = self.book_rect()
            phase = 0.5 + 0.5 * math.sin(2 * math.pi * now / 2.0)
            glow.ring(self.screen, self.s((bx + bw / 2, by + bh / 2)),
                      int((70 + 18 * phase) * self.scale), "L1", C.TEAL,
                      width_px=max(3, int(5 * self.scale)))

        # 2) 标定漂移：投影/相机被动过，指物会整体偏 —— 暂停指物并提示重标
        drift = getattr(app, "calib_drift_mm", None)
        if drift is not None and drift > C.REPROJ_TOL_MM:
            bx, by, bw, bh = self.book_rect()
            phase = 0.5 + 0.5 * math.sin(2 * math.pi * now / 1.2)
            glow.ring(self.screen, self.s((bx + bw / 2, by + bh / 2)),
                      int((150 + 20 * phase) * self.scale), "L2",
                      C.AMBER_DEEP, width_px=max(3, int(5 * self.scale)))
            text = self._get_font(C.FONT_SIZE_SMALL).render(
                f"标定漂移 {drift:.1f} mm · 按 K 重标", True, (255, 206, 150))
            sx, sy, sw, sh = self.safe_rect()
            self.screen.blit(text, (int(self.ox + sx * self.scale),
                                    int(self.oy + (sy + sh - 60) * self.scale)))

        # 3) 失败：T_FAIL_HINT 内一颗下沉的琥珀点 + 扩散环，表示"这次没成"
        if app.fail_t is not None:
            age = now - app.fail_t
            if 0.0 <= age <= C.T_FAIL_HINT / 1000.0:
                k = age / (C.T_FAIL_HINT / 1000.0)
                cx, cy = C.OUT_W * 0.5, C.OUT_H * 0.86 + 60 * k
                glow.dot(self.screen, self.s((cx, cy)),
                         int((9 - 4 * k) * self.scale), "L3", C.AMBER_DEEP)
                glow.ring(self.screen, self.s((cx, cy)),
                          int((28 + 40 * k) * self.scale), "L1", C.AMBER_DEEP,
                          width_px=max(2, int(4 * self.scale)))
            else:
                app.fail_t = None

    @staticmethod
    def _hint_hold(app) -> float:
        """字幕可见时长：固定停留与 TTS 播放截止取较大者。

        字幕不只是"提示"，也是这句 TTS 的文字稿：音频比 4 s 长时，必须
        等它播完再淡出（voice_hint_until 由播放层按音频实际时长写入）。
        """
        t0 = float(getattr(app, "voice_hint_t", 0.0) or 0.0)
        hold = C.VOICE_HINT_MS / 1000.0
        until = float(getattr(app, "voice_hint_until", 0.0) or 0.0)
        if until > t0 + hold:
            hold = until - t0
        return hold

    @staticmethod
    def _voice_hint_visible(app, now):
        age = now - getattr(app, "voice_hint_t", 0.0)
        return (bool(getattr(app, "voice_hint", ""))
                and 0.0 <= age <= Renderer._hint_hold(app))

    @staticmethod
    def _projection_fade_absorb(app, now, fade_end: float | None = None):
        """淡出期间覆盖吸收窗：alpha 每帧在变，书页上的光也每帧在变。

        只在已知投影变化的淡出段调用，不改变 PAGE_DIFF_FLOOR / 阈值，也不在
        S4/S10 全局屏蔽 page.changed。窗口有**固定截止时间**（淡出结束 + 短尾），
        逐帧调用不会把它无限往后推：旧实现会让一次 0.6 s 淡出把 2 s 窗口
        续期成 2.6 s 以上，仿真里直接吞掉随后 1.5 s 的正常翻页。
        淡出只用短窗口；整屏卡片开/收仍用 PAGE_ABSORB_S。
        """
        tracker = getattr(app, "page_tracker", None)
        if tracker is None:
            return
        tail = C.PROJ_FADE_ABSORB_S
        if tail is None:
            tail = C.PAGE_ABSORB_LIGHT_S
        if fade_end is None:
            dur = tail
        else:
            # 固定截止：现在到截止之间的剩余时长，不会因逐帧调用而延长
            dur = max(0.0, fade_end + tail - now)
        tracker.absorb(now, duration=dur)

    def _keyword_card(self, app, now):
        """书推走后只显示一次“怎么玩”的关键词卡，不发声、不写字幕。

        这是给孩子看的静态提示：想听故事、认图案、进想象分别说什么。
        书回到画面立即收起，避免挡住新一页。
        """
        if app.machine.state != state.State.S4:
            return
        if app.obs is not None and app.obs.found:
            return
        text = str(getattr(app, "keyword_card_text", "") or "")
        t0 = float(getattr(app, "keyword_card_t", 0.0) or 0.0)
        if not text or now - t0 > C.T_EXPLORE_CARD_MS / 1000.0:
            return
        age = max(0.0, now - t0)
        alpha = min(1.0, age / 0.25,
                    max(0.0, (C.T_EXPLORE_CARD_MS / 1000.0 - age) / 0.35))
        if alpha <= 0.0:
            return
        lines = [ln for ln in text.splitlines() if ln.strip()]
        font = self._get_font(max(18, int(C.FONT_SIZE_BODY * self.scale)))
        tw = max(font.size(ln)[0] for ln in lines)
        th = font.get_linesize()
        pad_x, pad_y, gap = int(28 * self.scale), int(18 * self.scale), int(6 * self.scale)
        w = tw + pad_x * 2
        h = len(lines) * th + (len(lines) - 1) * gap + pad_y * 2
        cx, cy = self.s((C.OUT_W * 0.5, C.OUT_H * 0.22))
        panel = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(panel, (18, 24, 30, 235), panel.get_rect(),
                         border_radius=int(16 * self.scale))
        pygame.draw.rect(panel, (*C.AMBER, 210), panel.get_rect(),
                         width=max(1, int(2 * self.scale)),
                         border_radius=int(16 * self.scale))
        for i, ln in enumerate(lines):
            surf = font.render(ln, True, C.WARM_WHITE)
            panel.blit(surf, ((w - surf.get_width()) // 2,
                              pad_y + i * (th + gap)))
        panel.set_alpha(int(255 * alpha))
        self.screen.blit(panel, (cx - w // 2, cy - h // 2))

    def _voice_hints(self, app, now):
        """语音交互的可见反馈：翻页方向、提示语、首次用法引导。

        孩子不知道"系统有没有听到我"时会反复喊；这条提示层是唯一的
        非声音反馈，必须比普通光效更靠上、但不遮住书页中心。
        """
        # 1) 翻页引导：在书页左/右缘画三圈递进的箭头光点
        hint = getattr(app, "page_hint", None)
        if hint:
            side, t0, _text = hint
            if now - t0 > (C.VOICE_HINT_MS / 1000.0 + 1.0):
                app.page_hint = None
                app.page_tracker.absorb(now, duration=C.PAGE_ABSORB_LIGHT_S)
            else:
                # 注：箭头 1.6 Hz 脉动是逐帧变光的潜在污染路径，幅度很小，
                # 未证实会顶过页签名阈值；不为它开长吸收窗（会吞真实翻页），
                # 留作真机 needs-device 验证项。出现/消失两个边沿已吸收。
                bx, by, bw, bh = self.book_rect()
                # 翻页箭头放在书页下缘之外，避免把提示光打到书页上
                cy = by + bh + 28
                cx = bx + bw * (0.93 if side == "right" else 0.07)
                phase = 0.5 + 0.5 * math.sin(2 * math.pi * now * 1.6)
                direction = 1 if side == "right" else -1
                for i in range(3):
                    off = direction * 18 * (i + 1)
                    k = 1.0 - 0.20 * i
                    glow.ring(self.screen, self.s((cx + off, cy)),
                              int((22 + 6 * phase) * k * self.scale),
                              "L2", C.AMBER,
                              width_px=max(2, int(3 * self.scale)))

        # 2) 文字提示：底部居中，4 s 内渐隐（"我没听清"/"先把书放好"…）
        text = getattr(app, "voice_hint", "")
        t0 = getattr(app, "voice_hint_t", 0.0)
        age = now - t0
        hold = Renderer._hint_hold(app)
        visible = Renderer._voice_hint_visible(app, now)
        if visible != getattr(app, "_voice_hint_projected", False):
            tracker = getattr(app, "page_tracker", None)
            if tracker is not None:
                tracker.absorb(now, duration=C.PAGE_ABSORB_LIGHT_S)
            app._voice_hint_projected = visible
        if visible:
            alpha = int(255 * min(1.0, (hold - age) / C.VOICE_HINT_FADE_S))
            self._bottom_line(text, (255, 226, 180), alpha)
        hint_fading = visible and (hold - age) < C.VOICE_HINT_FADE_S

        # 2.5) 家长模式角标放在顶部清晰带，不挤占重要内容安全区
        if getattr(app, "parent_mode", False):
            badge = self._get_font(C.FONT_SIZE_SMALL).render(
                "家长模式", True, (255, 214, 150))
            badge.set_alpha(210)
            sx, _sy, sw, _sh = self.safe_rect()
            self.screen.blit(
                badge,
                (int(self.ox + (sx + sw) * self.scale - badge.get_width() - 12),
                 int(self.oy + C.SAFE_MARGIN_PX * self.scale)))

        # 3) 首次用法引导：只在开机窗口期、正常看书状态下出现
        elapsed = now - getattr(app, "onboard_t", 0.0)
        onboard_visible = (0.0 <= elapsed <= C.VOICE_ONBOARD_S
                           and app.machine.state != state.State.S10)
        if onboard_visible != getattr(app, "_onboard_projected", False):
            tracker = getattr(app, "page_tracker", None)
            if tracker is not None:
                tracker.absorb(now, duration=C.PAGE_ABSORB_LIGHT_S)
            app._onboard_projected = onboard_visible
        if onboard_visible:
            mode = getattr(app, "voice_mode", "ptt")
            if mode == "wake":
                words = "/".join(getattr(app, "wake_words", C.VOICE_WAKE_WORDS))
                tip = f"先说“{words}”，再说“下一页 / 再讲一遍 / 为什么”"
            elif mode == "always":
                tip = "直接说“下一页 / 再讲一遍 / 为什么”"
            else:
                tip = "按住空格说话：“下一页 / 再讲一遍 / 为什么”"
            alpha = int(200 * min(1.0, max(0.0,
                        (C.VOICE_ONBOARD_S - elapsed) / C.VOICE_ONBOARD_FADE_S)))
            # getattr 兜底：测试用 stub 替换 _text_center 时没有 _get_font
            body_font = getattr(self, "_get_font", lambda _px: None)(
                C.FONT_SIZE_BODY)
            self._text_center(tip, C.OUT_H * 0.045, (210, 230, 255), alpha,
                              font=body_font)
        onboard_fading = (onboard_visible
                          and (C.VOICE_ONBOARD_S - elapsed) < C.VOICE_ONBOARD_FADE_S)
        if hint_fading or onboard_fading:
            # 固定截止到"淡出结束时刻"，逐帧调用不会把窗口越推越远
            ends = []
            if hint_fading:
                ends.append(t0 + hold)
            if onboard_fading:
                ends.append(getattr(app, "onboard_t", 0.0) + C.VOICE_ONBOARD_S)
            Renderer._projection_fade_absorb(app, now,
                                             fade_end=min(ends) if ends else None)

    def _text_center(self, text, y, color, alpha=255, font=None):
        """普通提示/字幕：保留中央左右边界，可使用顶部和底部清晰带。

        font=None 用 HINT 级（self.font）；TITLE/BODY 级由调用方显式传入。
        """
        f = font or self.font
        sx, _sy, sw, _sh = self.safe_rect()
        lines = (self._wrap_text(text, sw, f) if font is not None
                 else self._wrap_text(text, sw))
        line_h = f.get_linesize()
        total_h = line_h * len(lines)
        margin = float(C.SAFE_MARGIN_PX)
        y = min(max(y, margin), C.OUT_H - margin - total_h)
        for i, line in enumerate(lines):
            surf = f.render(line, True, color)
            surf.set_alpha(max(0, min(255, alpha)))
            self.screen.blit(surf, (int(self.ox + (sx + sw / 2) * self.scale
                                        - surf.get_width() / 2),
                                    int(self.oy + (y + i * line_h) * self.scale)))

    def _bottom_line(self, text, color, alpha=255, font_px=None):
        """底部字幕：压到画面最下沿，且永远只占一行。

        书页安全区到 y≈1015 为止；字幕一旦折成两行，顶行会到 y≈969，
        直接压在书页下缘。字号固定用 BODY（不再 40/30 两档跳），放不下
        才省略——绝不折行去盖书。
        """
        sx, _sy, sw, _sh = self.safe_rect()
        f = self._get_font(font_px or C.FONT_SIZE_BODY)
        lines = self._wrap_text(text, sw, f)
        line = lines[0] if lines else text
        if len(lines) > 1:
            while line and f.size(line + "…")[0] > sw * self.scale:
                line = line[:-1]
            line = (line or text[:1]) + "…"
        surf = f.render(line, True, color)
        surf.set_alpha(max(0, min(255, alpha)))
        _bx, by, _bw, bh = self.book_rect()
        # 双下限：既不能高于书页下缘，也不能被底部过扫描切掉。
        y = max(C.OUT_H - C.SAFE_MARGIN_PX - f.get_linesize(), by + bh + 2)
        self.screen.blit(surf, (int(self.ox + (sx + sw / 2) * self.scale
                                    - surf.get_width() / 2),
                                int(self.oy + y * self.scale)))

    def _wrap_text(self, text, max_w, font=None):
        """按中央清晰宽度折行（中文没有空格，逐字断）；最多 3 行，超出省略。"""
        f = font or self.font
        limit = max_w * self.scale
        if f.size(text)[0] <= limit:
            return [text]
        lines, cur = [], ""
        for ch in text:
            if cur and f.size(cur + ch)[0] > limit:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
        if len(lines) > 3:
            lines = lines[:3]
            last = lines[2]
            while last and f.size(last + "…")[0] > limit:
                last = last[:-1]
            lines[2] = last + "…"
        return lines

    def _branch_caption(self, app):
        """探索态底部旁白：告诉孩子当前在哪个分支，左右还能去哪。"""
        node = getattr(app, "branch", None)
        if node is None:
            return
        text = f"{node.title} · {node.caption}"
        self._bottom_line(text, (255, 240, 214), 220)

    def _anchor_halo(self, app, level, pulse=False, t=0.0):
        # 确认光环优先画在指尖：孩子按下的位置就是反馈出现的位置。
        # 锚点物体会在语音里被点名；只有当指尖已离开/未知时才回落到物体中心。
        p = None
        machine = getattr(app, "machine", None)
        if machine is not None and machine.state == state.State.S4A:
            p = getattr(app, "dwell_pos_px", None)
        if p is None:
            if not app.anchor:
                return
            uv = app.anchor_uv
            if uv is None:
                return
            quad = app.obs.quad if app.obs else None
            p = self.page_uv_to_frame(uv, quad, app.calib)
        r = 46 * (1.0 + (0.2 * math.sin(t * 10) if pulse else 0))
        glow.halo(self.screen, self.s(p), int(r * 1.8 * self.scale), "L1", C.AMBER)
        glow.ring(self.screen, self.s(p), int(r * self.scale), level, C.WARM_WHITE)
        glow.dot(self.screen, self.s(p), int(10 * self.scale), level, C.AMBER)

    def _anchor_pos(self, app):
        """指读锚点的幅面坐标（与 _anchor_halo 同一换算），无锚点返回 None。"""
        if not app.anchor or app.anchor_uv is None:
            return None
        quad = app.obs.quad if app.obs else None
        return self.page_uv_to_frame(app.anchor_uv, quad, app.calib)

    def _draw_particles(self, app, st, dt, video_shown):
        """粒子只在非阅读态发射：S0 汇聚提示放书、S4A 离子引导、S6/S7 氛围。

        S3/S5/S10 进入时清场，确保讲述/答问/识字画面干净；S4 保留 miss 的
        柔和重试微光（<1s 自然谢幕）。视频播放时不叠加粒子，保住画面主体。
        """
        f = self.particles
        if f is None:
            return
        prev = self._prev_state
        self._prev_state = st
        if prev is not None and st != prev:
            if st in (state.State.S3, state.State.S5, state.State.S10):
                f.clear()
            elif st == state.State.S4A:
                p = self._anchor_pos(app)
                if p is not None:
                    f.burst(p[0], p[1], n=14, speed=70, color=C.AMBER)
            elif prev == state.State.S4A and st == state.State.S4:
                # miss 不是孩子的错：一小簇青色微光"再试试"，不红不闪不吓
                p = self._anchor_pos(app)
                if p is not None:
                    f.burst(p[0], p[1], n=10, speed=50, color=C.TEAL,
                            life=(0.4, 0.8))
        if st == state.State.S0:
            f.converge(self.book_rect(), C.OUT_W, C.OUT_H, dt)
        elif st == state.State.S4A:
            p = self._anchor_pos(app)
            if p is not None:
                f.sparkle(p[0], p[1], dt)
        elif st == state.State.S6:
            f.ambient(C.OUT_W, C.OUT_H, dt, rate=16, color=C.AMBER)
        elif st == state.State.S7 and not video_shown:
            f.ambient(C.OUT_W, C.OUT_H, dt, rate=12, color=C.TEAL)
        f.update(dt)
        f.draw(self.screen, self.s, self.scale)

    # 角色光效只在"孩子正在看这一页并和它互动"的状态出现：
    # S3 讲述（角色在故事里）、S4 待指物、S4A 指认确认、S5 答问。
    # 摆放/翻页/探索视频态一律不加光，避免干扰识别与视频画面。
    _CHAR_STATES = (state.State.S3, state.State.S4, state.State.S4A,
                    state.State.S5)

    def _page_width_px(self, app) -> float:
        """页宽在当前幅面上的像素长度：归一化半径乘它才是真实大小。"""
        quad = app.obs.quad if getattr(app, "obs", None) else None
        if quad is not None and app.calib is not None:
            p0 = self.page_uv_to_frame((0.0, 0.0), quad, app.calib)
            p1 = self.page_uv_to_frame((1.0, 0.0), quad, app.calib)
            return max(1.0, math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        return max(1.0, self.book_rect()[2])

    def _draw_read_along(self, app, now):
        """指读高亮（双色）：当前行亮、刚读完的那一行留一点余光。

        时间轴来自 `read_along.build_cues`（按发音字数分摊音频时长），这里只
        负责"画到哪"（页坐标→幅面像素，跟随真实书位）和"多亮"。
        与角色光效共用 `page_uv_to_frame`，所以书被挪动/旋转后高亮照样贴住文字。

        为什么只回看一行：把已读的行全部点亮，整页会越读越亮，最后失去指示
        作用；只留上一行的余光，孩子既知道"刚读到哪"，视线又自然落在当前行。
        """
        if not C.READ_ALONG:
            return
        if app.machine.state != state.State.S3:
            return
        cues = getattr(app, "_cue_list", None)
        if not cues:
            return
        t = getattr(app, "_cue_s", 0.0)
        cur = read_along.current_cue(cues, t)
        # 已读余光：亮度约当前行的 1/4，固定不闪
        prev = read_along.prev_cue(cues, t)
        if prev:
            self._read_band(app, prev, max(1, int(C.READ_ALONG_ALPHA * 0.28)))
        if cur:
            level = int(C.READ_ALONG_ALPHA * read_along.fade(cur, t))
            self._read_band(app, cur, level)

    def _read_band(self, app, cue, level: int) -> None:
        """在某一行的位置上画一条竖直衰减的暖白光带（只加色）。"""
        if level <= 0:
            return
        quad = app.obs.quad if getattr(app, "obs", None) else None
        try:
            bx, by, bw, bh = cue["bbox"]
            p0 = self.s(self.page_uv_to_frame((bx, by), quad, app.calib))
            p1 = self.s(self.page_uv_to_frame((bx + bw, by + bh), quad,
                                              app.calib))
        except Exception:                       # noqa: BLE001
            return
        x0, x1 = sorted((p0[0], p1[0]))
        y0, y1 = sorted((p0[1], p1[1]))
        w, h = int(x1 - x0), int(y1 - y0)
        if w < 6 or h < 3:
            return
        # 上下留余量并做竖直衰减：让光"包住"这一行，而不是出现硬边矩形。
        pad = max(2, int(h * 0.4))
        total_h = h + pad * 2
        base = pygame.Surface((1, total_h))
        half = total_h / 2.0
        for i in range(total_h):
            d = abs((i - half) / half)
            k = max(0.0, 1.0 - d ** 1.6)
            v = int(level * k)
            # 暖白：比纯白更像灯光，也不会把纸面洗成灰
            base.set_at((0, i), (v, int(v * 0.94), int(v * 0.82)))
        band = pygame.transform.scale(base, (w, total_h))
        self.screen.blit(band, (int(x0), int(y0) - pad),
                         special_flags=pygame.BLEND_RGB_ADD)

    def _draw_character(self, app, now):
        """角色活化光效：呼吸 + 口型 + 眨眼 + 登场环（指令来自 char_anim）。

        分工：app.char_anim 只算"画什么"（纯函数、可离线单测），本方法负责
        "画到哪"（页坐标→幅面像素，跟随真实书位/标定）与"用哪个原语"。
        投影只加光，半径上限 0.34 页宽，不会洗白正文。
        """
        ch = getattr(app, "char_anim", None)
        if ch is None or not C.CHARACTER_ANIM:
            return
        if app.machine.state not in self._CHAR_STATES:
            return
        cmds = char_anim.build_char_commands(ch, now)
        if not cmds:
            return
        quad = app.obs.quad if getattr(app, "obs", None) else None
        page_w = self._page_width_px(app)
        for cmd in cmds:
            px, py = self.page_uv_to_frame(cmd.uv, quad, app.calib)
            r = max(2, int(cmd.r * page_w * self.scale))
            if cmd.kind == "halo":
                glow.halo(self.screen, self.s((px, py)), int(r * 1.7),
                          "L1", C.AMBER)
            elif cmd.kind == "ring":
                # 登场环的 alpha 只有 0.1 档：>=0.5 用 L2，其余落到 L1，
                # 避免为每一档 alpha 生成新贴图（glow 缓存以亮度为键）。
                lvl = "L2" if cmd.alpha >= 0.5 else "L1"
                glow.ring(self.screen, self.s((px, py)), r, lvl,
                          C.WARM_WHITE, width_px=max(2, int(r * 0.10)))
            elif cmd.kind == "dot":
                glow.dot(self.screen, self.s((px, py)), r, cmd.level, C.AMBER)
            elif cmd.kind == "spark":
                glow.spark(self.screen, self.s((px, py)), r, cmd.alpha,
                           C.WARM_WHITE)
        spec = char_anim.entry_burst(ch, now)
        if spec and self.particles is not None:
            key = char_anim.barkey(ch)
            if getattr(app, "_char_burst_key", None) != key:
                app._char_burst_key = key
                cx, cy = char_anim.center_uv(ch)
                px, py = self.page_uv_to_frame((cx, cy), quad, app.calib)
                self.particles.burst(px, py, n=spec[0], speed=spec[1],
                                     color=C.AMBER)

    def _page_halo(self, app):
        bx, by, bw, bh = self.book_rect()
        step = 120
        for i in range(0, int(bw), step):
            for j in (0, int(bh)):
                glow.dot(self.screen, self.s((bx + i, by + j)),
                         max(2, int(3 * self.scale)), "L1", C.AMBER)

    def _edge_particles(self, p, t):
        n = 90
        for i in range(n):
            side = i % 4
            k = ((i * 37) % 100) / 100.0
            if side == 0:
                x, y = k * C.OUT_W, -40 + p * 40
            elif side == 1:
                x, y = C.OUT_W + 40 - p * 40, k * C.OUT_H
            elif side == 2:
                x, y = k * C.OUT_W, C.OUT_H + 40 - p * 40
            else:
                x, y = -40 + p * 40, k * C.OUT_H
            jitter = 6 * math.sin(t * 3 + i)
            glow.dot(self.screen, self.s((x + jitter, y + jitter)),
                     max(2, int(4 * p * self.scale)), "L2", C.AMBER)

    def _field_particles(self, t):
        for i in range(70):
            x = (i * 197) % C.OUT_W
            y = (i * 113 + t * 22) % C.OUT_H
            glow.dot(self.screen, self.s((x, y)),
                     max(2, int(3 * self.scale)), "L1", C.TEAL)

    def _branch(self, side, app, t):
        y = C.OUT_H * 0.55
        left = (C.OUT_W * 0.28, y)
        right = (C.OUT_W * 0.72, y)
        glow.ring(self.screen, self.s(right if side == "right" else left),
                  int(70 * self.scale), "L4", C.WARM_WHITE)
        glow.ring(self.screen, self.s(left if side == "left" else right),
                  int(52 * self.scale), "L2", C.AMBER)
        glow.path(self.screen,
                  [self.frame_center(), right if side == "right" else left],
                  "L2", C.AMBER, max(3, int(5 * self.scale)),
                  dash_phase=(t * 160) % 400)
