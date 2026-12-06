"""投影端交互式教程：不弹第二个窗口，直接在光里一步一步教孩子。

设计口径：
- 教程是叠加层，不改状态机；孩子照做时，状态机自然前进；
- 每一步只等一个动作（放书 / 听讲 / 指+捏 / 翻页 / 开口问），
  等到就反馈，等不到给提示并可跳过；
- 语音用现有 TTS，画面用 Renderer 画底部纸卡 + 目标光圈；
- 默认首次开机自动进入，完成后写标记；按 T 随时重学，ESC/N 可跳过/下一步。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config as C
from . import state

MARKER = Path(__file__).resolve().parent.parent / "data" / ".tutorial_done"
FINGER_PATH = Path(__file__).resolve().parent.parent / "data" / "finger_calib.json"
FINGER_MAX_OFFSET_PX = 120.0


@dataclass
class Step:
    key: str
    title: str
    prompt: str
    hint: str = ""
    timeout: float = 30.0


STEPS = (
    Step("welcome", "认识小纸",
         "嗨，我是小纸。我们花一分钟，学会一起读书。",
         "看完会自动进入下一步", 4.0),
    Step("place", "把书放到光里",
         "把绘本摊平，放到光框中间，手拿开。",
         "书页要摊平，别让手挡住页角", 45.0),
    Step("listen", "先听一小段",
         "我看到书啦。先听我讲一小段。",
         "不想听时可以随时说话打断我", 12.0),
    Step("point", "指一指，捏一下",
         "用食指指一指画面里的小狗；光点变大后，拇指和食指轻轻捏一下。",
         "指住不动 1.2 秒也可以", 40.0),
    Step("turn", "翻一页",
         "想继续听，就翻一页。",
         "把书页完整翻过去，等我看到新页", 40.0),
    Step("ask", "直接问我",
         "也可以直接问我：为什么？",
         "看着书说话，我就会回答", 30.0),
    Step("done", "你学会啦",
         "你学会啦：放书、听故事、指一指、翻一页。",
         "按 T 可以再学一次", 4.0),
)


@dataclass
class Tutorial:
    active: bool = False
    step: int = 0
    step_t0: float = 0.0
    spoken: set[str] = field(default_factory=set)
    completed: bool = False
    _last_advance: float = 0.0

    @property
    def current(self) -> Step | None:
        return STEPS[self.step] if 0 <= self.step < len(STEPS) else None

    def start(self, now: float):
        self.active = True
        self.step = 0
        self.step_t0 = now
        self.spoken.clear()
        self.completed = False

    def stop(self, completed: bool = False):
        self.active = False
        self.completed = completed

    def next(self, now: float):
        if not self.active:
            return
        self._advance(now)

    def _advance(self, now: float):
        self.step += 1
        self.step_t0 = now
        self._last_advance = now
        if self.step >= len(STEPS):
            self.active = False
            self.completed = True
            return
        if STEPS[self.step].key == "done":
            self.completed = True

    def _say(self, app, text: str):
        if not text or text in self.spoken:
            return
        self.spoken.add(text)
        try:
            app._say_async(text)                     # noqa: SLF001 同包协作
        except Exception:                            # noqa: BLE001
            pass

    def _book_seen(self, app, signals) -> bool:
        obs = getattr(app, "obs", None)
        if obs is not None and getattr(obs, "found", False):
            return True
        st = app.machine.state
        return st in (state.State.S1, state.State.S2, state.State.S3,
                      state.State.S4, state.State.S4A, state.State.S5)

    def update(self, app, now: float, signals=None, transitions=None) -> None:
        if not self.active:
            return
        step = self.current
        if step is None:
            self.stop(completed=True)
            return
        # 进入新步骤时投一次语音提示
        self._say(app, step.prompt)
        elapsed = now - self.step_t0
        reasons = {str(getattr(t, "reason", "")) for t in (transitions or [])}
        pressed = bool(getattr(signals, "point_press", False)
                       or getattr(app, "dwell_fired", False))
        state_now = app.machine.state

        if step.key == "welcome":
            if elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "place":
            if self._book_seen(app, signals):
                self._advance(now)
            elif elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "listen":
            if state_now in (state.State.S3, state.State.S4,
                             state.State.S4A) or elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "point":
            if pressed or "point.hit" in reasons or state_now == state.State.S5:
                self._say(app, "对，就是这样。")
                self._advance(now)
            elif elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "turn":
            if "page.changed" in reasons or state_now == state.State.S2:
                self._say(app, "翻页成功，我看到新页了。")
                self._advance(now)
            elif elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "ask":
            if ("answer.done" in reasons or "point.hit" in reasons
                    or state_now == state.State.S5):
                self._say(app, "听到你的问题了，真棒。")
                self._advance(now)
            elif elapsed >= step.timeout:
                self._advance(now)
        elif step.key == "done":
            if elapsed >= step.timeout:
                self.stop(completed=True)

        if self.completed:
            try:
                MARKER.parent.mkdir(parents=True, exist_ok=True)
                MARKER.write_text(str(int(time.time())), encoding="utf-8")
            except OSError:
                pass


def should_auto_start() -> bool:
    mode = str(getattr(C, "TUTORIAL_MODE", "auto")).lower()
    if mode in ("0", "off", "false", "no"):
        return False
    if mode in ("1", "force", "on", "true", "yes"):
        return True
    return not MARKER.exists()


def load_finger_offset() -> tuple[float, float]:
    """读取上次手指偏移校准；缺失/损坏一律回 (0,0)。"""
    try:
        data = json.loads(FINGER_PATH.read_text(encoding="utf-8"))
        raw = data.get("offset_px") or [0.0, 0.0]
        dx, dy = float(raw[0]), float(raw[1])
        if abs(dx) <= FINGER_MAX_OFFSET_PX and abs(dy) <= FINGER_MAX_OFFSET_PX:
            return dx, dy
    except Exception:                                # noqa: BLE001
        pass
    return 0.0, 0.0


def should_finger_calib() -> bool:
    mode = str(getattr(C, "FINGER_CALIB_MODE", "auto")).lower()
    if mode in ("0", "off", "false", "no"):
        return False
    if mode in ("1", "force", "on", "true", "yes"):
        return True
    return not FINGER_PATH.exists()


@dataclass
class FingerCalibration:
    """投一个十字，让孩子指住，记录“系统以为的指尖 - 目标”的固定偏移。

    偏移保存在 data/finger_calib.json，不改 calib.json；运行时在
    App 的 dwell_pos_px/last_tip 上统一扣掉，光点与触控一起回正。
    """
    active: bool = False
    completed: bool = False
    target: tuple[float, float] | None = None
    t0: float = 0.0
    old_offset: tuple[float, float] = (0.0, 0.0)
    retried: bool = False

    def start(self, app, now: float) -> bool:
        if getattr(app, "calib", None) is None:
            app._say_async("先按 K 完成投影标定，再校准手指")
            return False
        self.completed = False
        bx, by, bw, bh = app.renderer.book_rect()
        self.target = (bx + bw / 2.0, by + bh / 2.0)
        self.old_offset = tuple(getattr(app, "finger_offset_px", (0.0, 0.0)))
        app.finger_offset_px = (0.0, 0.0)
        self.active = True
        self.t0 = now
        self.retried = False
        dwell = getattr(app, "dwell", None)
        if dwell is not None:
            dwell.reset()
        app.dwell_fired = False
        app.dwell_progress = 0.0
        app.dwell_pos_px = None
        app._say_async("把食指指到光点中心，停一下")
        return True

    def update(self, app, now: float) -> bool:
        """返回 True 表示本次校准刚结束（成功或超时）。"""
        if not self.active:
            return False
        if (getattr(app, "dwell_fired", False)
                and getattr(app, "dwell_pos_px", None) is not None
                and self.target is not None):
            dx = float(app.dwell_pos_px[0] - self.target[0])
            dy = float(app.dwell_pos_px[1] - self.target[1])
            if abs(dx) <= FINGER_MAX_OFFSET_PX and abs(dy) <= FINGER_MAX_OFFSET_PX:
                self._save(dx, dy)
                app.finger_offset_px = (dx, dy)
                self.active = False
                self.completed = True
                app._say_async("记住你的手指啦")
                return True
            if not self.retried:
                # 第一次偏得离谱：不要写坏校准，让孩子再指一次
                self.retried = True
                self.t0 = now
                app.dwell.reset()
                app._say_async("再指一次光点中心，手停住")
        if now - self.t0 > 25.0:
            app.finger_offset_px = self.old_offset
            self.active = False
            app._say_async("没关系，先这样")
            return True
        return False

    @staticmethod
    def _save(dx: float, dy: float) -> None:
        try:
            FINGER_PATH.parent.mkdir(parents=True, exist_ok=True)
            FINGER_PATH.write_text(json.dumps({
                "offset_px": [round(dx, 2), round(dy, 2)],
                "created": int(time.time()),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
