"""现场标定向导与运行时漂移自检（2026-11-14 自 app/main.py 拆出，代码未改动）。

CalibWizard：K 键一键标定——投棋盘格 → 抓帧 → 单应 → 残差 → 择优保存，
棋盘格失败自动回落四角白点。DriftMonitor：每 10 min 投白点反查残差，
超阈值暂停指物并要求重标，避免"投影被碰了一下没人知道"。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pygame

from . import calib as calib_mod
from . import calib_auto
from . import config as C
from .canvas import _canvas_surface, _dots_canvas


class CalibWizard:
    """现场一键标定（K 键）：投棋盘格 → 抓帧 → 标定 → 显示残差 → 择优保存。

    为什么要走"投图案"这条链路：吊装后投影与相机的位置都不可见，靠人拿尺
    量四角既不现实也不准。让投影自己投出已知图案，相机拍回来做单应，
    是最短的一条标定路径。棋盘格失败（遮挡/对焦）自动回落四角白点。
    """

    CHECKER = "checker"
    DOTS = "dots"

    def __init__(self, calib_path=None):
        self.calib_path = Path(calib_path) if calib_path else None
        self.active = False
        self.phase = ""
        self.t0 = 0.0
        self.try_no = 0
        self.result: calib_mod.Calibration | None = None
        self.message = ""
        self.detail = ""
        self._surf = None
        self._font = None
        self._fails = 0

    def font(self):
        if self._font is None:
            try:
                self._font = pygame.font.SysFont("microsoftyahei", 34)
            except Exception:
                self._font = pygame.font.Font(None, 36)
        return self._font

    # --- 生命周期 ---
    def start(self, now: float, method: str = calib_auto.CHECKER):
        self.active = True
        self.phase = method
        self.t0 = now
        self.try_no = 1
        self.result = None
        self.message = "正在标定，请把手移出光路"
        self.detail = ""
        self._fails = 0
        self._surf = _canvas_surface(calib_auto.render_pattern(method))

    def cancel(self):
        self.active = False
        self.phase = ""
        self.result = None

    def tick(self, now: float, camera):
        """推进一帧；产生新的可用标定时返回一次 Calibration。"""
        if not self.active:
            return None
        if self.phase == "result":
            if now - self.t0 >= C.CALIB_RESULT_S:
                self.active = False
            return None
        if now - self.t0 < C.CALIB_COUNTDOWN_S:
            return None

        ok, frame, _ = camera.read()
        if not ok or frame is None:
            self._fails += 1
            if self._fails >= C.CALIB_CAPTURE_TRIES:
                self._finish(now, None, "相机没有画面")
            return None
        self._fails = 0

        if self.phase == self.DOTS:
            cal = calib_mod.calibrate_from_frame(frame)
        else:
            cal = calib_auto.auto_calibrate(frame, self.phase, fallback=False)
        if cal is not None:
            self._finish(now, cal, "")
            return cal

        if self.phase != self.DOTS and self.try_no < C.CALIB_RETRY + 1:
            self.try_no += 1
            self.t0 = now
            self.message = f"没看清图案，重试 {self.try_no}/{C.CALIB_RETRY + 1}"
            print(f"[calib] {self.message}")
            return None
        if self.phase != self.DOTS:
            self.phase = self.DOTS
            self.t0 = now
            self.message = "改用四角白点"
            print("[calib] 图案标定失败，回落四角白点")
            self._surf = _canvas_surface(
                _dots_canvas(calib_mod.projected_corners()))
            return None

        self._finish(now, None, "四点白点也没找到，请检查投影与相机")
        return None

    def _finish(self, now: float, cal, detail: str):
        self.t0 = now
        self.phase = "result"
        self.result = cal
        self.detail = detail
        if cal is None:
            self.message = "标定失败"
            print(f"[calib] 标定失败：{detail}")
            return
        saved = calib_auto.save_if_better(cal, self.calib_path)
        self.message = (f"标定完成  残差 {cal.residual_mm:.2f} mm"
                        f"  {'已保存' if saved else '保留旧标定（更好）'}")
        print(f"[calib] {self.message}")

    # --- 绘制 ---
    def draw(self, screen, origin, now: float):
        if not self.active:
            return
        ox, oy, fw, fh = origin
        if self.phase == "result":
            screen.fill((0, 0, 0), pygame.Rect(ox, oy, fw, fh))
        elif self._surf is not None:
            screen.blit(pygame.transform.smoothscale(self._surf, (fw, fh)),
                        (ox, oy))
            # 倒计时文字会投进画面被相机拍到、干扰角点检测：
            # 只在最后 0.8 s 之前显示，抓帧那一刻画面是干净的棋盘格。
            left = C.CALIB_COUNTDOWN_S - (now - self.t0)
            if left > 0.8:
                self._text(screen, ox, oy, fh,
                           f"{self.message}  {left:0.0f}", (255, 236, 180))
            return

        color = (190, 255, 210) if self.result is not None else (255, 200, 160)
        self._text(screen, ox, oy, fh, self.message, color)
        if self.detail:
            self._text(screen, ox, oy, fh + 46, self.detail, (255, 210, 200))
        self._text(screen, ox, oy, fh + 46, "按 ESC 取消 / 按 K 重新开始",
                   (170, 170, 170))

    def _text(self, screen, ox, oy, fh, text, color):
        surf = self.font().render(text, True, color)
        screen.blit(surf, (ox + int(C.OUT_W * 0.10), oy + fh - 120))


class DriftMonitor:
    """运行时标定漂移自检：定时投白点 → 抓帧 → 反查残差。

    为什么必须做：投影被碰一下、相机被挪一点，单应就偏了，但界面看起来
    完全正常——孩子指左边、光圈落在右边。每 10 min 自查一次，超过
    REPROJ_TOL_MM 就暂停指物并要求重标，比"错了也没人知道"要好。

    告警看的是**相对第一次成功自检的变化量**：书页弯曲/镜头畸变会让
    幅面角上的白点有固定的几毫米偏差，那个常数不是故障（真机实测
    ～5 mm）；相机/投影真的被碰了，白点位置会整体移动，相对量才准。
    """

    def __init__(self, period: float | None = None):
        self.period = C.CALIB_DRIFT_PERIOD_S if period is None else period
        self.active = False
        self.t0 = 0.0
        self.next_t = 0.0
        self._surf = None
        self._fails = 0
        self.baseline_cam: "np.ndarray | None" = None

    def reset(self):
        """新标定生效后丢掉旧基线（场景/几何已变，旧基线没有意义）。"""
        self.baseline_cam = None

    def schedule(self, now: float):
        self.next_t = now + self.period

    def due(self, now: float, calib) -> bool:
        return (calib is not None and not self.active and now >= self.next_t)

    def start(self, now: float, calib):
        self.active = True
        self.t0 = now
        self._fails = 0
        self._surf = _canvas_surface(
            _dots_canvas(calib_mod.projected_corners()))

    def tick(self, now: float, camera, calib) -> float | None:
        """返回相对基线的漂移（mm）；建立基线的首次返回 None。"""
        if not self.active:
            return None
        if now - self.t0 < C.CALIB_DRIFT_HOLD_S:
            return None
        ok, frame, _ = camera.read()
        expected = calib.frame_to_camera(calib_mod.projected_corners())
        dots = (calib_mod.locate_dots(frame, expected)
                if ok and frame is not None else None)
        if dots is None:
            self._fails += 1
            if self._fails >= C.CALIB_DRIFT_TRIES:
                self._stop(now)
            return None
        self._stop(now)
        if self.baseline_cam is None:
            self.baseline_cam = np.asarray(dots, dtype=np.float64)
            base = calib_mod.drift_mm(calib, dots)
            print(f"[calib] 漂移基线已记录（静态偏差 {base:.1f} mm，"
                  "之后按变化量告警）")
            return None
        return calib_mod.drift_delta_mm(calib, dots, self.baseline_cam)

    def _stop(self, now: float):
        self.active = False
        self._surf = None
        self.schedule(now)

    def draw(self, screen, origin):
        if self.active and self._surf is not None:
            ox, oy, fw, fh = origin
            screen.blit(pygame.transform.smoothscale(self._surf, (fw, fh)),
                        (ox, oy))
