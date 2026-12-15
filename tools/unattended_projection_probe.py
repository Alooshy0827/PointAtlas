"""无人值守投影短测（仅测试进程使用，不写入生产业务代码）。

在真实 display/camera 上启动 app.main，用状态驱动的方式向 pygame 事件队列
注入 KEYDOWN(K_c)，模拟按 C 开卡 / 收卡；采集逐帧 trace、关键事件与窗口截图，
随后自动退出，避免投影长时间点亮。

等价于此前"把 UI 自动化产生的 TEXTINPUT('c') 转成 KEYDOWN(K_c)"的测试进程
适配器；未使用 SDL dummy，未改动 app/ 下的检测或状态机逻辑。

用法（项目根目录，唯一解释器）：
    set POINTATLAS_PAGE_DIAG=1
    python -m tools.unattended_projection_probe --display 1 --camera 1 --seconds 75
可选：POINTATLAS_PAGE_ABSORB_S=2 做 A/B；POINTATLAS_FADE_ABSORB_S=0.25 收窄淡出窗口。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIAG = ROOT / "data" / "diag"
DIAG.mkdir(parents=True, exist_ok=True)

# 必须在 App.__init__ 读取之前打开逐帧诊断
os.environ["POINTATLAS_PAGE_DIAG"] = "1"

import pygame  # noqa: E402

from app import main as M  # noqa: E402
from app import state as ST  # noqa: E402

S = {
    "app": None,
    "t0": None,
    "phase": "boot",
    "s4_since": None,
    "open_t": None,
    "s10_since": None,
    "close_t": None,
    "s4_after_since": None,
    "shot_saved": False,
    "changed_n": 0,
    "events": [],
}
RUN_ID = time.strftime("%Y%m%d_%H%M%S")
EVENT_PATH = DIAG / f"unattended_{RUN_ID}_events.jsonl"
SUMMARY_PATH = DIAG / f"unattended_{RUN_ID}_summary.json"
SHOT_PATH = DIAG / f"unattended_{RUN_ID}_s10_window.png"

_orig_get = pygame.event.get
_orig_init = M.App.__init__


def _log(kind: str, now: float, **extra):
    app = S["app"]
    rec = {"t": round(now, 3), "kind": kind,
           "state": app.machine.state.value if app is not None else None,
           "card": bool(getattr(app, "card_surf", None)) if app else None}
    rec.update(extra)
    S["events"].append(rec)
    with EVENT_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _key_c():
    """合成一次 C 键按下；只进测试进程的事件队列。"""
    return pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c,
                              mod=0, unicode="c")


def _init(self, args):
    _orig_init(self, args)
    S["app"] = self


def _drive(app, now: float, events: list):
    """状态驱动的无人值守脚本：静置 S4 → 按 C 开卡 → 保持 → 按 C 收卡 → 回 S4。"""
    st = app.machine.state
    phase = S["phase"]
    elapsed = now - S["t0"]

    # 统计本轮假翻页：与 trace 的 changed 字段互为佐证
    obs = getattr(app, "obs", None)
    if obs is not None and getattr(obs, "page_changed", False):
        S["changed_n"] += 1
        _log("page_changed", now,
             diff=round(float(obs.page_diff or 0.0), 5),
             thr=app.page_tracker.page_threshold)

    if phase == "boot":
        if st == ST.State.S4:
            S["s4_since"] = now
            S["phase"] = "s4_stable"
            _log("s4_entered", now)
        elif elapsed > 30.0:
            _log("s4_not_reached", now)
            events.append(_key_c())
            S["open_t"] = now
            S["phase"] = "wait_s10"

    elif phase == "s4_stable":
        if st != ST.State.S4:
            _log("s4_broken_before_open", now)
            S["s4_since"] = None
            S["phase"] = "boot"
        elif now - S["s4_since"] >= 3.0:
            _log("press_c_open", now, s4_stable_s=round(now - S["s4_since"], 3))
            events.append(_key_c())
            S["open_t"] = now
            S["phase"] = "wait_s10"

    elif phase == "wait_s10":
        if st == ST.State.S10:
            S["s10_since"] = now
            S["phase"] = "s10_hold"
            _log("card_opened", now, after_press_s=round(now - S["open_t"], 3))
        elif now - S["open_t"] > 7.0:
            _log("card_not_opened", now)
            S["close_t"] = now
            S["phase"] = "after_close"

    elif phase == "s10_hold":
        held = now - S["s10_since"]
        if (not S["shot_saved"] and held >= 1.0
                and getattr(app, "card_surf", None) is not None):
            try:
                pygame.image.save(app.screen, str(SHOT_PATH))
                S["shot_saved"] = True
                _log("window_shot_saved", now, path=SHOT_PATH.name)
            except Exception as exc:
                _log("window_shot_failed", now, error=repr(exc))
        if st != ST.State.S10:
            _log("card_interrupted", now, held_s=round(held, 3))
            S["close_t"] = now
            S["phase"] = "after_close"
        elif held >= 6.0:
            _log("press_c_close", now, held_s=round(held, 3))
            events.append(_key_c())
            S["close_t"] = now
            S["phase"] = "after_close"

    elif phase == "after_close":
        if st == ST.State.S4:
            if S["s4_after_since"] is None:
                S["s4_after_since"] = now
                _log("back_to_s4", now)
            elif now - S["s4_after_since"] >= 4.0:
                _log("done", now)
                app._quit_requested = True
                S["phase"] = "finished"
        elif now - S["close_t"] > 20.0:
            _log("done_timeout", now)
            app._quit_requested = True
            S["phase"] = "finished"


def _get(*args, **kwargs):
    events = list(_orig_get(*args, **kwargs))
    app = S["app"]
    if app is None or S["t0"] is None:
        return events
    now = time.perf_counter()
    try:
        _drive(app, now, events)
    except Exception as exc:
        _log("drive_error", now, error=repr(exc))
    return events


def _watchdog(hard_s: float, stop: threading.Event):
    """硬护栏：超时先请求退出，再超时强制结束，绝不让投影一直亮着。"""
    deadline = time.perf_counter() + hard_s
    while not stop.wait(0.5):
        now = time.perf_counter()
        app = S["app"]
        if now > deadline and app is not None:
            app._quit_requested = True
            if S["phase"] != "finished":
                _log("watchdog_quit", now)
                S["phase"] = "finished"
        if now > deadline + 8.0:
            try:
                with EVENT_PATH.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"kind": "hard_exit",
                                        "t": round(now, 3)}) + "\n")
            except Exception:
                pass
            os._exit(3)


def run(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PointAtlas 无人值守投影短测")
    ap.add_argument("--display", type=int, default=1)
    ap.add_argument("--camera", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=75.0,
                    help="硬护栏时长（秒），到点自动退出")
    ap.add_argument("--tag", default="", help="本轮备注，写入 summary")
    a = ap.parse_args(argv)

    S["t0"] = time.perf_counter()
    M.App.__init__ = _init
    pygame.event.get = _get
    stop = threading.Event()
    threading.Thread(target=_watchdog, args=(a.seconds, stop),
                     daemon=True).start()

    app_argv = ["--display", str(a.display), "--camera", str(a.camera),
                "--backend", "http", "--voice-mode", "ptt", "--no-audio",
                "--no-lesson", "--debug"]
    summary = {
        "run_id": RUN_ID, "tag": a.tag,
        "t_start": round(S["t0"], 3),
        "argv": app_argv,
        "absorb_s": os.getenv("POINTATLAS_PAGE_ABSORB_S", "default(1.0)"),
        "fade_absorb_s": os.getenv("POINTATLAS_FADE_ABSORB_S", "default(None)"),
        "event_file": EVENT_PATH.name,
        "shot_file": SHOT_PATH.name if SHOT_PATH.exists() else None,
    }
    print(f"[unattended] run={RUN_ID} t_start={S['t0']:.3f} "
          f"hard_timeout={a.seconds}s", flush=True)
    _log("run_start", S["t0"], tag=a.tag)

    code = 0
    try:
        code = M.main(app_argv)
    except Exception as exc:
        _log("fatal", time.perf_counter(), error=repr(exc))
        code = 1
        print(f"[unattended] fatal: {exc!r}", flush=True)
    finally:
        stop.set()
        t_end = time.perf_counter()
        summary.update({
            "t_end": round(t_end, 3),
            "duration_s": round(t_end - S["t0"], 3),
            "exit_code": code,
            "changed_count_in_loop": S["changed_n"],
            "phase": S["phase"],
            "events": S["events"],
            "shot_file": SHOT_PATH.name if SHOT_PATH.exists() else None,
        })
        SUMMARY_PATH.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[unattended] done in {summary['duration_s']}s, "
              f"changed={S['changed_n']}, phase={S['phase']}", flush=True)
        print(f"[unattended] events={EVENT_PATH}", flush=True)
        print(f"[unattended] summary={SUMMARY_PATH}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(run())
