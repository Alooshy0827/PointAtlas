"""合成相机仿真：无投影仪/相机/麦克风，用合成帧驱动真实 App 主循环。

与 tools/sim_books.py 的分工：sim_books 验证感知模块（书页检测/OCR/拼音/
TTS-ASR 回环）；本脚本验证**主循环集成**——真实 PageTracker、真实标定几何、
真实状态机、真实意图分类，只有相机帧与手部检测结果是脚本化的。

覆盖场景：
  阅读闭环 S0→S1→S2→S3→S4→S4a→S5→S4、指物命中/未命中、翻页换档案、
  遮挡冻结、相机掉线重连、书推走静默提示、孩子主动说关键词进入 S6、家长模式、拼音卡片。

用法：
    python -m tools.sim_camera            # 完整闭环（确定性，耗时随宿主算力）
    python -m tools.sim_camera --quick    # 只跑阅读闭环

时序由 VirtualClock 驱动：每帧恒定推进 1/60 s、与宿主墙钟解耦，因此负载高低
都不改变逻辑结果（翻页门控采样、手检测时隙不再因掉帧而饿死/混叠），可复现。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pygame  # noqa: E402

from app import calib as calib_mod  # noqa: E402
from app import camera as camera_mod  # noqa: E402
from app import config as C  # noqa: E402
from app import display as display_mod  # noqa: E402
from app import hand as hand_mod  # noqa: E402
from app import main as main_mod  # noqa: E402
from app import page as page_mod  # noqa: E402
from app import state as state_mod  # noqa: E402
from app import tutorial as tutorial_mod  # noqa: E402
from backend.agents import char_dict, vocab  # noqa: E402

OUT_DIR = ROOT / "data" / "output" / "sim_camera"
REPORT_DIR = ROOT / "data" / "reports"
SPREAD_A = ROOT / "tools" / "sim_pages" / "三个和尚_008.jpg"
SPREAD_B = ROOT / "tools" / "sim_pages" / "三个和尚_012.jpg"

# 虚拟吊装几何：相机在投影仪右侧 5 cm、同高 480 mm，光轴落在幅面 (350, 168.75) mm，
# 画面带 2° 旋转（非轴对齐，逼单应/DLT 走完整路径）。
AXIS_MM = np.array([350.0, 168.75])
ROT_DEG = 2.0
BOOK_MM = np.array([[90.0, 18.75], [510.0, 18.75],
                    [510.0, 318.75], [90.0, 318.75]])
PANEL_MM = np.array([[0.0, 0.0], [600.0, 0.0],
                     [600.0, 337.5], [0.0, 337.5]])

ANCHORS_A = [
    {"name": "小和尚", "bbox": [0.18, 0.28, 0.18, 0.24]},
    {"name": "水缸", "bbox": [0.60, 0.50, 0.22, 0.28]},
]
ANCHORS_B = [
    {"name": "大和尚", "bbox": [0.30, 0.30, 0.20, 0.30]},
    {"name": "扁担", "bbox": [0.65, 0.20, 0.20, 0.15]},
]
STORY_A = "小和尚挑水喝，水缸满满当当。"
STORY_B = "大和尚来了，扁担两头晃悠悠。"


def _mm2cam_matrix() -> np.ndarray:
    th = math.radians(ROT_DEG)
    rot = np.array([[math.cos(th), -math.sin(th), 0],
                    [math.sin(th), math.cos(th), 0],
                    [0, 0, 1]], dtype=np.float64)
    trans = np.array([[1, 0, -AXIS_MM[0]],
                      [0, 1, -AXIS_MM[1]],
                      [0, 0, 1]], dtype=np.float64)
    # CAM_PX_PER_M 是 px/米，输入是毫米 → 除 1000；光轴落在画面中心而非 (0,0)
    ppm = C.CAM_PX_PER_M / 1000.0
    scale = np.diag([ppm, ppm, 1.0])
    center = np.array([[1, 0, C.CAM_W / 2.0],
                       [0, 1, C.CAM_H / 2.0],
                       [0, 0, 1]], dtype=np.float64)
    return center @ scale @ rot @ trans


H_MM2CAM = _mm2cam_matrix()
H_CAM2MM = np.linalg.inv(H_MM2CAM)


def mm2cam(pts_mm) -> np.ndarray:
    return calib_mod.apply_homography(H_MM2CAM, pts_mm)


def cam2mm(pts_cam) -> np.ndarray:
    return calib_mod.apply_homography(H_CAM2MM, pts_cam)


def finger_tip_cam(paper_mm, height_mm=C.POINT_HEIGHT_MM) -> np.ndarray:
    """纸面点上方 h 处的指尖，在相机里看起来落在哪（视差正演）。

    App 的 finger_to_mm 做逆变换补偿；仿真用正演生成指尖，
    两者对不上就说明补偿公式或标定链路有 bug。
    """
    k = 1.0 / (1.0 - min(0.99, height_mm / C.CAM_HEIGHT_MM))
    apparent = AXIS_MM + (np.asarray(paper_mm, dtype=np.float64) - AXIS_MM) * k
    return mm2cam([apparent])[0]


def uv_to_mm(uv) -> np.ndarray:
    """页归一化坐标 → 幅面毫米（书在幅面内居中）。"""
    return np.array([90.0 + uv[0] * 420.0, 18.75 + uv[1] * 300.0])


def build_calib() -> calib_mod.Calibration:
    dst = calib_mod.projected_corners()
    src = mm2cam(dst / C.PX_PER_M * 1000.0)
    cal = calib_mod.Calibration.from_points(src, dst)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cal.save(OUT_DIR / "calib.json")
    return cal


class World:
    """脚本化的物理世界：书在不在、翻到哪页、指尖在哪、相机是否掉线。"""

    def __init__(self):
        self.book_present = False
        self.spread = "A"
        self.tip_mm: np.ndarray | None = None
        self.gesture: str | None = None
        self.occlude = False
        self.camera_ok = True
        self.allow_reopen = True
        self._spreads = {}
        self._noise = np.random.default_rng(7)

    def spread_img(self) -> np.ndarray:
        if self.spread not in self._spreads:
            path = SPREAD_A if self.spread == "A" else SPREAD_B
            img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8),
                               cv2.IMREAD_COLOR)
            if img is None:
                raise RuntimeError(f"缺少仿真书页素材：{path}（先跑 tools.export_sim_pages）")
            self._spreads[self.spread] = img
        return self._spreads[self.spread]

    def render(self) -> np.ndarray:
        frame = np.full((C.CAM_H, C.CAM_W, 3), 85, np.uint8)  # 桌面
        panel = mm2cam(PANEL_MM).astype(np.int32)
        cv2.fillPoly(frame, [panel], (135, 135, 135))          # 灰垫板
        if self.book_present:
            quad = mm2cam(BOOK_MM).astype(np.float32)
            src = self.spread_img()
            h, w = src.shape[:2]
            src_quad = np.array([[0, 0], [w - 1, 0],
                                 [w - 1, h - 1], [0, h - 1]], np.float32)
            M = cv2.getPerspectiveTransform(src_quad,
                                            calib_mod.order_quad(quad).astype(np.float32))
            cv2.warpPerspective(src, M, (C.CAM_W, C.CAM_H), dst=frame,
                                borderMode=cv2.BORDER_TRANSPARENT)
        skin = (120, 160, 230)  # BGR，HSV 落在 config 肤色区间
        if self.tip_mm is not None:
            tip = finger_tip_cam(self.tip_mm).astype(int)
            cv2.ellipse(frame, tuple(tip), (15, 19), 0, 0, 360, skin, -1)
            palm = (tip[0] + 35, tip[1] + 55)
            cv2.ellipse(frame, palm, (38, 48), 0, 0, 360, skin, -1)
        if self.occlude:
            edge = mm2cam([[510.0, 168.75]])[0].astype(int)
            cv2.ellipse(frame, tuple(edge), (170, 140), 0, 0, 360, skin, -1)
        noise = self._noise.normal(0, 2.0, frame.shape)
        return np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)


class VirtualClock:
    """确定性虚拟时钟：每处理一帧恒定推进 1/60 s，与宿主墙钟解耦。

    翻页门控要累计足够帧样本、手检测按 int(now*30)%3 分时隙，两者都耦合帧率。
    宿主负载高时真实帧率跌落：门控在墙钟超时内采不满样本，或时隙混叠
    （如 10 fps 时 now*30 每帧 +3、余数恒定，手检测可能整段不跑），造成偶发
    FAIL。虚拟时钟让 now 每帧恒定 +1/60 s，逻辑结果只取决于帧序、与负载无关，
    仿真因此可复现；tick 不睡眠，跑完反而比真实 60 fps 更快。
    """

    def __init__(self, fps: float = 60.0, base: float = 1000.0):
        self.t = base
        self.dt = 1.0 / fps

    def perf_counter(self) -> float:
        return self.t

    def advance(self) -> None:
        self.t += self.dt


class _TimeShim:
    """把模块内 time.perf_counter/monotonic 指向虚拟时钟，其余委托真实 time。"""

    def __init__(self, vc: VirtualClock, real):
        self._vc = vc
        self._real = real

    def perf_counter(self) -> float:
        return self._vc.t

    def monotonic(self) -> float:
        return self._vc.t

    def __getattr__(self, name):
        return getattr(self._real, name)


class _FrameClock:
    """替代 pygame.time.Clock：tick 不睡眠，只把虚拟时钟推进一帧。"""

    def __init__(self, vc: VirtualClock):
        self._vc = vc

    def tick(self, fps: int = 0) -> int:
        self._vc.advance()
        return int(self._vc.dt * 1000)

    def get_fps(self) -> float:
        return 1.0 / self._vc.dt


class SimCamera:
    """替代 app.camera.Camera：read 返回合成帧，并借主循环线程驱动导演脚本。"""

    def __init__(self, world: World, director, vc: VirtualClock):
        self.world = world
        self.director = director
        self.vc = vc
        self.index = 0

    def read(self):
        now = self.vc.perf_counter()
        if self.director is not None:
            self.director.tick(now)
        if not self.world.camera_ok:
            return False, None, now
        return True, self.world.render(), now

    def reopen(self) -> bool:
        if self.world.allow_reopen:
            self.world.camera_ok = True
            return True
        return False

    def reopen_async(self) -> None:
        # 仿真重连是瞬时的，直接同步出结果，保持与 Camera 相同的非阻塞接口
        self._reopen_done = self.reopen()

    def poll_reopen(self):
        done = getattr(self, "_reopen_done", None)
        if done is None:
            return False, False
        self._reopen_done = None
        return True, bool(done)

    def release(self):
        pass


class ScriptedHand:
    """替代 HandTracker：指尖/手势来自脚本。视觉模型本身由 sim_books 覆盖。"""

    def __init__(self, world: World):
        self.world = world

    def detect(self, frame):
        if self.world.tip_mm is None or not self.world.camera_ok:
            return None
        tip = finger_tip_cam(self.world.tip_mm)
        return hand_mod.HandResult(
            bbox=(int(tip[0]) - 40, int(tip[1]) - 40, 120, 160),
            tip=(float(tip[0]), float(tip[1])),
            palm=(float(tip[0]) + 35, float(tip[1]) + 55),
            gesture=self.world.gesture or "point",
            source="sim",
        )


class Director:
    """顺序执行"动作 → 等待条件成立 → 记录检查"；全部在主循环线程内跑，无竞态。

    每一步先执行动作（设置物理世界 / 说话 / 注入答案），再轮询等待条件成立
    （或超时判 FAIL），然后才进入下一步。检查不再钉死在固定墙钟瞬间，主循环
    快慢都不会造成"事件还没发生就断言"的误判。答案在 point.hit 之后才注入，
    模拟"能力层收到指认请求后才回答"，避免被 S4a 的 _reset_answer 清掉。
    """

    def __init__(self, app, world: World, quick: bool, vc: VirtualClock):
        self.app = app
        self.world = world
        self.vc = vc
        self.t0 = vc.perf_counter()
        self.checks: list[dict] = []
        self._seen: list[str] = []      # 完整迁移日志（含自迁移）
        self._tr_log: list[dict] = []   # 带 src/dst/时间戳的完整迁移，供报告用
        self._steps: list[dict] = []
        self._i = 0
        self._phase = "action"
        self._step_t0 = 0.0
        self._done = False
        self._wrap_handle()
        self._build(quick)

    def _wrap_handle(self):
        # machine.history 只记 _go 迁移；occlusion.start / camera.lost /
        # explore.confirm 等自迁移只出现在 tick 返回值里。从 _handle_actions
        # 捕获全部迁移理由，检查才能看到这些真实发生过的边沿事件。
        orig = self.app._handle_actions
        seen = self._seen
        tr_log = self._tr_log
        t0 = self.t0

        def handle(transitions, now):
            for tr in transitions:
                seen.append(tr.reason)
                tr_log.append({"t": round(tr.at - t0, 2),
                               "src": tr.src.value, "dst": tr.dst.value,
                               "reason": tr.reason})
            return orig(transitions, now)

        self.app._handle_actions = handle

    def step(self, action=None, name=None, pred=None, ev=None, timeout=6.0):
        self._steps.append({"action": action, "name": name, "pred": pred,
                            "ev": ev or (lambda: ""), "timeout": timeout})

    def say(self, text: str):
        # 走真实 ASR 回调 → 意图分类 → 白名单 → 状态机，不直接调 command
        self.app._on_asr({"res": {"text": text}, "direct": True},
                         self.vc.perf_counter())

    def check(self, name: str, ok: bool, evidence: str = ""):
        self.checks.append({"name": name, "ok": bool(ok), "evidence": evidence})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}  {evidence}")

    def state(self) -> str:
        return self.app.machine.state.value

    def reasons(self) -> list[str]:
        return self._seen

    def has(self, *reasons: str) -> bool:
        return all(r in self._seen for r in reasons)

    def _build(self, quick: bool):
        w = self.world
        app = self.app

        def tip_uv(uv):
            w.tip_mm = uv_to_mm(uv)

        def gesture(g):
            # 探索手势：书推走后 obs.found=False，手检测仍须运行才能切分支
            w.tip_mm = uv_to_mm((0.5, 0.5)) if g is not None else None
            w.gesture = g

        def inject_answer():
            app._on_qa({"answer": "这是小和尚，他在挑水。", "audio_path": None})

        def anchor_name():
            return (app.anchor or {}).get("name")

        def obj_names():
            return [o["name"] for o in app.objects]

        def occluded():
            return bool(app.obs and app.obs.occluded)

        # --- 开机询问 + 手指校准（无麦克风/无投影也要走真实路径） ---
        def skip_gate():
            if app._max_gate == "ask":
                self.say("不要")

        self.step(skip_gate,
                  "开机 Max 询问可语音跳过",
                  lambda: app._max_gate == "done",
                  lambda: f"gate={app._max_gate}", timeout=25)
        self.step(lambda: setattr(w, "tip_mm", uv_to_mm((0.5, 0.5))),
                  "开机手指校准自动启动",
                  lambda: app.finger_calib.active,
                  lambda: f"active={app.finger_calib.active}", timeout=8)
        self.step(None,
                  "手指校准指住十字中心并完成",
                  lambda: (not app.finger_calib.active
                           and app.finger_calib.completed),
                  lambda: (f"active={app.finger_calib.active} "
                           f"completed={app.finger_calib.completed} "
                           f"offset={app.finger_offset_px}"), timeout=10)
        self.step(lambda: setattr(w, "tip_mm", None))

        # --- 阅读闭环 ---
        self.step(lambda: setattr(w, "book_present", True),
                  "S0→S1→S2→S4 发现书并询问是否讲述",
                  lambda: self.has("book.found", "story.offer") and self.state() == "S4",
                  lambda: f"state={self.state()}", timeout=8)
        self.step(lambda: self.say("讲吧"),
                  "同意后讲述并自动结束 S3→S4",
                  lambda: self.has("story.accept", "story.done") and self.state() == "S4",
                  lambda: f"state={self.state()}", timeout=8)
        self.step(lambda: tip_uv((0.27, 0.40)),   # 小和尚 bbox 中心
                  "指物停留 1.2s 命中锚点 S4→S4a→S5",
                  lambda: self.has("point.dwell", "point.hit"),
                  lambda: f"anchor={anchor_name()} state={self.state()}", timeout=8)
        # 答案必须在 point.hit 之后注入：S4a 命中那帧会 _reset_answer 清掉旧答案，
        # 提前注入会被清空，S5 只能空等 8s 超时（旧仿真就栽在这里）。
        self.step(inject_answer,
                  "命中后答问并自动回 S4（S5→S4）",
                  lambda: self.has("answer.done") and self.state() == "S4"
                          and anchor_name() == "小和尚",
                  lambda: f"anchor={anchor_name()} state={self.state()}", timeout=8)
        # 空白处不误答。TOUCH_LOCAL_VLM 默认开启后，空白指点不再产生 point.miss：
        # 主循环把真实触点提交给能力层做局部 VLM（app/main.py 合成 touch_vlm 占位
        # region 后进 S5），能力层未命中会返回“没看清”提示，S5 播完再回 S4。
        # 这里按后端真实未命中响应注入，断言“没编出对象名”且回到 S4；把
        # POINTATLAS_TOUCH_LOCAL_VLM 置 0 时仍按旧的 point.miss 判定。
        blank = {"injected": False, "src": None, "name": None, "answers": 0}

        def blank_tip():
            # 只数本步之后新增的 answer.done：上一条“命中后答问”也用过同一理由
            blank["answers"] = self.reasons().count("answer.done")
            tip_uv((0.05, 0.95))

        def blank_ok() -> bool:
            if C.TOUCH_LOCAL_VLM and not blank["injected"] and self.state() == "S5":
                a = app.anchor or {}
                blank["src"], blank["name"] = a.get("source"), a.get("name")
                app._on_touch({"matched": False,
                               "description": "这里没看清，再指一次试试",
                               "audio_path": None})
                blank["injected"] = True
            if self.state() != "S4":
                return False
            if C.TOUCH_LOCAL_VLM:
                answers = self.reasons().count("answer.done")
                return (blank["injected"] and answers > blank["answers"]
                        and blank["src"] == "touch_vlm" and not blank["name"])
            return self.has("point.miss")

        self.step(blank_tip,   # 书内空白处，距全部锚点 >0.25 页
                  "指空白处不误答并回 S4",
                  blank_ok,
                  lambda: (f"src={blank['src']} name={blank['name']!r} "
                           f"state={self.state()}"), timeout=8)
        self.step(lambda: setattr(w, "tip_mm", None))
        if quick:
            self.step(lambda: setattr(app, "_quit_requested", True))
            self.step(lambda: setattr(self, "_done", True))
            return

        # 真实交互节奏：孩子不会在"指空未命中"后 17 ms 内就翻页。
        # 旧脚本把翻页紧接在 point.miss 之后，此刻提示文字/状态切换的投影
        # 吸收窗必然还开着，逐帧 _remember() 会把新页刷成基准 → 翻页被吞
        # （完整仿真 23/27 的根因，且是已记录的已知限制，见
        # tests/test_page.py::test_known_tradeoff_page_turn_inside_absorb_is_swallowed）。
        # 这里等窗口自然结束，让本项检查真正测"翻页→重新建档"链路，
        # 而不是测"与投影变化同帧翻页"这个边界；name=None 不新增检查项。
        self.step(None, None,
                  lambda: app.page_tracker._absorb_until <= self.vc.perf_counter(),
                  timeout=6)

        # --- 翻页：必须换档案、清旧锚点 ---
        self.step(lambda: setattr(w, "spread", "B"),
                  "翻页→S2 重新建档→自动讲述→S4，锚点已换成新页",
                  lambda: self.has("page.changed", "page.new") and self.state() == "S4"
                          and obj_names() == ["大和尚", "扁担"],
                  lambda: f"objects={obj_names()}", timeout=10)

        # --- 遮挡冻结 ---
        self.step(lambda: setattr(w, "occlude", True),
                  "手压书边判遮挡并冻结页面",
                  lambda: self.has("occlusion.start") and occluded(),
                  lambda: f"occluded={occluded()}", timeout=5)
        self.step(lambda: setattr(w, "occlude", False),
                  None, lambda: self.has("occlusion.end"), timeout=5)

        # --- 相机掉线 → 自动重连 ---
        def drop():
            w.camera_ok = False
            w.allow_reopen = False
        self.step(drop,
                  "相机掉线发 camera.lost 且状态不漂移",
                  lambda: self.has("camera.lost") and self.state() == "S4",
                  lambda: f"state={self.state()}", timeout=5)
        self.step(lambda: setattr(w, "allow_reopen", True),
                  "相机自动重连恢复",
                  lambda: app._camera_ok,
                  lambda: f"camera_ok={app._camera_ok}", timeout=8)

        # --- 书推走：不再主动邀约，等孩子自己说关键词 ---
        self.step(lambda: setattr(w, "book_present", False),
                  "书推走不主动邀约，只给静默关键词卡",
                  lambda: (self.has("explore.keywords")
                           and not self.has("explore.offer")
                           and self.state() == "S4"),
                  lambda: f"state={self.state()}", timeout=5)
        self.step(lambda: self.say("去想象的世界"),
                  "孩子主动说关键词进入 S6",
                  lambda: (self.has("explore.request")
                           and self.state() in ("S6", "S7")),
                  lambda: f"state={self.state()}", timeout=6)
        self.step(None,
                  "探索场景就绪后进入 S7（无视频静态分支即就绪）",
                  lambda: self.state() == "S7",
                  lambda: f"state={self.state()}", timeout=10)
        # 书已推走 obs.found=False：手检测仍须运行，否则探索手势全失效（#13 回归）
        self.step(lambda: gesture("right"),
                  "探索中右滑手势切分支 S7→S8（书不在也检测手）",
                  lambda: self.has("branch.select") and self.state() == "S8",
                  lambda: f"state={self.state()}", timeout=6)
        self.step(lambda: gesture(None),
                  "撤手后分支播放回 S7",
                  lambda: self.state() == "S7",
                  lambda: f"state={self.state()}", timeout=6)
        self.step(lambda: self.say("回到书"),
                  "说回到书→S9",
                  lambda: self.has("voice.explore_exit") and self.state() == "S9",
                  lambda: f"state={self.state()}", timeout=5)
        self.step(lambda: setattr(w, "book_present", True),
                  "书放回 0.5s 后回 S4 不重讲",
                  lambda: self.has("return.done") and self.state() == "S4",
                  lambda: f"state={self.state()}", timeout=5)

        # --- 家长模式 ---
        self.step(lambda: self.say("家长模式"),
                  "家长模式开启", lambda: app.parent_mode, lambda: "", timeout=4)
        self.step(lambda: self.say("为什么小和尚要挑水"),
                  "家长模式下内容问答被限制",
                  lambda: self.state() == "S4" and "家长模式" in app.voice_hint,
                  lambda: f"hint={app.voice_hint!r}", timeout=4)
        self.step(lambda: self.say("退出家长模式"),
                  "家长模式关闭", lambda: not app.parent_mode, lambda: "", timeout=4)

        # --- 拼音卡片 ---
        self.step(lambda: self.say("教我认字"),
                  "认字进入 S10 并生成注音卡",
                  lambda: self.state() == "S10" and app.card_surf is not None,
                  lambda: f"state={self.state()} card={app.card_surf is not None}",
                  timeout=5)

        def tap_first_glyph():
            if not app.card_ann or not app.card_ann.glyphs:
                return
            g = app.card_ann.glyphs[0]
            fk, fx, fy = app._card_fit
            cx = fx + (g.box[0] + g.box[2] / 2.0) * fk
            cy = fy + (g.box[1] + g.box[3] / 2.0) * fk
            # 卡片坐标是投影幅面像素；/3.2 得到纸面毫米，假手才能指到同一格。
            w.tip_mm = np.array([cx / C.PX_PER_M * 1000.0,
                                 cy / C.PX_PER_M * 1000.0])
            w.gesture = "point"

        def inject_explain():
            ch = app._dict_char
            if ch:
                app._on_explain((ch, f"{ch}是这一页里的一个字。"))

        self.step(tap_first_glyph,
                  "识字卡点字命中并朗读",
                  lambda: bool(app.card_hit) and app.card_hit[0] == app._dict_char,
                  lambda: (f"char={app._dict_char!r} "
                           f"hit={app.card_hit[0] if app.card_hit else None!r}"),
                  timeout=5)
        self.step(inject_explain,
                  "点字解释回填当前字",
                  lambda: bool(app._char_expl.get(app._dict_char)),
                  lambda: f"explain={app._char_expl.get(app._dict_char)!r}",
                  timeout=4)
        self.step(lambda: setattr(w, "tip_mm", None))
        self.step(lambda: self.say("回去"),
                  "退出卡片回 S4", lambda: self.state() == "S4",
                  lambda: f"state={self.state()}", timeout=5)
        self.step(lambda: setattr(app, "_quit_requested", True))
        self.step(lambda: setattr(self, "_done", True))

    def tick(self, now: float):
        if self._done:
            return
        while self._i < len(self._steps):
            step = self._steps[self._i]
            if self._phase == "action":
                if step["action"] is not None:
                    step["action"]()
                self._step_t0 = now
                if step["pred"] is None:      # 纯动作步：执行完立即推进
                    self._i += 1
                    continue
                self._phase = "wait"
            try:
                ok = bool(step["pred"]())
            except Exception:
                ok = False
            if ok or now - self._step_t0 > step["timeout"]:
                if step["name"]:
                    self.check(step["name"], ok, step["ev"]())
                self._i += 1
                self._phase = "action"
                continue
            break                              # 条件未成立且未超时：下一帧再轮询
        if now - self.t0 > 150 and not self._done:   # 兜底：任何卡死都不让仿真挂住
            self.app._quit_requested = True
            self._done = True


def geometry_selftest(cal) -> list[dict]:
    """标定与视差补偿的数值自检（仿真的几何前提）。"""
    out = []
    axis = cal.camera_to_mm([[C.CAM_W / 2, C.CAM_H / 2]])[0]
    err = float(np.linalg.norm(axis - AXIS_MM))
    out.append({"name": "光轴落点与设计一致", "ok": err < 0.5,
                "evidence": f"axis={axis.round(2)} 期望{AXIS_MM} 误差{err:.3f}mm"})
    worst = 0.0
    for uv in [(0.1, 0.1), (0.5, 0.5), (0.9, 0.9), (0.27, 0.4)]:
        p = uv_to_mm(uv)
        tip = finger_tip_cam(p)
        back = cal.finger_to_mm([tip])[0]
        worst = max(worst, float(np.linalg.norm(back - p)))
    out.append({"name": "指尖视差补偿往返误差 <0.5mm", "ok": worst < 0.5,
                "evidence": f"worst={worst:.3f}mm"})
    out.append({"name": "标定残差合格", "ok": cal.ok(),
                "evidence": f"residual={cal.residual_mm:.3f}mm"})
    bq = mm2cam(BOOK_MM)
    in_frame = bool(np.all(bq[:, 0] >= 0) and np.all(bq[:, 0] < C.CAM_W)
                    and np.all(bq[:, 1] >= 0) and np.all(bq[:, 1] < C.CAM_H))
    out.append({"name": "书四角落在相机画面内", "ok": in_frame,
                "evidence": f"quad={bq.round(0).tolist()}"})
    for c in out:
        print(f"[{'PASS' if c['ok'] else 'FAIL'}] 几何·{c['name']}  {c['evidence']}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="合成相机主循环仿真")
    ap.add_argument("--quick", action="store_true", help="只跑阅读闭环")
    args = ap.parse_args(argv)

    cal = build_calib()
    geo = geometry_selftest(cal)

    # 无头验收不得污染真机状态：手指校准/生词本/字解释/卡片缓存全部落仿真目录。
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "cache").mkdir(exist_ok=True)
    tutorial_mod.FINGER_PATH = OUT_DIR / "finger_calib.json"
    vocab.VOCAB_PATH = OUT_DIR / "vocab.json"
    char_dict.PATH = OUT_DIR / "char_dict.json"
    char_dict._CACHE = None
    main_mod.CACHE = OUT_DIR / "cache"

    world = World()
    director_holder = {}

    # 确定性虚拟时钟：在构造 App 之前接管 main/state 两个模块的 time 引用，
    # 使 StateMachine() 等初始化期捕获的也是虚拟 now，避免与真实墙钟产生负差。
    vc = VirtualClock()
    real_time = time
    main_mod.time = _TimeShim(vc, real_time)
    state_mod.time = _TimeShim(vc, real_time)

    # 无头显示：不碰真实显示器/分辨率/DPI 设置
    def headless_display(index, fill=(0, 0, 0)):
        pygame.display.init()
        pygame.font.init()
        screen = pygame.display.set_mode((C.OUT_W, C.OUT_H))
        screen.fill(fill)
        return screen, (C.OUT_W, C.OUT_H)

    display_mod.open_on_monitor = headless_display
    camera_mod.Camera = lambda prefer=1: SimCamera(
        world, director_holder.get("d"), vc)

    app_args = argparse.Namespace(
        display=0, camera=0, calib=str(OUT_DIR / "calib.json"),
        backend="off", dry_run=False, no_audio=True, ptt=False,
        voice_mode="ptt", wake_word=None, explore_video=False,
        no_lesson=False, debug=False)
    app = main_mod.App(app_args)
    app.clock = _FrameClock(vc)
    app.hand_tracker = ScriptedHand(world)

    # 按子系统统计主循环捕获的异常：把"渲染层 bug"与"逻辑链路错误"分开，
    # 否则一个 render 异常每帧 +1 会淹没真正的状态机/感知问题。
    err_cats: dict[str, int] = {}
    err_first: dict[str, str] = {}
    orig_loop_error = app._loop_error

    def tally_loop_error(where, exc, now):
        err_cats[where] = err_cats.get(where, 0) + 1
        err_first.setdefault(where, repr(exc))
        orig_loop_error(where, exc, now)

    app._loop_error = tally_loop_error

    # backend off 时 _fallback_page 给空档案；仿真注入"能力层应返回的"页档案。
    # 2026-11-15：E01 修复后 `_fallback_page` 不再上报就绪（真实空页不得进讲述），
    # 但这里注入的是**完整页档案**，必须显式上报 page_ready 边沿，否则状态机
    # 永远停在 S1/S2 等档案、仿真主循环不退出。两条路径语义不同，勿混为一谈。
    orig_fallback = app._fallback_page

    def fallback_with_profile():
        orig_fallback()
        is_a = world.spread == "A"
        app.objects = [dict(o) for o in (ANCHORS_A if is_a else ANCHORS_B)]
        app.story = STORY_A if is_a else STORY_B
        app.page_id = f"sim_{world.spread}"
        app._page_ready_once = True

    app._fallback_page = fallback_with_profile

    director = Director(app, world, args.quick, vc)
    director_holder["d"] = director
    app.camera.director = director
    print(f"[sim] 开始主循环仿真（{'quick' if args.quick else 'full'}），"
          f"素材 {SPREAD_A.name} / {SPREAD_B.name}")
    try:
        rc = app.run()
    finally:
        main_mod.time = real_time
        state_mod.time = real_time

    hist = director._tr_log
    loop_errs = getattr(app, "_loop_err_n", 0)
    render_errs = sum(v for k, v in err_cats.items()
                      if k in ("render", "calib_draw", "drift_draw"))
    logic_errs = loop_errs - render_errs
    director.check("逻辑链路无异常（相机/感知/状态机）", logic_errs == 0,
                   f"logic={logic_errs} cats={err_cats}")
    director.check("渲染层无异常", render_errs == 0,
                   f"render={render_errs}（S0/S3/S5 的 Renderer.s 两参调用 bug）")
    checks = geo + director.checks
    n_fail = sum(1 for c in checks if not c["ok"])
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {"when": time.strftime("%Y%m%d_%H%M%S"),
              "mode": "quick" if args.quick else "full",
              "checks": checks, "transitions": hist,
              "loop_errors": loop_errs, "error_categories": err_cats,
              "error_first": err_first,
              "fail": n_fail}
    for where, msg in err_first.items():
        print(f"[err] {where}: {msg}")
    path = REPORT_DIR / f"sim_camera_{report['when']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    print(f"=== 汇总：{len(checks) - n_fail}/{len(checks)} PASS，"
          f"迁移 {len(hist)} 次，报告 {path} ===")
    return 1 if n_fail else (0 if rc == 0 else rc)


if __name__ == "__main__":
    raise SystemExit(main())