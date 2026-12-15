"""投影端主循环：采集 → 判定 → 状态机 → 渲染 → HDMI。

用法：
    # 离线自检，不碰相机/显示器/后端
    python -m app.main --dry-run

    # 实机：投到第 2 块屏（索引 1），用默认相机
    python -m app.main --display 1 --camera 1 --debug

    # 没有标定文件时只渲染光效，不做指尖定位
    python -m app.main --display 1 --calib calib.json

设计取舍：
  - 能力层优先走 HTTP（127.0.0.1:8000）；服务没起时自动 direct 导入
    backend.scheduler，省去单独开进程，仍保持单解释器（README §4）。
  - 渲染只叠加发光图元（BLEND_RGB_ADD），不覆盖书页印刷内容。
  - 所有阈值来自 app/config.py；本文件不新增物理常量。
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import dataclasses
import json
import math
import os
import queue
import re
from concurrent.futures import ThreadPoolExecutor
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pygame

from . import calib as calib_mod
from . import calib_auto
from . import char_anim
from . import config as C
from . import display, explore, glow, hand, intent as intent_mod
from . import lesson as lesson_mod
from . import page, particles, read_along, state, voice
from . import sfx as sfx_mod
# B1 根治：真机判定与离线评测共用同一份实现（原 usable_* 定义已搬到 touch_pick）
from .touch_pick import (pick_object_near,                       # noqa: F401
                         usable_object_name, usable_object_desc)  # noqa: F401
from . import tutorial as tutorial_mod
from . import music as music_mod
from ._console import harden_stdio
from .proc_guard import kill_stale_siblings

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"

# usable_object_name / usable_object_desc 已搬到 app/touch_pick.py，
# 上方 import 保持名字可从 app.main 访问（外部测试与门面兼容）。
# re 仍在本文件别处使用（见文本清洗），故保留 import。

# ============================================================
# 已拆分模块的门面再导出（2026-11-14 拆分）：
# 实现已搬到独立模块，名字仍可从 app.main import，
# 外部调用与测试的 main_mod.Renderer / main_mod.App /
# main_mod.BackendClient / main_mod.CalibWizard 等路径不变。
# ============================================================
from .backend_client import (BackendClient, VideoPlayer,  # noqa: F401
                             fit_letterbox, _jsonable)
from .calib_ui import CalibWizard, DriftMonitor  # noqa: F401
from .canvas import _canvas_surface, _dots_canvas  # noqa: F401
from .renderer import Renderer  # noqa: F401


def _ptt_overlaps(intervals, cap) -> bool:
    """F11：这句录音是否与刚结束的 PTT 时间段重叠。

    PTT 松开并完成 ASR 后，常开 VAD 才把同一段话切出来时，active 与
    pending 都已清零，旧逻辑会再识别一次。用 Captured 的起止（同一
    perf_counter 时钟）与有界 PTT 区间做重叠判断，覆盖“延后送达”。
    """
    return any(cap.start < end and cap.end > start
               for start, end in intervals)


def story_glow(app, now: float | None = None) -> None:
    """新页就绪时自动点亮第一个能定位到的角色（讲述态"活起来"）。

    零 LLM、零 TTS、零额外延迟：只在页档案到达时做一次名字关联。讲的是
    旁白音色，所以不动口型，只呼吸/眨眼——孩子看到的是"角色在听故事"，
    而不是"角色在抢话"。

    刻意做成模块级函数而不是方法：`_on_page` / `_apply_profile` 里调用它，
    这两个方法会被用 SimpleNamespace 冒充 App 的测试直接调用，方法绑定
    会抛 AttributeError。函数内所有属性访问都用 getattr 兜底，任何对象
    都能安全调用（开关默认关时第一行就返回，一次属性访问都不做）。
    """
    if not (C.CHARACTER_ALIVE and C.CHARACTER_ANIM
            and C.CHARACTER_STORY_GLOW):
        return
    lookup = getattr(app, "_char_object", None)
    if not callable(lookup):
        return
    box_of = getattr(app, "_bbox_tuple", None)
    if not callable(box_of):
        return
    t = time.perf_counter() if now is None else now
    skipped = []
    for item in getattr(app, "characters", None) or []:
        name = str(item.get("name") if isinstance(item, dict)
                   else item or "").strip()
        if not name:
            continue
        box = box_of(lookup(name))
        if box is None:
            skipped.append(name)
            continue
        app.char_anim = char_anim.CharState(
            name=name, bbox=box, entered_at=t, speaking=False)
        app._char_live_t = t
        print(f"[char] 讲述态点亮 {name}")
        return
    # 有角色但一个都定位不到（VLM 没给 bbox）——这是当前真机的常态，
    # 打出来是为了下次看日志时不必猜"到底是没角色还是没坐标"。
    if skipped:
        print(f"[char] 本页有角色但无 bbox，暂不点亮：{'、'.join(skipped)}")


# ============================================================
# 主应用
# ============================================================

class App:
    def __init__(self, args):
        self.args = args
        self.calib: calib_mod.Calibration | None = None
        self.camera = None
        self.hand_tracker = hand.create_tracker()
        self.page_tracker = page.PageTracker()
        self._page_diag_fp = None
        self._page_diag_dir = None
        self._page_diag_last_img = 0.0
        if os.getenv("POINTATLAS_PAGE_DIAG") == "1":
            diag_dir = Path("data/diag/page_diag")
            diag_dir.mkdir(parents=True, exist_ok=True)
            self._page_diag_dir = diag_dir
            self._page_diag_fp = open(diag_dir / "trace.jsonl", "a",
                                      encoding="utf-8")
        self.dwell = hand.DwellTracker()
        self.pinch = hand.PinchTapDetector()
        self._pinch_pressed = False
        self.gesture_hold = hand.GestureHold()
        # One Euro 指尖滤波（config.TIP_FILTER=0 时旁路，见 hand.OneEuroFilter2D）
        self.tip_filter = hand.OneEuroFilter2D()
        self.backend = BackendClient(args.backend)
        self.machine = state.StateMachine()
        self._greet_rot = state.PromptRotator()
        self.video = VideoPlayer()

        # 探索分支内容（S7 指左/指右 → 切分支；握拳 → 退一级）
        self.branches = explore.build_tree()
        self.branch = self.branches.root
        self._gesture_prev: str | None = None
        # 现场一键标定与运行时漂移自检
        self.calib_wizard = CalibWizard(args.calib or None)
        self.drift = DriftMonitor()
        self.calib_drift_mm: float | None = None

        self.obs: page.BookObservation | None = None
        self._camera_ok = True          # 相机本帧是否读到有效帧（丢失时冻结书页计时）
        self.last_tip: tuple[float, float] | None = None
        self.last_hand_t = 0.0
        self._last_hand_bbox: tuple[int, int, int, int] | None = None
        self.fps = 0.0
        self._fps_t = time.perf_counter()

        self.page_id: str | None = None
        # 当前页完整档案（网页端跟随投影端时直接复用，避免网页再识别一遍）。
        self.page_content: dict = {}
        self.objects: list[dict] = []
        self.story: str = ""
        # 页面原文（"读这一页"与拼音卡片只用它，不用 LLM 编的故事）
        self.page_text: str = ""
        self.open_question: str = ""   # 读后开放小问题，讲述结束后轻声问一句
        self._tts_speed: float = 1.0   # 语速偏好（"慢一点/快一点"），同步到能力层
        self.anchor: dict | None = None
        self.anchor_uv: tuple[float, float] | None = None
        # 页档案里的角色（[{name,desc}]）+ 当前活化中的角色状态（char_anim）。
        # characters 没有 bbox：动画定位必须经 objects 同名关联，见 _activate_char。
        self.characters: list[dict] = []
        self.char_anim: char_anim.CharState | None = None
        self._char_burst_key = None
        self._char_absorb_key = None
        self._char_live_t = 0.0
        # 指读高亮：文字行 + 时间轴。**必须在 __init__ 里就有**——主循环第一帧
        # 就会读它们，而 _on_page 要等页档案回来才执行。漏初始化会让每帧抛
        # AttributeError（实测一秒钟 25 次，主循环靠 _loop_error 兜着才没崩）。
        self.spans: list[dict] = []
        self._cue_list: list[dict] = []
        self._cue_s = 0.0
        self._cue_cur: dict | None = None
        self._cue_tick = 0.0
        # 家长语音批注：本地 wav 路径 + 讲述播放列表的游标。
        # 同 _cue_* 一样必须在 __init__ 就有——S3 第一帧就会读它们。
        self.annotation_audio: str | None = None
        self._story_i = 0
        # 页内剧本（邀约节拍）：讲述结束后决定"何时开口问一句"。
        # 同 _cue_* 一样必须在这里就有——主循环第一帧就会读它。
        self.lesson = None
        self.story_audio: str | None = None
        self.answer_audio: str | None = None
        self.answer_text: str = ""
        # 回答分段续播：后端给的预先生成路径清单，播完一段接下一段。
        self.answer_segments: list[str] = []
        self._seg_i = 0
        self._seg_wait_t: float | None = None
        self._answer_received = False   # 问答结果已到（可能没有 TTS）
        self._answer_hint_shown = False  # 无 TTS 时答案文字已经上屏（只上次）
        self._story_started = False
        self._story_no_audio_t: float | None = None
        self._answer_started = False
        self._answer_no_audio_t: float | None = None
        self._page_pending = False
        self._prev_page_id: str | None = None
        # 页世代：每次物理换页 +1。异步任务提交时记下世代，回来时若已换页就作废，
        # 避免把上一页的答案/视频配到新页上。只有一个地方递增：_note_page_change()。
        self._page_epoch = 0
        # 页面请求生命周期（R02）：物理页版本与"某个请求是否在跑"分开。
        # 同时只允许一个在途请求，另外最多保留一个最新待处理快照（覆盖 B→C→D）。
        self._page_inflight = False
        self._page_next: tuple[str, int] | None = None
        self._page_last_snapshot: str | None = None
        self._page_snapshot_version = -1
        self._pending_question: tuple[Path, float] | None = None
        self._voice_question_pending = False
        self._last_asr_text = ""
        self._last_point_uv: tuple[float, float] | None = None
        self._last_point_t = 0.0
        self._last_pick_d: float | None = None
        # 停留兑现瞬间的页坐标：手抬走后 S4A 仍能用它命中，不再误判 miss
        self._dwell_uv: tuple[float, float] | None = None
        self._dwell_t = 0.0
        # 左上角“清晰度/把握”提示：渲染层直接读，空串时不画
        self.low_conf_text = ""
        self._page_ready_once = False
        self._page_same_once = False
        # B02：新会话只接受本会话内观测到的稳定帧；旧 tracker 图不能复用。
        self._session_t0 = 0.0
        self._last_frame_t = 0.0
        # C12/O07：手检测用显式采样时钟，不用 int(now*30)%3（帧率/相位变化会饥饿）。
        self._hand_next_t = 0.0
        # 页检测采样时钟：1080p 的肤色/轮廓/ECC 每帧跑要几十 ms，降到 8 Hz；
        # 翻页判定本身有 500 ms 稳定窗，125 ms 的采样间隔不会漏真实翻页。
        self._page_track_next_t = 0.0
        # 8 Hz 采样后 obs 会连续多帧不变；page_changed 在状态机里是单帧边沿，
        # 只允许真正采样到的那一帧透出，避免 S4↔S2 反复触发。
        self._page_changed_edge = True
        # 后台任务队列设上限，避免 drain 长时间滞后时内存无限增长（§12.2 无 maxsize）。
        self._results: queue.Queue = queue.Queue(maxsize=512)
        # 短句 TTS 的“最新一条”序号：后台 TTS 返回顺序不定，旧请求晚到
        # 不能盖掉新提示；只播最新一条，旧音频直接丢弃。
        self._say_epoch = 0
        # 在途短句 TTS 计数：S5 等本地一句话回答时必须等它生成/播完，
        # 否则 800 ms 反馈超时会把人话从中间掐断（只听到“这是”）。
        self._say_inflight = 0
        # 点字朗读：读三遍 + 一句解释。解释来自本地字典（后端 data/char_dict.json），
        # 未命中时后台生成并落盘；按序排队，等上一句真正播完再念，不互相盖掉。
        self._char_expl: dict[str, str] = {}
        self._say_queue: list[tuple[str, float]] = []
        self._say_wait_t: float | None = None
        self._dict_char = ""
        # 正在后台生成解释的字：同一个字连点时不重复发 LLM（生成慢且结果不一致）
        self._dict_pending: set[str] = set()
        # 后台任务线程池：限制并发线程数（默认每个 _submit 都起一个 daemon 线程，
        # 高负载下线程数无上限，§12.2）。线程数封顶 8，超额任务在池内排队。
        self._job_pool = ThreadPoolExecutor(
            max_workers=8, thread_name_prefix="job")
        self._ptt: voice.Recorder | None = None
        # 「Recorder 对象存在」≠「正在录音」：Stop 后对象保留复用，但
        # active 必须归零，否则常开监听会永远丢弃后续录音（R08）。
        self._ptt_active = False
        # F11：PTT 录音区间（perf_counter），用于丢弃常开 VAD 在 PTT 结束后
        # 才送达的**同一段话**；有界保留，避免长时间运行无限增长。
        self._ptt_intervals: list[tuple[float, float]] = []
        self._ptt_t0: float | None = None
        self._ptt_voice_once = False

        # 语音识别状态树：识别文本 → 意图 → 状态机动作
        self.voice_mode = getattr(args, "voice_mode", "ptt")
        wake_arg = getattr(args, "wake_word", None)
        self.wake_words = tuple(
            w.strip() for w in (wake_arg or "").split(",") if w.strip()
        ) or C.VOICE_WAKE_WORDS
        self.listener: voice.AlwaysOnListener | None = None
        self.music = music_mod.Music(track_path=CACHE / "music_ambient.wav")
        self._asr_pending = False
        # 每次提交识别递增；超时/新提交后旧结果按序号丢弃，防止乱序执行。
        self._asr_seq = 0
        self._unclear_streak = 0   # 连续"没听清"次数，驱动递进引导文案
        self.awake_until = 0.0
        # C08：同一次录音的 ASR 文本 + 令牌，问答时复用，不再上传同一音频。
        self._asr_reuse: tuple[str, str, str] | None = None
        self.parent_gate = intent_mod.ParentGate()
        self._parent_muted = False
        self.parent_mode = False       # 家长模式：限制内容问答，口令切换
        self._quit_requested = False
        self.voice_hint = ""
        self.voice_hint_t = 0.0
        # 字幕最短可见截止（perf_counter）。短句 TTS 的音频长度常常超过
        # VOICE_HINT_MS：只按固定 4 s 计时会在话还没说完时就把字幕擦掉。
        # 音频真正开始播放时按它的时长把截止时刻往后推（见 _hint_follow_audio）。
        self.voice_hint_until = 0.0
        # 书推走时只显示不发声的玩法关键词卡；不进入 voice_hint，避免字幕/TTS。
        self.keyword_card_t = 0.0
        self.keyword_card_text = ""
        # 一次"放书→阅读"的会话标识：每次 S0→S1（book.found）重建，随页请求
        # 一起发给能力层。能力层据此隔离本书记忆，避免把上一本书（或上一轮
        # 误识别）的角色/前情带进这一页（现场："讲吧"讲出小红帽/兔子）。
        self.book_session = ""
        self.page_hint: tuple[str, float, str] | None = None
        self.onboard_t = time.perf_counter()
        self.page_store = page.PageStore()
        self._audio_last_t = 0.0        # 最近一次 TTS 仍在播放的时刻（回声保护）
        self._page_retry_t = 0.0
        self._warned_no_diff = False
        self._cam_fail_n = 0
        self._cam_retry_t = 0.0
        self._loop_err_n = 0
        self._loop_err_t = 0.0
        self._last_state = state.State.S0
        # 网页端跟随：只在状态/页发生变化时上报，避免每帧打 HTTP。
        self._live_last: tuple | None = None
        self._live_last_t = 0.0
        self._live_try_t = 0.0
        self._lesson_on = False        # C 键：要认字（S4 → S10）
        self._explore_ready = False    # 探索场景就绪：静态分支立即 / 视频加载后
        self._in_card = False
        self.card_surf = None          # 拼音教学卡片（已缩放到投影安全区）
        self.card_shown_t: float | None = None   # 诊断：最近一次开卡时刻
        self.card_hidden_t: float | None = None  # 诊断：最近一次收卡时刻
        self._card_fit = (1.0, 0.0, 0.0)  # (缩放 k, 画布偏移 x, y)：命中框换算用
        self.card_ann = None           # Annotation：S10 指尖点字命中用
        self.card_hit = None           # (char, box, t) 最近读到的字，用于高亮
        # 识字卡分页：一页放不下时拆多页，左右按钮/语音翻页
        self._card_pages = None        # [[token,...], ...] 每页的字符 token
        self._card_metrics = None      # 各页共用的格子度量（字号/列宽一致）
        self._card_page_cache = None   # 页 index → (Annotation, Surface)
        self._card_page_size = None
        self.card_page_count = 1       # 渲染层读：>1 才画左右翻页按钮
        self.card_page_index = 0
        self.dwell_fired = False       # 本帧指尖停留是否刚触发
        self._card_tap_edge = False    # 本帧捏合/轻点（S10 卡片点字用）
        self._card_focus = None        # (格子 key, 进入时刻, 是否已读)：卡片快速点字
        self._card_pos_px = None       # 卡片专用光标：任意手势的食指尖（投影逻辑坐标）
        self._card_pos_t = 0.0
        # 护眼休息：连续阅读计时起点（None=未在读书）与最近一次柔光提醒时刻
        self._read_since: float | None = None
        self._eye_rest_flash: float | None = None

        # 指物进度环（0~1）与它的画布位置，S4/S4A 渲染用
        self.dwell_progress = 0.0
        self.dwell_pos_px: tuple[float, float] | None = None
        self.last_pos_mm: tuple[float, float] | None = None   # 最近一帧检测到的指尖
        # 过渡态：等待（异步请求挂起）、遮挡、失败
        self.pending_since: float | None = None
        self.occlude_since: float | None = None
        self._occ_run = 0              # 连续遮挡帧数（抖动去抖）
        self._occ_clear = 0            # 连续未遮挡帧数（退出去抖）
        self.fail_t: float | None = None
        self._inflight = 0             # 未完成的后台任务数，用于判定"等待中"

        # 显示器
        self.screen, self.size = display.open_on_monitor(args.display)
        ox, oy, fw, fh = display.fit_frame(self.size, (C.OUT_W, C.OUT_H))
        self.origin = (ox, oy, fw, fh)
        self.scale = fw / C.OUT_W
        self.renderer = Renderer(self.screen, self.size, self.origin,
                                 self.scale, args.debug)
        self._boot_t0 = time.perf_counter()
        # 开机 Max 试用模式询问：ask=等待回答；done=已决定。
        # 回答方式：手指停在屏幕按钮 / 说“要/不要” / 键盘 Y/N；超时按跳过。
        self._max_gate = "ask" if C.MAX_TRIAL_ASK else "done"
        self._max_gate_t0: float | None = None
        self._max_gate_left = C.MAX_TRIAL_ASK_S
        # 提问 TTS 播完前先记下的选择（None=还没回答）
        self._max_gate_pending: bool | None = None
        # 开机第一句（开启语/欢迎词）还没说完：期间不推进状态机，否则 S0
        # 一发现书就说“把书放好…”，会把刚开口的欢迎整句顶掉。
        self._boot_quiet = False
        self.sfx = sfx_mod.SoundBoard(enabled=(not args.no_audio))
        self.sfx.preload()
        self.tutorial = tutorial_mod.Tutorial()
        self.finger_calib = tutorial_mod.FingerCalibration()
        self.finger_offset_px = tutorial_mod.load_finger_offset()
        self._finger_calib_start_at = None
        pygame.display.set_caption("指间万象 PointAtlas · 知乎黑客松 S3")

        # 标定
        path = Path(args.calib) if args.calib else calib_mod.DEFAULT_PATH
        self.calib = calib_mod.Calibration.load(path)
        if self.calib is None:
            print("[calib] 未找到标定文件：只投光效，不做指尖定位"
                  "（按 K 可现场自动标定）")
        elif not self.calib.ok():
            print(f"[calib] ⚠️ 残差 {self.calib.residual_mm:.1f} mm 超限，建议重标"
                  "（按 K 现场自动标定）")
        # 用标定把书页搜索限制在书页画布区域，避免宽视野下把灰垫板/桌面当书
        self.page_tracker.set_roi_from_calib(self.calib)
        # 漂移自检从现在开始计时
        self.drift.schedule(time.perf_counter())

        # 相机
        from .camera import Camera
        self.camera = Camera(prefer=args.camera)
        print(f"[main] 相机 index={self.camera.index}，"
              f"显示器 {args.display} {self.size}，scale={self.scale:.3f}")

        if not self.page_tracker.enabled and not self._warned_no_diff:
            self._warned_no_diff = True
            print("[page] 翻页检测已关闭：PAGE_DIFF_ADAPTIVE=False 且未设固定阈值")

        self.chime = self._make_chime()
        pygame.mouse.set_visible(False)
        self.clock = pygame.time.Clock()

        # 常开/唤醒模式：进来就把麦克风挂上；失败自动退回按键说话
        if self.voice_mode in ("wake", "always"):
            if self.args.no_audio:
                print("[voice] --no-audio 下忽略常开/唤醒模式，改用空格键")
                self.voice_mode = "ptt"
            else:
                self._start_listener()

    def _start_listener(self):
        CACHE.mkdir(parents=True, exist_ok=True)
        self.listener = voice.AlwaysOnListener(out_dir=CACHE)
        if not self.listener.available:
            print("[voice] 未安装 sounddevice，常开模式不可用，退回空格键说话")
            self.voice_mode = "ptt"
            self.listener = None
            return
        try:
            self.listener.start()
            mode = "唤醒词" if self.voice_mode == "wake" else "常开 VAD"
            wake = "、".join(self.wake_words) if self.voice_mode == "wake" else "—"
            print(f"[voice] {mode}已启动（唤醒词 {wake}）")
        except Exception as exc:
            print(f"[voice] 常开麦克风启动失败：{exc}，退回空格键说话")
            # B05：失败的生命周期必须完整释放，不能把半启动的 listener 丢掉。
            try:
                self.listener.stop()
            except Exception as stop_exc:
                print(f"[voice] 清理失败 listener 异常：{stop_exc}")
            self.listener = None
            self.voice_mode = "ptt"

    # --- 小工具 ---
    def _make_chime(self) -> Path | None:
        if self.args.no_audio:
            return None
        try:
            sr = C.PLAYBACK_SR
            n = int(sr * 0.04)
            t = np.arange(n) / sr
            fade = np.linspace(1, 0, n, dtype=np.float32)
            data = (0.06 * np.sin(2 * np.pi * 880 * t) * fade).astype(np.float32)
            path = CACHE / "chime.wav"
            voice.write_audio(path, data, sr)
            return path
        except Exception:
            return None

    def book_corners_frame(self, quad):
        """书四角 → 幅面像素；无标定时用额定书框四角。"""
        if quad is not None and self.calib is not None:
            return [tuple(p) for p in self.calib.camera_to_frame(quad)]
        bx, by, bw, bh = self.renderer.book_rect()
        return [(bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh)]

    def _submit(self, kind: str, fn, *a, track: bool = True):
        """后台任务。track=False 的小任务（ASR/短句）不触发"等待中"光效。"""
        if track:
            self._inflight += 1
            if self.pending_since is None:
                self.pending_since = time.perf_counter()
        # 端到端埋点起点：提交那一刻。按 kind 分开记，问答/指物互不干扰。
        t_submit = getattr(self, "_t_submit", None)
        if t_submit is None:
            t_submit = {}
            self._t_submit = t_submit
        t_submit[kind] = time.perf_counter()
        epoch = self._page_epoch

        def task():
            try:
                self._results.put((kind, fn(*a), epoch))
            except Exception as exc:
                self._results.put((kind, exc, epoch))
            finally:
                if track:
                    self._inflight -= 1
        # 经线程池提交：并发线程数封顶 8，超额排队（§12.2 无并发上限）。
        self._job_pool.submit(task)

    def _mark_response(self, kind: str, now: float) -> None:
        """结果到达：算"提交 → 拿到答案"的耗时并上报（第二段见首声）。"""
        t_submit = getattr(self, "_t_submit", None) or {}
        t0 = t_submit.pop(kind, None)
        if t0 is None:
            return
        ms = max(0.0, (now - t0) * 1000.0)
        resp = getattr(self, "_t_resp", None)
        if resp is None:
            resp = {}
            self._t_resp = resp
        resp[kind] = t0                       # 留给首声算"提交→出声"
        try:
            self.backend.telemetry("response", ms, turn_id=kind)
        except Exception:                     # noqa: BLE001
            pass
        print(f"[lat] {kind} 结果到达 {ms:.0f} ms")

    def _mark_first_audio(self, kind: str, now: float) -> None:
        """首次出声：算"提交 → 孩子听到第一个字"的端到端耗时。

        这才是孩子感知的延迟。后端返回的 timing 只是它那一段，播放启动、
        分段取首段、音频落盘都在这之后，之前完全没被测量。
        """
        resp = getattr(self, "_t_resp", None) or {}
        t0 = resp.pop(kind, None)
        if t0 is None:
            return
        ms = max(0.0, (now - t0) * 1000.0)
        try:
            self.backend.telemetry("first_audio", ms, turn_id=kind)
        except Exception:                     # noqa: BLE001
            pass
        print(f"[lat] {kind} 首声 {ms:.0f} ms（端到端）")

    def _drain_results(self, now):
        while True:
            try:
                kind, payload, epoch = self._results.get_nowait()
            except queue.Empty:
                if self._inflight <= 0:
                    self.pending_since = None
                return
            # 端到端耗时埋点（第一段）：提交 → 结果到达。这一步之前完全没被
            # 测量过——后端只知道自己那段的 timing，孩子实际等多久没人知道。
            self._mark_response(kind, now)
            # 换页后旧页的异步结果作废：答案/视频/页档案都不能配到新页上。
            # say/asr 不绑页世代（短句反馈与识别照常处理）。
            # R02：过期页结果也必须释放执行槽并派发最新待处理快照；不能
            # 因 continue 把 _page_inflight 永远留在 true。
            if kind == "page" and epoch != self._page_epoch:
                self._page_inflight = False
                self._dispatch_pending_page()
                continue
            if kind in ("touch", "qa", "scene") and epoch != self._page_epoch:
                continue
            if isinstance(payload, Exception):
                if kind == "say":
                    self._say_inflight = max(0, self._say_inflight - 1)
                print(f"[job:{kind}] 失败：{payload}")
                self.fail_t = now
                if kind == "page":
                    # 不能卡在 S1：用空档案继续，下一帧仍可按 page.reload 重试
                    self._page_inflight = False
                    self._fallback_page()
                    self._dispatch_pending_page()
                if kind == "qa":
                    self._set_answer(None)
                if kind == "asr":
                    self._asr_pending = False
                    self._voice_hint(self._unclear_line())
                if kind == "chat":
                    self._voice_hint("我这会儿有点走神，你再说一次好吗")
                if kind == "recall":
                    self._voice_hint("刚才的故事我都记着呢，翻一页我就接着讲")
                if kind == "scene":
                    # 视频生成异常：回落静态分支，探索仍能继续而不是卡死 S6
                    self._explore_ready = True
                continue
            if kind == "page":
                self._page_inflight = False
                if payload is None:
                    self._fallback_page()
                else:
                    self._on_page(payload)
                self._dispatch_pending_page()
            elif kind == "touch":
                if payload is None:
                    self._set_answer(None)   # off/能力层无结果：让 S5 走等待超时
                else:
                    self._on_touch(payload)
            elif kind == "qa":
                if payload is None:
                    self._set_answer(None)
                else:
                    self._on_qa(payload)
            elif kind == "co_read":
                # 页内剧本的"邀约"：播一句 CROWD 提问（不进入 S5，不占用回答声道）
                self._on_co_read(payload or {})
            elif kind == "asr":
                self._on_asr(payload, now)
            elif kind == "say":
                self._say_inflight = max(0, self._say_inflight - 1)
                if isinstance(payload, tuple) and len(payload) == 2:
                    say_epoch, audio_path = payload
                    if say_epoch != self._say_epoch:
                        # 旧提示晚到：丢弃音频，绝不盖住新提示
                        self._drop_audio(audio_path)
                        continue
                    payload = audio_path
                if payload and not self.args.no_audio and not self._parent_muted:
                    if voice.play_short(payload):
                        self._hint_follow_audio(payload, now)
            elif kind == "chat":
                # 陪伴闲聊：不进状态机，柔和提示+播回答；失败不吓孩子
                if isinstance(payload, dict) and payload.get("answer"):
                    self._voice_hint(payload["answer"])
                    ap = payload.get("audio_path")
                    if ap and not self.args.no_audio and not self._parent_muted:
                        if voice.play_short(ap):
                            self._hint_follow_audio(ap, now)
            elif kind == "recall":
                # 读后回顾：讲刚才读过的几页，同样只走短句通道，不打断故事
                if isinstance(payload, dict) and payload.get("answer"):
                    self._voice_hint(payload["answer"])
                    ap = payload.get("audio_path")
                    if ap and not self.args.no_audio and not self._parent_muted:
                        if voice.play_short(ap):
                            self._hint_follow_audio(ap, now)
            elif kind == "scene":
                if payload:
                    self.video.load(payload, (C.OUT_W, C.OUT_H))
                # 视频加载成功或返回空都置就绪：空结果回落静态分支，S6 不空等
                self._explore_ready = True
            elif kind == "dict":
                self._on_explain(payload)

    # --- 能力层回调 ---
    def _publish_live(self, now: float | None = None) -> None:
        """把投影端当前状态贴到能力层小黑板，供网页端只读跟随。

        只在 `(状态, page_id, 书会话)` 变化时发；失败也记住 key，避免每帧
        重试把主循环拖慢；下次状态变化会自然重发。
        """
        backend = getattr(self, "backend", None)
        if backend is None or getattr(backend, "mode", "off") == "off":
            return
        now = time.perf_counter() if now is None else now
        content = self.page_content if isinstance(self.page_content, dict) else {}
        key = (self.machine.state.value, str(self.page_id or ""),
               str(getattr(self, "book_session", "") or ""))
        # 状态没变也要 3 s 心跳一次：网页端按 8 s 无更新判离线，
        # 长页讲述/等孩子开口时不能把投影端误判成掉线。
        if key == self._live_last and now - self._live_last_t < 3.0:
            return
        if now - self._live_try_t < 2.0:
            return
        self._live_try_t = now
        title = str(content.get("book") or content.get("title") or "")[:160]
        payload = {
            "state": self.machine.state.value,
            "page_id": str(self.page_id or ""),
            "book_id": str(getattr(self, "book_session", "") or ""),
            "title": title,
            "content": content,
        }
        try:
            backend.live_update(payload)
        except Exception as exc:                    # noqa: BLE001
            print(f"[live] 上报失败：{exc}")
        self._live_last = key
        self._live_last_t = now

    def _on_page(self, res: dict):
        # 刚拿到档案：重置重试计时，避免同一帧 S1/S2 又把刚拿到的页重请求一次
        # （日志里表现为 page.ready 后 6 ms 又一条"本地缓存命中"）。
        self._page_retry_t = time.perf_counter()
        if res.get("degraded"):
            # VLM 没看清时不能把“只有降级故事/零散错锚点”的页当成可交互页。
            # 保持 S1/S2 等待，由现有重试机制复用快照；恢复后再一次性给完整反馈。
            self.page_id = ""
            self.page_content = {}
            self.objects = []
            self.characters = []
            self.story = ""
            self.page_text = ""
            self.open_question = ""
            self.story_audio = None
            self._page_ready_once = False
            self._page_same_once = False
            print("[page] 视觉识别降级：暂不接受指物，等待清晰档案重试")
            return
        new_id = res.get("page_id")
        reapplying = bool(new_id and new_id == getattr(self, "page_id", ""))
        content = res.get("content") or {}
        if not isinstance(content, dict):
            content = dataclasses.asdict(content)
        self.page_id = new_id
        self.page_content = content
        self.objects = content.get("objects") or []
        # 角色列表：只用于"这一页有哪些角色可以活化"，不含 bbox（坐标在 objects）。
        self.characters = content.get("characters") or []
        # 文字行坐标：指读高亮要用（讲到哪一行，光就落在哪一行）。
        # 纯图页/OCR 没取到行时为空，高亮自动不启用。
        self.spans = content.get("text_spans") or []
        self._cue_list = []
        self._cue_s = 0.0
        self._cue_cur = None
        self._cue_tick = 0.0
        # 换页就重建邀约节拍：上一页问过几轮不能带到这一页。
        # 2026-11-18 用户拍板：讲完故事最多问 1 轮，孩子不答就安静。
        self.lesson = lesson_mod.reset_for_page(
            new_id, max_turns=C.LESSON_MAX_TURNS)
        self.story = content.get("story") or ""
        # 原文优先取全文（source_text_full 不截断），否则短上下文 text。
        self.page_text = str(content.get("source_text_full")
                             or content.get("text") or "").strip()
        self.open_question = content.get("open_question") or ""
        self.story_audio = res.get("audio_path")
        # 家长语音批注：翻到这一页先听家长的话，再听故事。
        # 音频单独下载落盘（voice.play 只认本地路径），失败就静默跳过——
        # 批注是锦上添花，不能让"妈妈没录上"变成"这一页打不开"。
        self.annotation_audio = None
        self._story_i = 0
        ann = res.get("annotation") or {}
        if ann.get("url") and str(ann.get("url")).strip():
            try:
                self.annotation_audio = self.backend.fetch_audio(
                    str(ann["url"]), f"annot_{new_id}")
                if self.annotation_audio:
                    print(f"[annot] 本页家长批注已就绪（"
                          f"{ann.get('duration_s', '?')}s），讲述前先播")
            except Exception as exc:            # noqa: BLE001
                print(f"[annot] 批注下载失败：{exc}")
        if not reapplying:
            self._page_same_once = (new_id == self._prev_page_id)
            self._prev_page_id = new_id
        self._page_ready_once = True
        # 新页就绪：自动点亮能定位的角色（讲述态"活起来"，零额外调用）
        story_glow(self)
        if res.get("blocked"):
            # 书页原文被儿童安全审查拦截：仍显示画面，但不讲改编故事
            self._voice_hint("这一页我们先看看画面，好吗？")
            print(f"[page] 内容被安全审查拦截：{(res.get('safety') or {}).get('book', {}).get('reason', '')}")
        if new_id:
            self.page_store.put(page.PageProfile(
                page_id=new_id,
                objects=list(self.objects),
                characters=list(self.characters),
                story=self.story,
                text=self.page_text,
                open_question=self.open_question,
                audio_path=self.story_audio,
                book=str(res.get("book") or ""),
            ))
        print(f"[page] id={new_id} objects={len(self.objects)} "
              f"audio={'有' if self.story_audio else '无'}")
        if getattr(getattr(self, "args", None), "debug", False):
            trace = res.get("pipeline") or []
            if trace:
                print("[page] 管线 " + " · ".join(
                    f"{s.get('agent', '?')} {float(s.get('ms') or 0):.0f}ms"
                    for s in trace if isinstance(s, dict)))
        if getattr(self, "_pending_question", None) is not None and new_id:
            path, t0 = self._pending_question
            self._pending_question = None
            if time.perf_counter() - t0 <= 20.0:
                self._ask_qa(path, time.perf_counter())

    def _fallback_page(self):
        """能力层不可用/失败：清空旧页档案，但不谎报「档案已就绪」。

        与 `_on_page(degraded=True)` 同门禁：空内容不得触发 page.new / 讲述 / 指物。
        不会僵死——主循环在 S1/S2 每秒调 `_request_page()` 重试，成功后由
        `_on_page()` 置 `_page_ready_once=True`（见 main.py:2265-2271）。
        """
        # R02：不在这里递增页世代——失败不代表物理翻页。但必须显式失效旧
        # page_id，否则后续 QA 仍会拿上一页的 ID 回答新页。
        self._page_pending = False
        self._page_retry_t = time.perf_counter()
        self.page_id = ""
        self.page_content = {}
        self.objects = []
        self.story = ""
        self.page_text = ""
        self.open_question = ""
        self.story_audio = None
        self._page_same_once = False
        self._page_ready_once = False
        # 旧页的指物锚点/页坐标不能留到新页：否则新页问“这是什么”
        # 会直接拿上一页的对象名作答，连后端都不请求。
        self.anchor = None
        self.anchor_uv = None
        self._last_point_uv = None
        self._last_point_t = 0.0
        self.characters = []
        self.char_anim = None
        self._char_burst_key = None

    def _apply_profile(self, p: page.PageProfile):
        """本地缓存命中：恢复页档案；同页重试不得改写首次新页事件。"""
        self._page_retry_t = time.perf_counter()
        reapplying = bool(p.page_id and p.page_id == getattr(self, "page_id", ""))
        self.page_id = p.page_id
        self.objects = list(p.objects)
        self.characters = list(getattr(p, "characters", []) or [])
        self.story = p.story
        self.page_text = getattr(p, "text", "") or ""
        self.open_question = getattr(p, "open_question", "") or ""
        self.page_content = {
            "objects": list(self.objects),
            "characters": list(self.characters),
            "story": self.story,
            "text": self.page_text,
            "open_question": self.open_question,
        }
        audio = p.audio_path
        self.story_audio = audio if (audio and Path(audio).exists()) else None
        if not reapplying:
            self._page_same_once = (p.page_id == self._prev_page_id)
            self._prev_page_id = p.page_id
        self._page_ready_once = True
        story_glow(self)
        print(f"[page] 本地缓存命中 {p.page_id}"
              f"（{len(self.objects)} 个锚点，audio={'有' if self.story_audio else '无'}）")

    def _on_touch(self, res: dict):
        self.answer_audio = res.get("audio_path")
        self._answer_kind = "touch"           # 供首声埋点区分是"指物"还是"问答"
        # 孩子指了东西：重置邀约节拍
        if getattr(self, "lesson", None):
            self.lesson.note_active(time.perf_counter())
        # 指物回答是单文件（不走分段合成），把上一轮的分段清单清掉。
        self._set_answer_segments(None)
        self.answer_text = str(res.get("description") or "")
        # 能力层缓存未命中时，用本地已命中的锚点直接回答，别让孩子听到
        # “页面内容未加载”这种系统话。名字/描述来自当前页 objects，不需要再请求。
        if self.answer_text == "页面内容未加载" and self.anchor:
            name = usable_object_name(self.anchor)
            desc = usable_object_desc(self.anchor)
            text = (f"这是{name}。" if name
                    else (desc or "我看到了这一页，但还没准备好。"))
            self.answer_text = text
            self._say_async(text)
        self._answer_received = True
        self._answer_started = False
        self._answer_no_audio_t = None
        if not self.answer_audio and res.get("description"):
            # 没有 TTS 时至少把描述留在日志里
            print(f"[touch] {res.get('description')}")

    def _maybe_ask(self, now: float) -> None:
        """讲述结束后适时开口邀约（CROWD 下一问）。

        只在 S4（待指物）且一切空闲时问；孩子一指一说就重置节拍。
        不接管状态机——问完仍停在 S4，孩子想指想答都不受影响。
        """
        les = getattr(self, "lesson", None)
        if les is None or not self.page_id:
            return
        busy = (voice.is_playing() or voice.short_playing()
                or self._inflight > 0 or getattr(self, "_asr_pending", False)
                or getattr(self, "_ptt_active", False)
                or self.machine.paused)
        if not lesson_mod.should_ask(
                les, now, busy=busy,
                in_s4=(self.machine.state == state.State.S4)):
            return
        turn = lesson_mod.turn_index(les)
        les.note_asked(now)
        # 已经主动问过 CROWD：S4 的 20 s idle 提示不要再补一句，否则一页里
        # 孩子会听到两种不同招呼（2026-11-18 现场反馈）。
        self._s4_prompted = True
        self._submit("co_read", self.backend.co_read, self.page_id, turn)

    def _on_co_read(self, res: dict) -> None:
        """页内剧本的邀约：播一句 CROWD 提问。

        走短声道（`play_short`）：这不是回答，不能占主声道、不能盖住讲述；
        播完就完了，不改变任何状态机迁移。
        """
        text = str(res.get("text") or "").strip()
        audio = res.get("audio_path") or ""
        if text:
            self._voice_hint(text[:26])
        if not audio:
            print(f"[lesson] 邀约（无音频）：{text[:24]}")
            return
        path = audio
        if not Path(str(path)).is_file():
            # HTTP 模式下后端给的是绝对路径或 URL：不在本机就下载一次
            try:
                path = self.backend.fetch_audio(str(audio),
                                                f"coread_{self.page_id}")
            except Exception as exc:            # noqa: BLE001
                print(f"[lesson] 邀约音频下载失败：{exc}")
                return
        if not path:
            return
        if not self.args.no_audio and not self._parent_muted:
            try:
                voice.play_short(str(path))
            except Exception as exc:            # noqa: BLE001
                print(f"[lesson] 邀约播放失败：{exc}")
        print(f"[lesson] 邀约：{text[:24]}")

    def _on_qa(self, res: dict):
        self.answer_audio = res.get("audio_path")
        self._answer_kind = "qa"
        self.answer_text = str(res.get("answer") or "")
        # 分段清单：后端只同步合成了首段，后段还在后台补，路径已经定好。
        self._set_answer_segments(res.get("audio_segments"))
        self._answer_received = True
        self._answer_started = False
        self._answer_no_audio_t = None
        if res.get("blocked"):
            print(f"[voice] 回答被儿童安全审查拦截：{res.get('answer', '')}")

    def _set_answer_segments(self, segments) -> None:
        """登记本轮回答的分段（只在开关打开时生效，否则按单文件播）。"""
        self.answer_segments = [str(s) for s in (segments or [])]
        self._seg_i = 0
        self._seg_wait_t = None

    def _answer_playlist(self) -> list[str]:
        """本轮回答要按顺序播的文件。关闭分段或没有分段时只有一项。"""
        segs = getattr(self, "answer_segments", None) or []
        if C.QA_SEG_PLAY and len(segs) > 1:
            return list(segs)
        return [self.answer_audio] if self.answer_audio else []

    def _advance_answer_segment(self, now: float) -> bool:
        """播下一段。返回 True = 本轮回答还有后续，不要结束 S5。"""
        segs = self._answer_playlist()
        if len(segs) <= 1:
            return False
        if self.args.no_audio or self._parent_muted:
            return False
        nxt = self._seg_i + 1
        if nxt >= len(segs):
            return False
        path = Path(segs[nxt])
        if path.is_file():
            voice.play(path)
            self._seg_i = nxt
            self._seg_wait_t = None
            return True
        # 后段还没合成完：等，但不能无限等——后台任务可能已被新一轮问答作废。
        if self._seg_wait_t is None:
            self._seg_wait_t = now
            return True
        if now - self._seg_wait_t < C.T_SEG_WAIT:
            return True
        print(f"[voice] 第 {nxt + 1} 段音频迟迟不到，本轮回答到此结束")
        self._seg_i = len(segs)
        self._seg_wait_t = None
        return False

    def _reset_answer(self):
        """开始新一轮问答/指认前清掉上一轮，避免先播旧答案。"""
        self.answer_audio = None
        self.answer_text = ""
        self._set_answer_segments(None)
        self._answer_received = False
        self._answer_hint_shown = False
        self._answer_started = False
        self._answer_no_audio_t = None
        self._filler_played = False

    def _filler_path(self) -> Path | None:
        """等待语音频：后端启动时预合成到 data/output/filler_wait.wav。

        找不到就返回 None —— 彩排环境/未预热时静默跳过，绝不让等待语本身
        成为新的失败点。
        """
        if getattr(self, "_filler_file", "unset") != "unset":
            return self._filler_file
        self._filler_file = None
        for cand in (Path("data/output/filler_wait.wav"),
                     Path(__file__).resolve().parents[1]
                     / "data/output/filler_wait.wav"):
            if cand.is_file():
                self._filler_file = cand
                break
        return self._filler_file

    def _play_filler(self) -> None:
        """播一句极短的等待语（本地文件、独立声道，不打断/不抢占回答）。"""
        path = self._filler_path()
        if path is None:
            return
        try:
            if voice.play_short(str(path)):
                print("[filler] 等待语")
        except Exception as exc:                # noqa: BLE001
            print(f"[filler] 播放失败：{exc}")

    def _barge_in(self, now: float) -> None:
        """孩子打断正在播的内容：先停下听他说，而不是把话丢掉。

        用 pause 不用 stop：孩子可能只说"等一下"，随后还要续播。
        1.5 s 去抖，避免一句话被切出的多个片段连续触发暂停。
        """
        last = getattr(self, "_barge_last", 0.0)
        if now - last < 1.5:
            return
        self._barge_last = now
        try:
            if voice.is_playing():
                voice.pause()
                self.machine.set_paused(True)
                if self.machine.state == state.State.S7:
                    self.video.paused = True
                print("[barge] 孩子开口，暂停播放")
        except Exception as exc:                # noqa: BLE001
            print(f"[barge] 暂停失败：{exc}")

    def _story_playlist(self) -> list[str]:
        """讲述播放列表：家长批注在前，故事在后。

        批注读的是家长自己录的那一句（"宝贝，这一页妈妈想跟你一起看…"），
        对孩子的意义和合成音完全不同——这是 TTS 替代不了的情感层。
        静音/家长静音时批注也一起跳过，不能出现"故事没声、批注有声"。
        """
        out: list[str] = []
        if self.args.no_audio or self._parent_muted:
            return [self.story_audio] if self.story_audio else []
        ann = getattr(self, "annotation_audio", None)
        if ann:
            out.append(ann)
        if self.story_audio:
            out.append(self.story_audio)
        return out

    def _advance_story_segment(self) -> bool:
        """播下一段（批注 → 故事）。没有下一段返回 False，由调用方判 story_done。"""
        pl = self._story_playlist()
        i = int(getattr(self, "_story_i", 0)) + 1
        if i >= len(pl):
            return False
        self._story_i = i
        if not self.args.no_audio and not self._parent_muted:
            voice.play(pl[i])
        if pl[i] == self.story_audio:
            # 故事真正开始：此刻才起算指读高亮的时间轴
            self._build_cues()
        return True

    def _build_cues(self) -> None:
        """讲述开始：把文字行摊成时间轴（按发音字数分摊音频时长）。

        没有音频时长或没有行坐标时清单为空——渲染层据此直接跳过，
        宁可不亮，也不亮错位置。
        """
        self._cue_s = 0.0
        self._cue_cur = None
        self._cue_tick = 0.0
        self._cue_list = []
        if not C.READ_ALONG:
            return
        spans = getattr(self, "spans", None) or []
        if not spans or not self.story_audio:
            return
        try:
            dur = voice.duration(self.story_audio)
        except Exception:                       # noqa: BLE001
            return
        try:
            self._cue_list = read_along.build_cues(spans, dur)
        except Exception as exc:                # noqa: BLE001
            print(f"[read] 行时间轴构建失败：{exc}")
            return
        if self._cue_list:
            print(f"[read] 指读高亮 {len(self._cue_list)} 行 / {dur:.1f}s")

    def _update_read_along(self, now: float) -> None:
        """推进指读时间轴。

        用"累计在播时长"而不是 wall clock：暂停、被孩子打断、换页时
        自动停表，光不会跑到还没读到的地方。
        """
        last = getattr(self, "_cue_tick", now) or now
        self._cue_tick = now
        if (self.machine.state == state.State.S3
                and getattr(self, "_cue_list", None)
                and not self.machine.paused
                and voice.is_playing()):
            self._cue_s = getattr(self, "_cue_s", 0.0) + max(0.0, now - last)
        self._cue_cur = read_along.current_cue(
            getattr(self, "_cue_list", None), getattr(self, "_cue_s", 0.0))

    def _set_answer(self, audio: str | None):
        self.answer_audio = audio
        self._set_answer_segments(None)
        self._answer_started = False
        self._answer_no_audio_t = None

    # --- 语音识别状态树 ---
    def _voice_hint(self, text: str | None, now: float | None = None):
        """投影端文字提示（低置信/被拒绝/翻页引导都走这里）。"""
        t = time.perf_counter() if now is None else now
        text = text or ""
        if text != self.voice_hint:
            tracker = getattr(self, "page_tracker", None)
            if tracker is not None:
                tracker.absorb(t, duration=C.PAGE_ABSORB_LIGHT_S)
            # 新提示不继承上一条音频的延长，先回到固定停留时长。
            self.voice_hint_until = 0.0
        self.voice_hint = text
        self.voice_hint_t = t

    def _hint_follow_audio(self, path: str | None,
                           now: float | None = None):
        """把当前字幕保留到这条 TTS 播完（失败/无音频时保持原计时）。

        音频是后台生成的，比文字晚到 1–3 s；按音频真实时长重算截止时刻，
        而不是按字数估算——中文/英文、语速、静音尾部都会让估算失真。
        """
        if not path or not self.voice_hint:
            return
        try:
            dur = voice.duration(path)
        except Exception:
            return
        if dur <= 0:
            return
        t = time.perf_counter() if now is None else now
        tail = 0.35          # 留一点余量，避免语音尾音未落字幕先没
        self.voice_hint_until = max(self.voice_hint_until, t + dur + tail)

    def _unclear_line(self) -> str:
        """连续"没听清"的递进引导（config.VOICE_UNCLEAR_POOL，见 BBC 儿童语音
        原则：不让孩子卡在错误循环里，每次失败给更具体的下一步，最后提供
        语音之外的替代路径）。任何一句被听懂（含歧义/否定这类"听清了但
        不执行"）都会把 streak 清零。POINTATLAS_VOICE_RETRY=0 回滚旧固定文案。"""
        idx = min(self._unclear_streak, len(C.VOICE_UNCLEAR_POOL) - 1)
        line = C.VOICE_UNCLEAR_POOL[idx] if C.VOICE_RETRY_ESCALATE \
            else C.VOICE_UNCLEAR_TEXT
        self._unclear_streak = min(self._unclear_streak + 1,
                                   len(C.VOICE_UNCLEAR_POOL) - 1)
        return line

    def _say_async(self, text: str | None):
        """短句反馈走后台 TTS；静音、离线、no-audio 时只留文字提示。"""
        if not text or self.args.no_audio or self._parent_muted:
            return
        if self.backend.mode == "off":
            return
        if getattr(self.args, "debug", False):
            print(f"[say] {text}")
        # 新提示立即顶掉正在播的旧提示；后台返回的旧音频由 epoch 丢弃。
        self._say_epoch += 1
        say_epoch = self._say_epoch
        self._say_inflight += 1
        voice.stop_short()

        def say_job():
            return say_epoch, self.backend.say(text)

        self._submit("say", say_job, track=False)

    def _drop_audio(self, path: str | Path | None):
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass

    def _submit_voice(self, path: Path, direct: bool = False):
        """录音文件 → ASR（只识别）。同一时间只允许一句在识别，防止排队延迟。

        direct=True 表示按键说话：不要求唤醒词，常开模式下也允许回落问答。
        """
        if self.backend.mode == "off":
            self._drop_audio(path)
            self._voice_hint("我还没准备好听你说话，先一起看看书里的画吧")
            return
        if self._asr_pending:
            self._drop_audio(path)
            return
        self._asr_pending = True
        self._asr_seq += 1
        seq = self._asr_seq
        self._asr_deadline = time.perf_counter() + C.ASR_TIMEOUT_S

        def job():
            # 异常也随结果回传并带序号：旧任务的异常不能清掉新任务的 pending。
            try:
                res = self.backend.transcribe(path)
                return {"seq": seq, "path": str(path), "res": res,
                        "direct": direct}
            except Exception as exc:                 # noqa: BLE001
                return {"seq": seq, "path": str(path), "error": repr(exc),
                        "direct": direct}

        self._submit("asr", job, track=False)

    def _poll_listener(self, now: float):
        """常开/唤醒模式：把切好的一句话送进识别。

        设备自己讲故事时声音会灌进麦克风，形成自问自答；讲读期间直接丢弃，
        等 TTS 结束再收下一句（不做打断，先保证不误触发）。
        """
        if self.listener is None:
            return
        # ASR 卡住 / 后端掉线时别让孩子按了没反应两分钟：
        # 超时强清 pending 并给一句可读提示，下一句仍可继续说。
        if (self._asr_pending and hasattr(self, "_asr_deadline")
                and time.perf_counter() > self._asr_deadline):
            self._asr_pending = False
            # 让还在跑的旧识别结果过期：否则它晚到后会再执行一次意图，
            # 出现同一句话两次响应/旧“翻页”落到新页。
            self._asr_seq = getattr(self, "_asr_seq", 0) + 1
            self._voice_hint(self._unclear_line())
        playing = voice.is_playing() or voice.short_playing()
        if playing:
            self._audio_last_t = now
        # 回声判定看**真正开口**的帧，不看带 0.3 s 预卷的句子起点：
        # start 比实际开口早约 0.33 s，拿它比会让 TTS 结束后多静音半秒，
        # 孩子接的“下一页/要”就被吞掉。播放期间开口的句子仍整句丢弃。
        echo_until = self._audio_last_t + C.VOICE_ECHO_GUARD_S
        for cap in self.listener.drain():
            voiced_start = float(getattr(cap, "voiced_start", 0.0) or cap.start)
            # 打断：播放中孩子说了够长的一句 → 停下来听他，而不是把这句话丢掉。
            # 原实现一律丢弃（怕设备自己的声音灌进麦克风造成自打断），代价是
            # 孩子说"等一下"完全没反应。这里用两道门槛控制风险：
            #   1) 必须晚于回声保护窗（voiced_start > echo_until）
            #   2) 必须有声时长 ≥ BARGE_IN_MIN_S（"嗯/啊"这类 backchannel 仍丢弃）
            if (C.BARGE_IN and playing and not self._ptt_active
                    and not self._asr_pending
                    and voiced_start > echo_until):
                span = float(getattr(cap, "end", cap.start)) - voiced_start
                if span >= C.BARGE_IN_MIN_S:
                    self._barge_in(now)
                    self._submit_voice(cap.path)
                    continue
            if (self._asr_pending or self._ptt_active or playing
                    or voiced_start <= echo_until
                    or self.calib_wizard.active
                    or self.drift.active
                    or _ptt_overlaps(
                        getattr(self, "_ptt_intervals", None) or [], cap)):
                self._drop_audio(cap.path)
                continue
            self._submit_voice(cap.path)

    def _pointed_object(self):
        """把当前指尖映射到页坐标，取最近的对象（不要求点中 15 mm 锚点）。"""
        tip = getattr(self, "last_tip", None)
        obs = getattr(self, "obs", None)
        uv = None
        if tip is not None and obs is not None and obs.quad is not None:
            try:
                uv = page.camera_to_page(obs.quad, [tip])[0]
                self._last_point_uv = (float(uv[0]), float(uv[1]))
                self._last_point_t = time.perf_counter()
            except Exception:                        # noqa: BLE001
                uv = None
        if uv is None and self._last_point_uv is not None:
            # 孩子指完把手收回去再问：保留最近一次指点的页坐标几秒。
            if time.perf_counter() - self._last_point_t <= 10.0:
                uv = self._last_point_uv
        if uv is None:
            return None
        return self._object_near(float(uv[0]), float(uv[1]))

    def _object_near(self, u: float, v: float, max_d: float = 0.12):
        """页坐标最近的对象；有名字的优先，单锚点页面直接返回它。

        指物既要支持“指完收手再问”，也要支持精准锚点没命中时的兜底。
        兜底半径 0.12 页（约 3 cm）：旧值 0.25 页会把隔半页的锚点也算命中，
        配合 VLM 重复框就会出现“点哪里都是同一个东西”；真正没命中时
        交给后端触点局部 VLM，而不是硬塞一个远处的锚点。

        B1 根治：几何判定已抽到 app.touch_pick.pick_object_near，与离线
        eval_touch 共用同一实现；这里只保留投影端的 _last_pick_d 状态记录。
        """
        picked, pick_d = pick_object_near(
            self.objects, u, v, max_d=max_d,
            touch_local_vlm=bool(C.TOUCH_LOCAL_VLM))
        self._last_pick_d = pick_d
        return picked

    def _char_route(self, obj: dict | None) -> tuple[str, str]:
        """指物对象 → (角色名, 音色 id)。不是角色返回 ("", "")，行为与现状一致。

        角色名传给能力层用于切第一人称台词；音色只在本功能开启时才给，
        否则留空走默认音色——关掉开关必须完全回到加入本功能前的链路。
        """
        if not C.CHARACTER_ALIVE or not obj or not self.characters:
            return "", ""
        from backend.agents import char_voice

        name = usable_object_name(obj)
        if not name:
            return "", ""
        item = char_voice.match_character(name, self.characters)
        if item is None:
            return "", ""
        cname = str(item.get("name") or name)
        voice = ""
        if C.CHARACTER_VOICE:
            voice = char_voice.voice_for_character(cname, item.get("desc") or "")
        return cname, voice

    def _char_object(self, name: str) -> dict | None:
        """角色名 → 带 bbox 的对象（完全相等优先，其次互相包含）。

        查找顺序：先从 characters 自己的坐标找（新提示词已要求角色带 bbox），
        再从 objects 借（老档案里角色坐标只存在于 objects）。两处都没有就当
        定位失败，宁可不画也不画错位置。
        """
        name = str(name or "").strip()
        if not name:
            return None
        # 1) characters 自带坐标（最准：同一个名字不会指到别的物体上）
        for item in self.characters or []:
            if not isinstance(item, dict):
                continue
            cname = str(item.get("name") or "").strip()
            if cname == name and item.get("bbox"):
                return {"name": cname, "desc": item.get("desc") or "",
                        "bbox": item.get("bbox")}
        # 2) 退到 objects（老档案 / 模型把角色写进 objects 的情况）
        near = None
        for obj in self.objects or []:
            if not obj.get("bbox"):
                continue
            oname = usable_object_name(obj)
            if not oname:
                continue
            if oname == name:
                return obj
            if near is None and (oname in name or name in oname):
                near = obj
        return near

    @staticmethod
    def _bbox_tuple(obj: dict | None):
        bbox = (obj or {}).get("bbox") or []
        if len(bbox) < 4:
            return None
        try:
            return (float(bbox[0]), float(bbox[1]),
                    float(bbox[2]), float(bbox[3]))
        except (TypeError, ValueError):
            return None

    def _auto_char(self, now: float | None = None) -> None:
        """委托给模块级 `story_glow`（见其文档：必须能被测试替身安全调用）。"""
        story_glow(self, now)

    def _activate_char(self, obj: dict | None, now: float) -> None:
        """指物命中 → 如果命中的是页档案里的角色，登记活化状态（投影端动画）。

        两个硬约束：
          1. `characters` 只有 {name, desc}，**没有 bbox**——坐标必须按名字从
             `objects` 借；借不到就不画动画（语音/音色照常），绝不猜位置。
          2. 同一角色连续指不重放登场光效；换角色/重新进入才重放。
        """
        if not C.CHARACTER_ALIVE or not obj or not self.characters:
            return
        from backend.agents import char_voice

        name = usable_object_name(obj)
        if not name:
            return
        item = char_voice.match_character(name, self.characters)
        if item is None:
            return
        bbox = obj.get("bbox") or []
        box = None
        if len(bbox) >= 4:
            try:
                box = (float(bbox[0]), float(bbox[1]),
                       float(bbox[2]), float(bbox[3]))
            except (TypeError, ValueError):
                box = None
        cname = str(item.get("name") or name)
        prev = self.char_anim
        same = (prev is not None and prev.name == cname and prev.bbox == box)
        self.char_anim = char_anim.CharState(
            name=cname, bbox=box,
            entered_at=(prev.entered_at if same else now),
            speaking=False, speak_started_at=now)
        self._char_live_t = now
        if not same and C.CHAR_ANIM_ABSORB:
            # 登场光效 / 口型会改变投影到书页上的光：只在新角色登场这一刻开
            # 吸收窗，不做逐帧续期——否则讲一整页都判不出翻页。
            self._absorb_char_light(now)

    def _absorb_char_light(self, now: float) -> None:
        """角色光效变化的边沿 → 给翻页检测开一个短吸收窗。

        只在"登场/收光/静默超时"这些边沿调用，不逐帧调用：逐帧 absorb 会把
        窗口无限续期，孩子随后真的翻页会被吞掉（历史教训，见 page.absorb）。
        不能依赖 self.char_anim 是否存在——收光时它已经被置 None 了。
        """
        if not C.CHAR_ANIM_ABSORB:
            return
        tracker = getattr(self, "page_tracker", None)
        if tracker is None:
            return
        tracker.absorb(now, duration=C.PAGE_ABSORB_LIGHT_S)

    def _clear_char_anim(self, now: float) -> None:
        """收光 + 开吸收窗（顺序不能颠倒：先记下"刚有过光"再清状态）。"""
        had = self.char_anim is not None
        self.char_anim = None
        if had:
            self._absorb_char_light(now)

    def _update_char_anim(self, now: float) -> None:
        """每帧维护角色活化状态：离开阅读态/关闭开关就收掉，播放中标记说话。"""
        ch = self.char_anim
        if ch is None:
            return
        if not C.CHARACTER_ALIVE:
            self._clear_char_anim(now)
            return
        if self.machine.state not in (state.State.S3, state.State.S4,
                                      state.State.S4A, state.State.S5):
            self._clear_char_anim(now)
            return
        # "在说话"只认答案/短句声道，不认故事旁白：故事是旁白音色，不该驱动
        # 角色口型（否则孩子会以为书里所有角色同时在说话）。
        speaking = bool(self._say_inflight > 0
                        or voice.short_playing()
                        or (self._answer_started and voice.is_playing()))
        # 讲述中角色"在听故事"：保持点亮（不算说话，不动口型）。
        # 否则 8 s 静默上限会在故事讲到一半时把角色收光。
        narrating = (self.machine.state == state.State.S3
                     and not getattr(self.machine, "paused", False)
                     and voice.is_playing())
        if speaking or narrating:
            self._char_live_t = now
        if speaking != ch.speaking:
            self.char_anim = dataclasses.replace(
                ch, speaking=speaking,
                speak_started_at=(now if speaking else ch.speak_started_at))
        # 静默上限：说话结束后最多再亮 CHAR_ANIM_HOLD_S 就收光。长亮会让
        # 书页上的光一直变，翻页判定长期处在"被干扰"区间，不值得。
        last = max(ch.entered_at, getattr(self, "_char_live_t", ch.entered_at))
        if not speaking and now - last > C.CHAR_ANIM_HOLD_S:
            self._clear_char_anim(now)

    def _update_low_conf(self, now: float):
        """左上角“清晰度/把握”提示：模糊、页内没锚点、指偏时给孩子可行动的反馈。"""
        text = ""
        obs = self.obs
        if obs is not None and obs.found:
            if getattr(obs, "blurry", False):
                text = "画面有点模糊：把书放平、对准镜头"
            elif (self._page_ready_once and not self.objects
                  and not self._page_pending and not self._page_inflight):
                text = "这一页还没看清：可以翻一页再试"
            elif (self._last_pick_d is not None
                  and self._last_point_uv is not None
                  and now - self._last_point_t <= 2.5
                  and self._last_pick_d > 0.12):
                text = "我有点拿不准：指到图案上再点一次"
        self.low_conf_text = text

    def _ask_qa(self, path: str | Path, now: float):
        # 孩子主动开口：重置邀约节拍（他已经在互动，不需要招呼）
        if getattr(self, "lesson", None):
            self.lesson.note_active(now)
        if self.parent_mode:
            self._voice_hint("家长模式中，先让家长说“退出家长模式”")
            self._drop_audio(path)
            return
        if not self.page_id or self._page_pending:
            if self.obs is not None and self.obs.found:
                # 书在画面里，只是这一页档案还没回来：别静默丢问题，
                # 挂起并在页档案到达后自动重问。
                self._pending_question = (Path(path), now)
                line = "我看一下这一页，马上回答你"
                self._voice_hint(line)
                self._say_async(line)
                self._request_page()
            else:
                line = "先把书放好，我再回答你"
                self._voice_hint(line)
                self._say_async(line)
                self._drop_audio(path)
            return
        # 指物确认态 S4A 不接受 voice.start；先退回 S4，再走问答通道。
        if self.machine.state == state.State.S4A:
            self.machine.command("point.miss", now)
        # 指物后问“这是什么/它在哪里”：本地锚点已经有名字/描述，直接回答，
        # 不要送去通用知识问答（会答成“流星是什么”这种和绘本无关的内容）。
        q = str(getattr(self, "_last_asr_text", ""))
        # 命中的锚点名字若是 OCR 乱码，优先用最近指点的真实对象；两者都不行才
        # 走“没学会它的名字”的兜底。
        obj = None
        if self.anchor is not None and (usable_object_name(self.anchor)
                                        or usable_object_desc(self.anchor)):
            obj = self.anchor
        else:
            obj = self._pointed_object() or self.anchor
        if getattr(self.args, "debug", False):
            hit = ""
            if obj is not None:
                hit = usable_object_name(obj)
                if not hit:
                    hit = ("（无名字）" if usable_object_desc(obj)
                           else "（空对象）")
            print(f"[qa] objects={len(self.objects)} 锚点="
                  f"{hit or '无'} 页={self.page_id}")
        ask_what = any(k in q for k in ("这是什么", "这个是什么", "它是什么",
                                        "这是啥", "这个是啥"))
        ask_where = ("在哪里" in q or "在哪" in q)
        if obj is not None:
            name = usable_object_name(obj)
            desc = usable_object_desc(obj)
            if ask_what:
                if name:
                    text = f"这是{name}。"
                elif desc:
                    text = desc
                elif str(obj.get("kind") or "") == "text":
                    # OCR 行当锚点但读不准：别把乱码念成名字
                    text = "这一行字我还没读准，我们看看画吧。"
                else:
                    text = "这是一个图案，我还没学会它的名字。"
                print(f"[qa] 这是什么 → {text}")
                self._reset_answer()
                self.answer_text = text
                self.answer_audio = None
                self._answer_received = True
                self._say_async(text)
                self._ptt_voice_once = True
                self._voice_question_pending = True
                self._drop_audio(path)
                return
            if ask_where:
                text = f"{name}在这里。" if name else "你指的图案在这里。"
                print(f"[qa] 在哪里 → {text}")
                self._reset_answer()
                self.answer_text = text
                self.answer_audio = None
                self._answer_received = True
                self._say_async(text)
                self._ptt_voice_once = True
                self._voice_question_pending = True
                self._drop_audio(path)
                return
        # 这一页一个可指认锚点都没有（VLM 降级/纯插图页）：再让孩子“指一下”
        # 只会卡成死循环，直接说明情况并给出下一步。
        if (ask_what or ask_where) and not self.objects:
            text = "这一页我还没看清，先翻一页，我再帮你看看。"
            self._voice_hint(text)
            self._say_async(text)
            self._drop_audio(path)
            return
        if ask_what:
            text = "你指的是哪一个？先用食指指住它，停一下再问我。"
            self._voice_hint(text)
            self._say_async(text)
            self._drop_audio(path)
            return
        if ask_where:
            text = "你先指一个图案，我再告诉你它在哪里。"
            self._voice_hint(text)
            self._say_async(text)
            self._drop_audio(path)
            return
        if not self.objects and not self.story:
            text = "这一页我还没看清，先点一个图案或翻一页，我再回答你。"
            self._voice_hint(text)
            self._say_async(text)
            self._drop_audio(path)
            return
        if self.backend.mode == "off":
            self._voice_hint("我这会儿有点迷糊，先听我讲这一页吧")
            self._drop_audio(path)
            return
        # 让状态机走"孩子开口"这条既有通道：停讲述 → S5 → 播回答
        self._reset_answer()
        self._ptt_voice_once = True
        self._voice_question_pending = True
        # 分角色配音：指到角色再问 → 用该角色的名字与音色回答（空则现状不变）
        route_char, route_voice = self._char_route(obj)
        reuse = self._asr_reuse
        self._asr_reuse = None
        if reuse and reuse[0] == str(path) and reuse[1]:
            self._submit("qa", self.backend.qa_text,
                         reuse[1], reuse[2], self.page_id, "",
                         route_char, route_voice)
        else:
            self._submit("qa", self.backend.qa, Path(path), self.page_id,
                         route_char, route_voice)

    def _on_asr(self, payload: dict, now: float):
        """识别结果 → 唤醒词 → 意图 → 状态机；规则不命中才回落 VLM。"""
        path = (payload or {}).get("path")
        seq = (payload or {}).get("seq")
        if seq is not None and seq != getattr(self, "_asr_seq", 0):
            # 超时或新一句已提交：旧结果不再执行，避免同一句话两次响应。
            self._drop_audio(path)
            return
        self._asr_pending = False
        if (payload or {}).get("error"):
            print(f"[voice] ASR 失败：{payload.get('error')}")
            self._unclear_streak = min(self._unclear_streak + 1, 9)
            self._voice_hint(self._unclear_line())
            self._drop_audio(path)
            return
        direct = bool((payload or {}).get("direct"))
        res = (payload or {}).get("res") or {}
        text = str(res.get("text") or "").strip()
        original_text = text
        self._last_asr_text = text
        if not text:
            line = self._unclear_line()
            self._voice_hint(line)
            self._say_async(line)
            self._drop_audio(path)
            return

        # 开机询问期间：只认“要/不要”，其它话都引导回同一个问题。
        if getattr(self, "_max_gate", "done") == "ask":
            self._max_gate_voice(text, path, now)
            return

        if self.voice_mode == "wake" and not direct:
            hit, rest = intent_mod.strip_wake_word(text, self.wake_words)
            if hit:
                if not rest:
                    # 只喊了唤醒词：回应但不打开 6 秒窗口，
                    # 否则大人聊天/电视声会在窗口内连续误触发指令。
                    self._unclear_streak = 0
                    self._voice_hint("我在呢，想听哪一页？")
                    self._say_async("我在呢")
                    self._drop_audio(path)
                    return
                self.awake_until = now + C.VOICE_WAKE_AWAKE_S
                text = rest
            elif now > self.awake_until:
                # 没被唤醒：日常聊天不进系统，避免误触发
                self._drop_audio(path)
                return

        decision = intent_mod.decide(text, self.machine.state)
        # C08：同一路径的识别文本可交给问答复用；唤醒词被剥离后文本已变，
        # 不再复用（令牌绑定的是原始 ASR 文本）。
        token = str(res.get("asr_token") or "")
        self._asr_reuse = ((str(path), text, token)
                           if token and text == original_text else None)
        # 任何"听清了"的结果都重置递进引导：明确意图、歧义、整句否定、
        # 回落问答（no-rule）都说明识别是成功的，只是不执行动作。
        if decision.intent is not intent_mod.Intent.UNKNOWN \
                or decision.reason in ("ambiguous", "negated", "no-rule"):
            self._unclear_streak = 0
        # 儿童语音原文不落日志，只留意图与长度
        print(f"[voice] ASR → {decision.intent.value} "
              f"({decision.reason}, allowed={decision.allowed}, {len(text)} 字)")

        # 儿童说“翻回去”时 ASR 常只识别出“回去”；在阅读态把它当上一页，
        # 只有探索态才当“退一步”。规则优先级保持不变，避免破坏离线意图测试。
        # S10 拼音卡片没有“上一页”可翻，卡片态必须让“回去”走 nav.back 关卡片。
        if (decision.intent is intent_mod.Intent.BACK
                and text.strip("。！？!? ") == "回去"
                and self.machine.state in (
                    state.State.S2, state.State.S3, state.State.S4,
                    state.State.S4A, state.State.S5)):
            decision = dataclasses.replace(
                decision, intent=intent_mod.Intent.PAGE_PREV,
                allowed=True, reply=None, reason="rule")
        # 家长指令：受二次确认保护，不受儿童白名单限制
        if decision.parent or decision.intent in intent_mod.PARENT_INTENTS:
            self._drop_audio(path)
            if decision.intent is intent_mod.Intent.UNKNOWN:
                self._voice_hint(decision.reply or C.VOICE_PARENT_UNCLEAR)
                self._say_async(decision.reply or C.VOICE_PARENT_UNCLEAR)
            else:
                self._handle_parent(decision, now)
            return

        # 家长静音期间孩子说什么都只做提示，避免"继续"绕过家长锁
        if self._parent_muted:
            self._voice_hint("家长说先安静一会儿")
            self._drop_audio(path)
            return

        # 家长模式：只保留翻页/暂停这类阅读控制，内容问答要家长退出后再问
        if (self.parent_mode
                and (decision.intent in (intent_mod.Intent.ASK,
                                         intent_mod.Intent.READ)
                     or decision.fallback_qa)):
            self._voice_hint("家长模式中，先让家长说“退出家长模式”")
            self._say_async("现在是家长模式，先让家长退出再提问")
            self._drop_audio(path)
            return

        # 规则没命中：回落现有 VLM 问答（常开模式除外，避免环境人声误触发）
        if decision.fallback_qa:
            if self.voice_mode == "always" and not direct:
                self._drop_audio(path)
                return
            self._ask_qa(path, now)
            return

        if decision.intent is intent_mod.Intent.ASK:
            if decision.allowed:
                self._ask_qa(path, now)
            else:
                self._voice_hint(decision.reply)
                self._say_async(decision.reply)
                self._drop_audio(path)
            return

        # “帮我读一下这一页”：只读页面原文，不生成故事、不调 LLM。
        # 必须走和问答同一条“孩子开口”通道：S3 正在讲读时由 audio.stop
        # 正常打断；若在应用层直接 voice.stop()，S3 会把它误判成 story.done
        # 并插播开放问题，和新朗读叠在一起。
        if decision.intent is intent_mod.Intent.READ:
            page_text = (self.page_text or "").strip()
            if not decision.allowed or not page_text:
                line = decision.reply or "这一页还没准备好，等我看完再读给你听"
                self._voice_hint(line)
                self._say_async(line)
                self._drop_audio(path)
                return
            print(f"[voice] 读这一页（{len(page_text)} 字）")
            self._reset_answer()
            self.answer_text = page_text
            self.answer_audio = None
            self._answer_received = True
            self._voice_hint(page_text[:24])
            self._say_async(page_text)
            self._ptt_voice_once = True
            self._voice_question_pending = True
            self._drop_audio(path)
            return

        if decision.intent is intent_mod.Intent.UNKNOWN:
            self._voice_hint(decision.reply or C.VOICE_UNCLEAR_TEXT)
            self._say_async(decision.reply or C.VOICE_UNCLEAR_TEXT)
            self._drop_audio(path)
            return

        if decision.intent is intent_mod.Intent.GREET:
            kind = ("praise" if any(k in text for k in
                    ("谢谢", "真棒", "好厉害", "喜欢你", "好漂亮", "真聪明"))
                    else "greet")
            line = self._greet_rot.pick(kind)
            self._voice_hint(line)
            self._say_async(line)
            self._drop_audio(path)
            return

        # 陪伴闲聊：明确的情绪/社交表达才到这里（规则命中），不进状态机，
        # 复用后端常驻 7B；家长静音/家长模式已在前面统一拦截。
        if decision.intent is intent_mod.Intent.CHAT:
            self._drop_audio(path)
            if self.backend.mode == "off":
                self._voice_hint("我在这儿陪着你呢")
                self._say_async("我在这儿陪着你呢")
                return
            self._submit("chat", self.backend.chat, text, track=False)
            return

        # 读后回顾：读本地阅读轨迹，讲讲刚才的几页（应用层执行，不进状态机）。
        if decision.intent is intent_mod.Intent.REVIEW:
            self._drop_audio(path)
            if self.backend.mode == "off":
                self._voice_hint("我刚才的故事都记在小本子上啦")
                self._say_async("我刚才的故事都记在小本子上啦")
                return
            self._submit("recall", self.backend.recall, self.page_id or "",
                         track=False)
            return

        # 护眼/眼保健操：应用层带做一段柔和引导，不进状态机；做完重新起算阅读计时。
        if decision.intent is intent_mod.Intent.EYE_EXERCISE:
            self._drop_audio(path)
            line = self._greet_rot.pick("eye_exercise")
            self._voice_hint(line)
            self._say_async(line)
            self._eye_rest_flash = now
            self._read_since = now
            return

        # 语音调节：全状态可用，纯应用层执行（不进状态机），立即给一句反馈。
        if decision.intent in intent_mod.VOICE_ADJUST:
            self._adjust_voice(decision.intent)
            self._drop_audio(path)
            return

        if not decision.allowed:
            # S5 正在回答：孩子的问句常被 VAD 再切出一段尾音（现场日志
            # 16:30:11 提问 → 16:30:14 又识别出 5 字 confirm.accept），
            # 这时回一句“现在不用回答这个”会插在答案前面，听起来答非所问。
            # 回答中一律静默丢弃，不打断、不额外说话。
            if self.machine.state is state.State.S5:
                self._drop_audio(path)
                return
            self._voice_hint(decision.reply)
            self._say_async(decision.reply)
            self._drop_audio(path)
            return

        # S10 多页识字卡：说“下一页/上一页”先翻卡片，而不是提示去翻物理书
        if (self.machine.state is state.State.S10
                and decision.intent in (intent_mod.Intent.PAGE_NEXT,
                                        intent_mod.Intent.PAGE_PREV)
                and int(getattr(self, "card_page_count", 1)) > 1):
            delta = (1 if decision.intent is intent_mod.Intent.PAGE_NEXT
                     else -1)
            self._drop_audio(path)
            if not App._card_turn_page(self, delta, now):
                self._voice_hint("已经是第一页啦" if delta < 0
                                 else "已经是最后一页啦")
            return

        self._drop_audio(path)
        transitions = self.machine.command(decision.intent.value, now)
        if transitions:
            self._handle_actions(transitions, now)

    def _handle_parent(self, decision: intent_mod.Decision, now: float):
        ok, prompt = self.parent_gate.check(decision.intent, now)
        if not ok:
            self._voice_hint(prompt)
            self._say_async(prompt)
            return
        if decision.intent is intent_mod.Intent.PARENT_MODE_ON:
            self.parent_mode = True
            self._voice_hint("家长模式：内容问答已限制")
            self._say_async("家长模式已打开")
            print("[voice] 家长模式开启")
            return
        if decision.intent is intent_mod.Intent.PARENT_MODE_OFF:
            self.parent_mode = False
            self._voice_hint("已退出家长模式，可以继续提问了")
            self._say_async("已退出家长模式")
            print("[voice] 家长模式关闭")
            return
        if decision.intent is intent_mod.Intent.PARENT_PAUSE:
            self._parent_muted = True
            # S3/S5/S7 走状态机的"暂停"（可恢复）；其他状态没有可恢复的讲述，
            # 直接停掉可能还在播的过渡语，避免家长说了静音却还有声音。
            if self.machine.state in (state.State.S3, state.State.S5, state.State.S7):
                self._handle_actions(self.machine.command("audio.pause", now), now)
            else:
                voice.stop()
            self.video.paused = True
            self._voice_hint("家长：已静音")
            print("[voice] 家长暂停/静音")
        elif decision.intent is intent_mod.Intent.PARENT_RESUME:
            self._parent_muted = False
            self.video.paused = False
            self._handle_actions(self.machine.command("audio.resume", now), now)
            self._voice_hint("家长：声音已打开")
            print("[voice] 家长恢复")
        elif decision.intent is intent_mod.Intent.PARENT_CALIBRATE:
            self._voice_hint("家长：开始重新标定，请把手移出光路")
            self.calib_wizard.start(now, calib_auto.CHECKER)
            print("[voice] 家长触发重标定")
        elif decision.intent is intent_mod.Intent.PARENT_EXIT:
            self._voice_hint("家长确认，正在退出")
            self._quit_requested = True
            print("[voice] 家长确认退出")

    def _adjust_voice(self, intent: intent_mod.Intent):
        """慢/快调语速（同步到能力层 TTS），大声/小声调播放总闸。

        都有界：语速 [VOICE_SPEED_MIN, MAX]、音量 [VOICE_VOL_MIN, MAX]，
        到顶/到底就不再变化。反馈短句本身即用新语速/新音量播出，孩子立刻听得出。
        """
        if intent is intent_mod.Intent.SLOWER:
            self._tts_speed = max(C.VOICE_SPEED_MIN,
                                  self._tts_speed - C.VOICE_SPEED_STEP)
            self.backend.set_tts_speed(self._tts_speed)
            self._voice_hint(C.VOICE_SLOWER_TEXT)
            self._say_async(C.VOICE_SLOWER_TEXT)
        elif intent is intent_mod.Intent.FASTER:
            self._tts_speed = min(C.VOICE_SPEED_MAX,
                                  self._tts_speed + C.VOICE_SPEED_STEP)
            self.backend.set_tts_speed(self._tts_speed)
            self._voice_hint(C.VOICE_FASTER_TEXT)
            self._say_async(C.VOICE_FASTER_TEXT)
        elif intent is intent_mod.Intent.LOUDER:
            voice.set_volume(voice.get_volume() + C.VOICE_VOL_STEP)
            self._voice_hint(C.VOICE_LOUDER_TEXT)
            self._say_async(C.VOICE_LOUDER_TEXT)
        elif intent is intent_mod.Intent.QUIETER:
            voice.set_volume(voice.get_volume() - C.VOICE_VOL_STEP)
            self._voice_hint(C.VOICE_QUIETER_TEXT)
            self._say_async(C.VOICE_QUIETER_TEXT)

    # --- 手指偏移校准 ---
    @staticmethod
    def _hand_pointing(hr) -> bool:
        """扶书的手不算指；只认食指伸出的 point/左右指。"""
        if hr is None:
            return False
        if bool(getattr(hr, "pointing", False)):
            return True
        return getattr(hr, "gesture", None) in ("point", "left", "right")

    def _offset_tip_cam(self, tip):
        """把相机指尖按 frame 偏移回正；偏移为零/无标定时原样返回。"""
        dx, dy = getattr(self, "finger_offset_px", (0.0, 0.0))
        if (tip is None or self.calib is None
                or (abs(dx) < 1e-6 and abs(dy) < 1e-6)):
            return tip
        p = self.calib.camera_to_frame([tip])[0]
        return tuple(self.calib.frame_to_camera(
            [(float(p[0]) - dx, float(p[1]) - dy)])[0])

    def _apply_finger_offset(self):
        """在 dwell_pos_px/last_tip 上扣掉手指固定偏移，光点与触控共用。"""
        dx, dy = getattr(self, "finger_offset_px", (0.0, 0.0))
        if (self.calib is None or self.dwell_pos_px is None
                or (abs(dx) < 1e-6 and abs(dy) < 1e-6)):
            return
        p = (self.dwell_pos_px[0] - dx, self.dwell_pos_px[1] - dy)
        self.dwell_pos_px = p
        try:
            self.last_tip = tuple(self.calib.frame_to_camera([p])[0])
        except Exception:                            # noqa: BLE001
            pass

    # --- 每帧信号 ---
    def _build_signals(self, now, hand_result, gesture, hand_checked=True):
        s = state.Signals()
        s.camera_lost = not self._camera_ok
        s.book_present = bool(self.obs and self.obs.found)
        s.book_area_ratio = self.obs.area_ratio if self.obs else 0.0
        # 遮挡去抖：暖色垫板会让 skin 掩膜在阈值附近逐帧抖动，直接透传会让
        # S0/S4 每秒刷几十次 occlusion.start/end，并反复冻结翻页判定。
        # 连续 3 帧才算进入（30 fps 约 100 ms），连续 3 帧未遮挡才算退出。
        raw_occ = bool(self.obs and self.obs.occluded)
        if raw_occ:
            self._occ_run += 1
            self._occ_clear = 0
        else:
            self._occ_clear += 1
            if self._occ_clear >= 3:
                self._occ_run = 0
        s.occluded = self._occ_run >= 3
        s.page_ready = self._page_ready_once
        s.page_same = self._page_same_once
        # 读后即清，而非帧末统一清：off 模式 _fallback_page / 缓存命中在
        # _handle_actions 里同步置位，若帧末才清，S2 下一帧永远读不到 page_ready
        # 而卡死。在消费点清掉既保留单帧边沿语义，又让同步产出活到下一帧。
        self._page_ready_once = False
        self._page_same_once = False
        # page_tracker 按 8 Hz 采样，obs 会连续多帧保持同一份快照；
        # page_changed 在这里按单帧边沿消费，只透出一次。
        s.page_changed = bool(self.obs and self.obs.page_changed
                              and self._page_changed_edge)
        self._page_changed_edge = False
        s.gesture = gesture
        s.lesson = self._lesson_on
        s.explore_ready = self._explore_ready
        # 握拳 = 退回上一层分支（只在探索态有效；S8 里会被"换了个手势"当作取消）
        s.branch_reverse = (gesture == "fist"
                            and self.machine.state == state.State.S7)
        # 设备是否正在出声：S6 的"要不要想象"要从提示播完才开始计时，
        # 否则整句话还没听完，6 s 确认窗口就过半了。
        s.speaking = bool(voice.short_playing() or voice.is_playing())

        # 标定漂移超限：指物整体会偏，先冻结指物，等人重标。
        # 不判 miss、不弹失败提示——这不是孩子的问题，是设备要修。
        drift = self.calib_drift_mm
        # 没有标定文件时按 README 约定「不做指尖定位」：否则 S4A 仍拿
        # 未补偿的相机像素去命中锚点，指哪读哪全靠运气。
        pointing_ok = (self.calib is not None
                       and not (drift is not None and drift > C.REPROJ_TOL_MM))

        # 指尖停留（需要标定：相机 → 幅面毫米）
        # 全页可交互：不再按上下缘分区。手的活动范围覆盖整本书，
        # 越靠近光轴手影与视差越小，所以 A/D 两个角反而比上缘中线更准。
        # 开机询问/手指校准没有书页，孩子只是把手指停在画面按钮/光点上，
        # 手势分类常给 none；这两段放宽为“任意手势都取食指尖”。
        any_tip = (getattr(self, "_max_gate", "done") == "ask"
                   or getattr(self, "finger_calib", None) is not None
                   and self.finger_calib.active)
        dwell = self.dwell.peek(now) if not hand_checked else None
        if not pointing_ok:
            self.dwell.reset()
            s.point_dwell = False
            self.dwell_fired = False
            self.dwell_progress = 0.0
            self.dwell_pos_px = None
            dwell = None
        if hand_checked and pointing_ok:
            if (hand_result is not None
                    and (any_tip or App._hand_pointing(hand_result))
                    and getattr(hand_result, "tip", None) is not None
                    and self.calib is not None):
                # 与检测块共用同一帧的滤波指尖（_tip_cam），last_tip/进度环/停留
                # 三点一致，孩子看到的环在哪、判定就在哪。
                tip = getattr(self, "_tip_cam", None) or hand_result.tip
                p = self.calib.finger_to_mm([tip])[0]
                pos_mm = (float(p[0]), float(p[1]))
                self.last_pos_mm = pos_mm
                dwell = self.dwell.update(pos_mm, now)
            else:
                # 手检测偶发漏帧不该清零停留：手指还停在那儿，只是这一帧没检出手。
                # 宽限内按 peek 推进进度（不清零、不触发），等下一帧检出手再兑现触发；
                # 持续漏检超过宽限才当真没手、复位。与相机单帧丢帧同一理念。
                recent = (now - self.last_hand_t) <= C.HAND_MISS_GRACE_S
                if recent and self.dwell.anchor is not None:
                    dwell = self.dwell.peek(now)
                    pos_mm = self.last_pos_mm   # 漏帧期间环停在最后已知指尖
                else:
                    self.last_pos_mm = None
                    pos_mm = None
                    tf = getattr(self, "tip_filter", None)   # stub 兼容
                    if tf is not None:
                        tf.reset()       # 手真走了，滤波状态不留到下一只手
                    dwell = self.dwell.update(None, now)
        s.point_dwell = bool(dwell and dwell.triggered)
        if s.point_dwell:
            # 停留刚兑现就把触点固化下来：孩子手指一抬，手检测下一帧可能
            # 就丢了，S4A 再去读 last_tip 会变成 None → 误判 point.miss，
            # 于是只会重复“点一点画面”而不回答。
            p_med = getattr(dwell, "point", None)
            if p_med is None:
                p_med = self.dwell.median_point()
            if (p_med is not None and self.calib is not None
                    and self.obs is not None and self.obs.quad is not None):
                cam = self.calib.mm_to_camera([p_med])[0]
                cam = self._offset_tip_cam(tuple(float(v) for v in cam))
                uv = page.camera_to_page(self.obs.quad, [cam])[0]
                self._dwell_uv = (float(uv[0]), float(uv[1]))
                self._dwell_t = now
                self._last_point_uv = self._dwell_uv
                self._last_point_t = now
        # 点击确认策略：hybrid（默认）= 捏合立即 + 停留兜底；dwell = 旧行为；
        # pinch = 只捏合。捏合触发后清掉停留计时，避免同一目标二次触发。
        press = bool(getattr(self, "_pinch_pressed", False))
        if C.POINT_CONFIRM == "dwell":
            press = False
        elif C.POINT_CONFIRM == "pinch":
            s.point_dwell = False
        s.point_press = press
        # S10 卡片与书页共用同一套确认：捏合/轻点在卡片上也要能点字。
        self._card_tap_edge = bool(press)
        self._pinch_pressed = False
        if press:
            self.dwell.reset()
            self.dwell_progress = 0.0
            play = getattr(self, "_play_sfx", None)
            if play is not None:
                play("tap", 0.9)
        elif dwell and dwell.triggered:
            play = getattr(self, "_play_sfx", None)
            if play is not None:
                play("click", 0.6)
        self.dwell_fired = bool(s.point_dwell)
        # 进度环位置：始终画在**指尖当前**位置，而不是起手锚点——
        # 手指微动时环跟着走，孩子才不会觉得"圈停在别处"。
        self.dwell_progress = dwell.progress if dwell else 0.0
        pos_mm = self.last_pos_mm if (not hand_checked or not pointing_ok) else pos_mm
        if pos_mm is None:
            self.dwell_pos_px = None
        else:
            k = C.PX_PER_M / 1000.0
            self.dwell_pos_px = (pos_mm[0] * k, pos_mm[1] * k)
        # 手指偏移校准：把“系统以为的指尖”扣掉固定偏移，光环和触控一起回正
        apply_off = getattr(self, "_apply_finger_offset", None)
        if apply_off is not None:
            apply_off()

        # 遮挡：连续 0.3 s 才算（手一晃而过不闪提示）
        if s.occluded:
            if self.occlude_since is None:
                self.occlude_since = now
        else:
            self.occlude_since = None

        # S4a：用进入时那只手的指尖判定锚点（漂移超限时暂停，避免误命中）
        if self.machine.state == state.State.S4A and pointing_ok:
            # 中位数投票触点：停留窗口 ~10+ 样本的逐轴中位数，当帧瞬时抖动/单帧
            # 误检不再直接决定命中点（POINTATLAS_POINT_MEDIAN=0 回滚当帧瞬时值）。
            tip_px = self.last_tip
            if C.POINT_DWELL_MEDIAN and self.dwell.fired and self.calib is not None:
                med = self.dwell.median_point()
                if med is not None:
                    tip_px = tuple(float(v) for v in self.calib.mm_to_camera([med])[0])
                    tip_px = self._offset_tip_cam(tip_px)
            if tip_px is not None and self.obs is not None and self.obs.quad is not None:
                uv = page.camera_to_page(self.obs.quad, [tip_px])[0]
            elif self._dwell_uv is not None and now - self._dwell_t <= 2.5:
                # 手已经抬起：用停留兑现那一刻固化的页坐标，别把“指过了”判成没指
                uv = self._dwell_uv
            else:
                uv = None
            if uv is not None:
                self._last_point_uv = (float(uv[0]), float(uv[1]))
                self._last_point_t = now
                radius_u = C.POINT_HIT_RADIUS_MM / (C.BOOK_W * 1000.0)
                radius_v = C.POINT_HIT_RADIUS_MM / (C.BOOK_H * 1000.0)
                hit = state.nearest_anchor(self.objects, float(uv[0]), float(uv[1]),
                                           radius_u, radius_v)
                if hit is None:
                    # 15 mm 锚点没命中不等于“没指”：退一步取四分之一页内最近
                    # 的对象；仍未命中则提交真实触点做局部 VLM，不再拿单锚点硬答。
                    hit = self._object_near(float(uv[0]), float(uv[1]))
                if hit is None and C.TOUCH_LOCAL_VLM:
                    hit = {"name": "", "desc": "", "kind": "region",
                           "source": "touch_vlm"}
                s.point_hit = hit is not None
                if hit is not None:
                    self.anchor = hit
                    self.anchor_uv = (float(uv[0]), float(uv[1]))
                    bbox = hit.get("bbox")
                    if bbox:
                        self.anchor_uv = (bbox[0] + bbox[2] / 2, bbox[1] + bbox[3] / 2)
                    # 角色活化：命中的若是页档案里的角色，登记动画状态（无 bbox 不画）
                    self._activate_char(hit, now)
                    if self.page_id:
                        # 指认是新一轮问答，先清掉上一轮答案，避免先播旧的
                        self._reset_answer()
                        _cname, _cvoice = self._char_route(hit)
                        self._submit("touch", self.backend.touch,
                                     self.page_id, *self.anchor_uv,
                                     usable_object_name(hit) or None,
                                     _cvoice)
            else:
                s.point_hit = False

        # TTS 播放结束
        if self.machine.state == state.State.S3:
            if not self._story_started:
                playlist = self._story_playlist()
                if playlist:
                    if not self.args.no_audio and not self._parent_muted:
                        voice.play(playlist[0])
                    self._story_i = 0
                    self._story_started = True
                    # 故事在第一位时立刻起算高亮；家长批注在前时，等批注播完、
                    # 故事真正开口那一刻才起算（否则光会提前跑完大半页）。
                    if playlist[0] == self.story_audio:
                        self._build_cues()
                else:
                    if self._story_no_audio_t is None:
                        self._story_no_audio_t = now
                    elif now - self._story_no_audio_t >= C.T_READY_COLLAPSE / 1000.0:
                        s.story_done = True
            else:
                # 暂停时 is_playing() 也是 False，不能把它当成"讲完了"
                if not voice.is_playing() and not self.machine.paused:
                    if not self._advance_story_segment():
                        s.story_done = True
                        # 讲述真正结束：开始计"多久没动静就该开口邀约"
                        if getattr(self, "lesson", None):
                            self.lesson.note_story_done(now)
        else:
            self._story_started = False
            self._story_no_audio_t = None

        if self.machine.state == state.State.S5:
            if self._answer_started:
                if not voice.is_playing() and not self.machine.paused:
                    # 分段续播：还有下一段就接着播，别把回答提前判成讲完。
                    if not self._advance_answer_segment(now):
                        s.answer_done = True
            elif self.answer_audio:
                playlist = self._answer_playlist()
                self._seg_i = 0
                self._seg_wait_t = None
                if not self.args.no_audio and not self._parent_muted:
                    voice.play(playlist[0] if playlist else self.answer_audio)
                self._answer_started = True
                # 端到端首声埋点：这里是孩子真正听到第一个字的时刻
                self._mark_first_audio(
                    getattr(self, "_answer_kind", "qa"), now)
            elif self._answer_received:
                # 本地一句话回答不经过能力层 answer_audio：TTS 还在生成或短句
                # 声道还在播时不能计超时，否则 800 ms 反馈上限会把回答从中间
                # 掐断（现场就是只听到“这是”，后半句没了）。
                if self._say_inflight > 0 or voice.short_playing():
                    self._answer_no_audio_t = None
                else:
                    # 结果到了但没有 TTS：把答案缩成一行提示，留一点阅读时间。
                    # 即使上一句问题提示还在屏上，也要用答案覆盖它——否则孩子
                    # 既听不到也看不到回答。
                    if self.answer_text and not getattr(
                            self, "_answer_hint_shown", False):
                        self._voice_hint(self.answer_text[:24])
                        self._answer_hint_shown = True
                    if self._answer_no_audio_t is None:
                        self._answer_no_audio_t = now
                    elif now - self._answer_no_audio_t >= C.T_FEEDBACK_MAX / 1000.0:
                        s.answer_done = True
            else:
                # 结果还没回来（ASR+LLM+TTS 常见 1–3s）：等 T_ANSWER_WAIT，
                # 不能沿用 0.8s 的反馈超时，否则答案还没到就退回 S4 了
                if self._answer_no_audio_t is None:
                    self._answer_no_audio_t = now
                    self._filler_played = False
                else:
                    # 等待语：静默超过阈值就先把"正在处理"说出来。
                    # 孩子判定"系统坏了"的阈值只有 1 秒，而这里平均要等 1.5–3 s。
                    # 只在主声道空闲时播（回答已经在播就别盖上去）。
                    if (C.QA_FILLER
                            and not getattr(self, "_filler_played", False)
                            and not voice.is_playing()
                            and not self._parent_muted
                            and not self.args.no_audio
                            and now - self._answer_no_audio_t
                            >= C.QA_FILLER_DELAY_MS / 1000.0):
                        self._filler_played = True
                        self._play_filler()
                    if now - self._answer_no_audio_t >= C.T_ANSWER_WAIT / 1000.0:
                        s.answer_done = True
        else:
            self._answer_started = False
            self._answer_no_audio_t = None

        # 提问优先：同一帧既检测到指物又有语音提问时，不能先切 S4A，
        # 否则 voice.start 被状态白名单丢掉，问答永远进不了 S5。
        if getattr(self, "_voice_question_pending", False):
            s.point_dwell = False
            s.point_press = False
            self._voice_question_pending = False
        # 按键说话：录音结束后置一次 voice_start，让状态机进 S5
        if self._ptt_voice_once:
            s.voice_start = True
            self._ptt_voice_once = False
        return s

    # --- 动作 ---
    def _play_sfx(self, name: str, volume: float = 1.0):
        """音效统一入口：测试替身/静音/素材缺失都静默跳过。"""
        board = getattr(self, "sfx", None)
        if board is None:
            return
        try:
            board.play(name, volume)
        except Exception as exc:                     # noqa: BLE001
            print(f"[sfx] 播放失败：{exc}")

    def _sfx_transition(self, reason: str):
        """状态迁移 → 语义音效；不改变状态机逻辑。"""
        reason = str(reason or "")
        if reason == "book.found":
            self._play_sfx("page", 0.9)
        elif reason == "page.changed":
            self._play_sfx("page", 0.7)
        elif reason in ("story.done", "answer.done"):
            self._play_sfx("success", 0.65)
        elif reason == "point.hit":
            self._play_sfx("success", 0.6)
        elif reason == "point.miss":
            self._play_sfx("soft", 0.6)
        elif reason == "point.feedback":
            self._play_sfx("click", 0.6)
        elif reason in ("explore.offer", "explore.start"):
            self._play_sfx("soft", 0.65)
        elif reason == "lesson.start":
            self._play_sfx("tap", 0.7)
        elif reason in ("lesson.close", "card.hide"):
            self._play_sfx("release", 0.6)

    def _handle_actions(self, transitions, now):
        tracker = getattr(self, "page_tracker", None)
        # 旧逻辑对**任何** transition 都 absorb：camera.lost、occlusion.start、
        # s4.idle 这类同状态且每帧重复的边沿会把窗口逐帧无限续期，随后
        # 1~2 s 内的真实翻页被 _remember() 吞掉（sim_camera full 23/27 复现）。
        # 现在只为真正切换状态的变化开窗口，并按投影幅度分层：
        # 识字卡开/收 = 整屏加光 → 长窗口；其余状态切换 → 短窗口。
        state_changes = [tr for tr in (transitions or []) if tr.src != tr.dst]
        if state_changes and tracker is not None:
            card_related = any(state.State.S10 in (tr.src, tr.dst)
                               for tr in state_changes)
            dur = C.PAGE_ABSORB_S if card_related else C.PAGE_ABSORB_LIGHT_S
            tracker.absorb(now, duration=dur)
        for tr in transitions:
            if tr.src != tr.dst or tr.reason not in ("",):
                print(f"[state] {tr.src.value} → {tr.dst.value}  ({tr.reason})")
            sfx = getattr(self, "_sfx_transition", None)
            if sfx is not None:
                sfx(tr.reason)
            # F02：S0 发现书 = 新一次阅读会话，必须在这里登记新页身份并作废
            # 上一轮快照。S0 不在 page.changed 的登记名单里，若只靠 S1 的
            # 拍照逻辑，"读 A → 拿走书 → 回 S0 → 放 B"会复用 A 的快照识别 B。
            # 只在这一个生命周期入口推进，避免 S0 条件与 S1 再推一次。
            if tr.reason == "book.found":
                self._note_page_change()
                # 新一次放书 = 新的阅读会话：页请求带上它，能力层按会话隔离
                # 本书前情/固定角色，避免上一本书（或上一轮误识别）串进这一页。
                self.book_session = f"live:{int(time.time() * 1000)}"
            # 护眼计时：进入阅读态起算一段连续阅读；回待机/进探索（书推走）清零。
            # 用目的态而非 reason 字符串判定，阅读态之间迁移不重置计时。
            if tr.dst in (state.State.S0, state.State.S6,
                          state.State.S7, state.State.S8):
                self._read_since = None
            elif tr.dst in (state.State.S1, state.State.S2, state.State.S3,
                            state.State.S4, state.State.S4A, state.State.S5,
                            state.State.S9, state.State.S10):
                if self._read_since is None:
                    self._read_since = now
            # 进入识字卡：不论语音"教我认字"还是 C 键，都把 lesson 信号闩住。
            # 否则语音入口下一帧 s.lesson=False，S10 立刻收卡（卡片一闪即逝）。
            if tr.dst == state.State.S10:
                self._lesson_on = True
            elif tr.src == state.State.S10:
                # 离开 S10 必须立刻清 lesson：否则同帧 _build_signals 仍读到 True，
                # S4 会马上又跳回 S10（语音"回去"退卡后卡片立刻复活）。
                self._lesson_on = False
            # 重新征询探索：清掉上一轮就绪标记，等新确认/新视频再置位。
            if tr.reason == "explore.offer":
                self._explore_ready = False
            # 读后开放小问题：故事讲完（S3→S4）轻声问一句，邀请孩子表达想法。
            # 非游戏化——不打分、不判对错；一次性，问过即清，翻页/降级都会重置。
            # 走短句独立声道，不冒充故事；孩子开口打断时 audio.stop 会一并停掉。
            if tr.reason == "story.done" and self.open_question:
                q = self.open_question
                self.open_question = ""
                self._voice_hint(q)
                self._say_async(q)
            # 认字不再随"讲完一页"自动弹出：孩子说"教我认字"或按 C 才进入，
            # 避免每翻一页都被卡片打断阅读节奏。
            for a in tr.actions:
                if a.kind == "audio.stop":
                    voice.stop()
                    self.video.paused = False
                elif a.kind == "audio.pause":
                    voice.pause()
                    if self.machine.state == state.State.S7:
                        self.video.paused = True
                elif a.kind == "audio.resume":
                    voice.resume()
                    self.video.paused = False
                elif a.kind == "audio.chime" and self.chime and not self.args.no_audio:
                    voice.play_short(self.chime, volume=0.5)
                elif a.kind == "audio.say":
                    text = a.data.get("text")
                    # 过渡语同样走最新的短句通道，避免和教程/回答叠音
                    if text:
                        self._say_async(text)
                    self._voice_hint(text)
                elif a.kind == "voice.say":
                    text = a.data.get("text")
                    self._voice_hint(text)
                    self._say_async(text)
                elif a.kind == "page.hint":
                    side = a.data.get("side", "right")
                    text = a.data.get("text") or "翻页吧"
                    self.page_hint = (side, now, text)
                    self._voice_hint(text)
                    # 讲读中只给箭头+文字，不插话打断故事
                    if not voice.is_playing():
                        self._say_async(text)
                elif a.kind == "story.replay":
                    self._story_started = False
                    self._story_no_audio_t = None
                elif a.kind == "answer.replay":
                    self._answer_started = False
                    self._answer_no_audio_t = None
                elif a.kind == "page.reload":
                    self._request_page()
                elif a.kind == "visual.corners":
                    self._request_page()
                elif a.kind == "explore.start":
                    self._start_explore()
                elif a.kind == "explore.play":
                    pass
                elif a.kind == "branch.play":
                    self._branch_play(a.data, now)
                elif a.kind == "branch.undo":
                    self._branch_undo(a.data)
                elif a.kind == "card.show":
                    self._make_card()
                elif a.kind == "visual.explore_keywords":
                    self.keyword_card_t = now
                    self.keyword_card_text = str(
                        a.data.get("text") or C.EXPLORE_KEYWORD_CARD)
                elif a.kind == "card.hide":
                    self.card_surf = None
                    self.card_ann = None
                    self.card_hit = None
                    App._card_reset_pages(self)
                    self.card_hidden_t = now

    def _eye_rest_check(self, now):
        """连续阅读满 T_EYE_REST_MS：在没播放声音的空档柔光+轻声提醒一次。

        提醒后重新起算，每 N 分钟一次；正在讲述/答问时不打断，等空档再提醒。
        柔光与音频解耦：no-audio / 家长静音时只亮柔光，不出声（_say_async 内部已守）。
        """
        if self._read_since is None:
            return
        if now - self._read_since < C.T_EYE_REST_MS / 1000.0:
            return
        if voice.is_playing():
            return
        self._read_since = now
        self._eye_rest_flash = now
        self._say_async(self._greet_rot.pick("eye_rest"))

    def _music_check(self):
        """氛围态轻背景乐：阅读/讲述/答问/识字态、TTS 出声、家长静音时一律停。

        默认开（POINTATLAS_MUSIC=0 回滚）：enabled=False 直接返回，不碰混音器、零开销。
        静音时也不调 is_playing()，避免 no-audio 下无谓初始化音频设备。
        """
        if not self.music.enabled:
            return
        st = self.machine.state
        ambient = st in (state.State.S0, state.State.S1,
                         state.State.S6, state.State.S7)
        muted = self._parent_muted or self.args.no_audio
        # 短句声道（陪伴回答/提示）也算"设备在说话"，否则垫乐会垫在它下面。
        tts = False if muted else (voice.is_playing() or voice.short_playing())
        self.music.update(ambient, tts, muted)

    def _make_card(self):
        """按安全区的真实像素重排注音卡，不再生成整幅画面后等比缩小。"""
        # 只认页面原文：LLM 改编故事可能整段跑题（实测英文书被编出兔子剧情），
        # 拿它做注音卡会把无关内容放大到整屏。原文为空才退回故事。
        text = (self.page_text or self.story or "").strip()
        if not text:
            # 没有文字就没有卡片：不能留一个全黑的"识字态"让孩子对着空白点。
            # 立刻退出识字态并说清楚原因，比静默 12 s 更有用。
            print("[card] 这一页还没有文字，先不出卡片")
            self._card_unavailable("这一页还没有文字，翻一页再学吧")
            return
        # 拼音卡只教汉字：正文里的纯英文/纯数字（英文对照、页码、编号）不注音、
        # 也不占格子，否则一张识字卡里混着 ABC 和 123，孩子分不清在学什么。
        text = re.sub(r"[A-Za-z0-9]+", " ", text).strip()
        if not re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", text):
            print("[card] 这一页没有可注音的汉字，先不出卡片")
            self._card_unavailable("这一页没有可以认的字，翻一页再学吧")
            return
        try:
            from backend.agents import pinyin_label

            sx, sy, sw, sh = self.renderer.safe_rect()
            # 现场要求：识字窗再宽 5%（仍居中，不越过投影清晰带），
            # 版式走 grid：压平原书换行，每行尽量多放字；一页放不下就分页。
            extra = int(sw * 0.05)
            card_size = (max(1, int(sw) + extra), max(1, int(sh)))
            pages, metrics = pinyin_label.grid_pages(text, card_size)
            if len(pages) > 1:
                # 多页才有左右翻页按钮：重排一次，给按钮留出两侧空档，
                # 字格不会压在按钮下面。
                pages, metrics = pinyin_label.grid_pages(
                    text, card_size,
                    side_pad=int(self.renderer.card_page_gutter()))
            self._card_pages = pages
            self._card_metrics = metrics
            self._card_page_size = card_size
            self._card_page_cache = {}
            self.card_page_count = len(pages)
            self.card_page_index = 0
            self._card_page_off = (sx - extra / 2.0, sy)
            App._card_show_page(self, 0)
            self._card_pos_px = None
            self._card_pos_t = 0.0
            self.card_shown_t = time.perf_counter()
            self.page_tracker.absorb(self.card_shown_t)
            ann = self.card_ann
            print(f"[card] 拼音教学卡片（{len(ann.glyphs)} 字，"
                  f"{len(ann.lines)} 行，汉字 {ann.font_size}px，"
                  f"{len(pages)} 页）")
        except Exception as exc:
            print(f"[card] 生成失败：{exc}")
            App._card_reset_pages(self)

    def _card_reset_pages(self):
        """收卡/换页时清空分页状态，避免残留上一页的字格与按钮。"""
        self._card_pages = None
        self._card_metrics = None
        self._card_page_cache = None
        self._card_page_size = None
        self.card_page_count = 1
        self.card_page_index = 0

    def _card_render_page(self, index: int):
        """渲染识字卡第 index 页（含显示缩放）；同一页只排一次，进页缓存。"""
        from PIL import Image

        from backend.agents import pinyin_label

        cache = self._card_page_cache
        if cache is not None and index in cache:
            return cache[index]
        ann = pinyin_label.render_grid(self._card_pages[index],
                                       self._card_page_size,
                                       self._card_metrics)
        img = pinyin_label.compose(Image.new("RGB", ann.size, (0, 0, 0)), ann)
        surf = pygame.image.frombuffer(img.convert("RGB").tobytes(),
                                       img.size, "RGB")
        target = (max(1, int(ann.size[0] * self.scale)),
                  max(1, int(ann.size[1] * self.scale)))
        if target == surf.get_size():
            # 常见现场是 1920×1080、scale=1：再 smoothscale 只是一次
            # 全卡拷贝，进卡瞬间白等；尺寸相同直接 convert()。
            surf = surf.convert()
        else:
            surf = pygame.transform.smoothscale(surf, target).convert()
        entry = (ann, surf)
        if cache is not None:
            cache[index] = entry
        return entry

    def _card_show_page(self, index: int):
        """切到某一页：换卡面、重置点字焦点，保留左右按钮状态。"""
        pages = self._card_pages or []
        if not pages:
            return
        index = max(0, min(int(index), len(pages) - 1))
        ann, surf = App._card_render_page(self, index)
        self.card_page_index = index
        self.card_ann = ann
        self.card_surf = surf
        self.card_hit = None
        self._card_focus = None
        self._card_read_last = None
        off = getattr(self, "_card_page_off", None)
        if off is not None:
            self._card_fit = (1.0, off[0], off[1])

    def _card_turn_page(self, delta: int, now: float) -> bool:
        """识字卡翻页：左右按钮、语音“下一页/上一页”共用。"""
        pages = self._card_pages or []
        if len(pages) <= 1:
            return False
        cur = int(self.card_page_index)
        nxt = max(0, min(cur + delta, len(pages) - 1))
        if nxt == cur:
            return False
        App._card_show_page(self, nxt)
        self._voice_hint(f"第 {nxt + 1}/{len(pages)} 页")
        self.machine.last_active = now
        return True

    def _card_unavailable(self, message: str):
        """这一页出不了识字卡：退出 S10 并说明原因，不留空白卡片态。"""
        self._lesson_on = False
        hint = getattr(self, "_voice_hint", None)
        if hint is not None:
            hint(message)
        say = getattr(self, "_say_async", None)
        if say is not None:
            say(message)

    def _card_tap(self, now):
        """S10：指尖点到某个字上就把它读出来。

        两条命中通道：
          1. 书页同一套停留/捏合边沿（dwell_fired / _card_tap_edge）；
          2. 卡片专用快速点字：指尖在同一格停 T_CARD_TAP_HOLD 即读。
        卡片铺满整屏、格子大，孩子多半是指一下就抬起，不能要求书页那种 1.2 s 长按。
        手检偶发漏帧（卡片很亮、手在光里）不能清掉焦点，否则计时永远攒不满。
        """
        if self.card_ann is None or not self.card_surf:
            return
        k, cx, cy = self._card_fit
        # 卡片光标优先用"任意手势的食指尖"（手检时刷新）；手检间隙回落到书页
        # 停留光标。旧实现只认书页那套 pointing 光标，孩子戳卡片常常没有光标。
        pos = getattr(self, "_card_pos_px", None)
        if (pos is None
                or now - getattr(self, "_card_pos_t", 0.0) > 0.6):
            pos = self.dwell_pos_px
        if pos is None:
            # 这一帧没手：保留焦点继续计时（漏帧不清零）
            return
        # 左右翻页按钮优先于字格：只有多页卡才有按钮
        renderer = getattr(self, "renderer", None)
        multi = int(getattr(self, "card_page_count", 1) or 1) > 1
        side = renderer.card_page_hit(pos) if (renderer is not None
                                               and multi) else None
        if side is not None:
            App._card_page_press(self, side, now)
            return
        g = App._card_glyph_near(self, (pos[0] - cx) / k, (pos[1] - cy) / k)
        if g is None:
            self._card_focus = None
            return
        # 同格防抖：停留边沿在个别帧会连续两帧为真（实测 80 ms 内读两遍），
        # 一次指字只读一遍，过了防抖窗口再点才重新读。
        key = (g.char, g.box)
        last = getattr(self, "_card_read_last", None)
        if (last is not None and last[0] == key
                and now - last[1] < C.T_CARD_TAP_HOLD / 1000.0):
            return
        self._card_read_last = (key, now)
        edge = bool(self.dwell_fired or getattr(self, "_card_tap_edge", False))
        if edge:
            self._card_focus = ((g.char, g.box), now, True)
            App._read_card_glyph(self, g, now)
            return
        focus = getattr(self, "_card_focus", None)
        if focus is None or focus[0] != (g.char, g.box):
            # 新格子：重新计时；同一格读过一次后，要等手指移开再读
            self._card_focus = ((g.char, g.box), now, False)
            return
        if focus[2]:
            return
        if now - focus[1] >= C.T_CARD_TAP_HOLD / 1000.0:
            self._card_focus = (focus[0], focus[1], True)
            App._read_card_glyph(self, g, now)

    def _card_page_press(self, side: str, now: float):
        """手指停在左/右翻页按钮上：停留或轻点都翻一页，到头给一句提示。"""
        key = ("page", side)
        last = getattr(self, "_card_read_last", None)
        if (last is not None and last[0] == key
                and now - last[1] < C.T_CARD_TAP_HOLD / 1000.0):
            return
        edge = bool(self.dwell_fired or getattr(self, "_card_tap_edge", False))
        focus = getattr(self, "_card_focus", None)
        if not edge:
            if focus is None or focus[0] != key:
                self._card_focus = (key, now, False)
            return
        self._card_read_last = (key, now)
        self._card_focus = None
        delta = 1 if side == "next" else -1
        if not App._card_turn_page(self, delta, now):
            self._voice_hint("已经是第一页啦" if delta < 0 else "已经是最后一页啦")

    def _card_glyph_near(self, x, y):
        """卡片局部坐标 → 命中的字格：格内直接命中，格子缝隙吸附最近一格。

        孩子指在两个字中间、或格边留白处时，差几毫米就完全没反应会被当成
        "坏了"。吸附范围限制在半格多一点，指到卡片空白区仍然不触发。
        """
        ann = self.card_ann
        if ann is None:
            return None
        g = ann.glyph_at(x, y)
        if g is not None:
            return g
        glyphs = getattr(ann, "glyphs", None) or []
        best, best_d = None, None
        for gg in glyphs:
            gx, gy, gw, gh = gg.box
            dx = max(gx - x, 0.0, x - (gx + gw))
            dy = max(gy - y, 0.0, y - (gy + gh))
            d2 = dx * dx + dy * dy
            if best_d is None or d2 < best_d:
                best, best_d = gg, d2
        if best is None:
            return None
        # 吸附上限 ≈ 半格：指在卡片空白处（远离任何字）仍然不读
        gx, gy, gw, gh = best.box
        limit = max(40.0, min(gw, gh) * 0.55)
        return best if best_d <= limit * limit else None

    def _read_card_glyph(self, g, now):
        """读出一个注音字：高亮 + 生词本 + 一句“这是…的…”带读 + 一句解释。"""
        self.card_hit = (g.char, g.box, now)
        # 点字反馈：提示行显示“字 + 拼音”，让孩子能对照着看，而不是只听到声音
        self._voice_hint(f"{g.char} {g.pinyin}" if g.pinyin else g.char)
        # 生词本：把点读过的字收进本地文件（纯文件、无 GPU；失败不影响朗读）
        try:
            from backend.agents import vocab
            vocab.add(g.char, pinyin=g.pinyin or "", page_id=self.page_id or "")
        except Exception as exc:
            print(f"[vocab] 收藏失败：{exc}")
        # 点字算一次交互：刷新空闲计时（卡片不再自动收，只有长时间完全无交互才回待机）
        self.machine.last_active = now
        # 不单读字/拼音：用“这是中间的中，读音叫做中。”把字放进词里带读，
        # 多音字也由词锁音；解释排在句式之后，字典未命中时后台生成、回来再补念。
        self._dict_char = g.char
        self._say_queue.clear()
        self._say_wait_t = None
        gap = float(getattr(C, "CARD_REPEAT_GAP", 0.7))
        sentence = g.char
        spoken = g.char
        try:
            from backend.agents import pinyin_label
            context = self.page_text or self.story or ""
            sentence = (pinyin_label.lesson_sentence(
                g.char, g.pinyin or "", context) or g.char)
            spoken = pinyin_label.lesson_speech(
                g.char, g.pinyin or "", context) or sentence
        except Exception as exc:
            print(f"[card] 识字话术生成失败：{exc}")
        say = getattr(self, "_say_async", None)
        if say is not None:
            say(spoken)
            expl = self._char_expl.get(g.char)
            if expl:
                self._say_queue.append((expl, gap))
            else:
                App._request_explain(self, g.char)

        print(f"[card] 点字朗读：{g.char}"
              f"（拼音 {g.pinyin or '—'}，话术 {sentence}）")

    def _request_explain(self, char: str):
        """后台取一句解释：本地字典命中毫秒级返回，缺失时后端生成并落盘。"""
        backend = getattr(self, "backend", None)
        fetch = getattr(backend, "dict_explain", None)
        submit = getattr(self, "_submit", None)
        if fetch is None or submit is None:
            return
        pending = getattr(self, "_dict_pending", None)
        if pending is None:
            pending = self._dict_pending = set()
        if char in pending:
            return
        pending.add(char)

        def job(ch=char):
            try:
                return ch, (fetch(ch) or "")
            except Exception as exc:
                print(f"[dict] 解释获取失败：{str(exc)[:80]}")
                return ch, ""

        submit("dict", job, track=False)

    def _on_explain(self, payload):
        """字典解释回来：缓存；仍是当前点中的字、还在卡片里才排进朗读队列。"""
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        ch, text = payload
        pending = getattr(self, "_dict_pending", None)
        if pending is not None and ch:
            pending.discard(ch)
        prev = self._char_expl.get(ch, "") if ch else ""
        if ch and text:
            self._char_expl[ch] = text
        if not text or ch != self._dict_char:
            return
        if getattr(self.machine, "state", None) != state.State.S10:
            return
        if prev or any(t == text for t, _ in self._say_queue):
            return                     # 这个字已经排过解释：晚到的重复结果不念
        self._say_queue.append((text, float(getattr(C, "CARD_REPEAT_GAP", 0.7))))

    def _drain_say_queue(self, now):
        """按序念排队短句：上一句真正播完、且间隔到了才念下一句。

        点字“读三遍”靠这里制造停顿：实测本机 TTS 把"布。布。布。"连成一串，
        句内标点的空档不到 0.2 s，孩子听不出是读了三遍。
        """
        q = getattr(self, "_say_queue", None)
        if not q:
            self._say_wait_t = None
            return
        if self._say_inflight > 0 or voice.short_playing():
            self._say_wait_t = None
            return
        text, gap = q[0]
        if gap > 0:
            if self._say_wait_t is None:
                self._say_wait_t = now + gap
                return
            if now < self._say_wait_t:
                return
        q.pop(0)
        self._say_wait_t = None
        self._say_async(text)

    def _draw_card_cursor(self, now, hold: float = 0.6):
        """识字卡常驻指尖光标：只加光的小圆环，让孩子看见"我指到哪了"。

        旧实现只有在指物手势成立时才出现进度环，卡片上戳一下往往什么都不显示，
        孩子会以为系统没反应。这里用任意手势的食指尖画一个稳定光标。
        """
        pos = getattr(self, "_card_pos_px", None)
        if pos is None or now - getattr(self, "_card_pos_t", 0.0) > hold:
            pos = self.dwell_pos_px
        if pos is None:
            return
        k = self.scale
        cx = self.origin[0] + pos[0] * k
        cy = self.origin[1] + pos[1] * k
        r = max(10, int(22 * k))
        ring = pygame.Surface((r * 2 + 6, r * 2 + 6))
        ring.fill((0, 0, 0))
        pygame.draw.circle(ring, (170, 140, 70), (r + 3, r + 3), r,
                           max(2, int(3 * k)))
        pygame.draw.circle(ring, (255, 236, 190), (r + 3, r + 3),
                           max(2, int(4 * k)))
        # 停留进度：同一格外圈补一段暖光弧，孩子能看见“再停一下就读”。
        focus = getattr(self, "_card_focus", None)
        if focus and not focus[2]:
            p = min(1.0, max(0.0, (now - focus[1])
                              / (C.T_CARD_TAP_HOLD / 1000.0)))
            if p > 0.03:
                pygame.draw.arc(ring, (255, 196, 96),
                                pygame.Rect(3, 3, r * 2, r * 2),
                                math.pi / 2 - 2 * math.pi * p,
                                math.pi / 2, max(2, int(3 * k)))
        self.screen.blit(ring, (int(cx) - r - 3, int(cy) - r - 3),
                         special_flags=pygame.BLEND_RGB_ADD)

    def _draw_card_hit(self, now, hold: float = 1.2):
        """读到的那个字外面画一圈暖白光环，1.2 s 渐隐（加色，不盖住字形）。"""
        if not self.card_hit:
            return
        ch, box, t = self.card_hit
        age = now - t
        if age > hold:
            self.card_hit = None
            return
        k = self.scale
        fk, fx, fy = self._card_fit
        box = (fx + box[0] * fk, fy + box[1] * fk, box[2] * fk, box[3] * fk)
        cx = self.origin[0] + (box[0] + box[2] / 2) * k
        cy = self.origin[1] + (box[1] + box[3] / 2) * k
        r = max(12, int(max(box[2], box[3]) * 0.62 * k))
        # 预乘 RGB 的加色环（与 glow.py 同口径）：只加光、不盖字形。淡出靠缩放
        # RGB 而非 alpha——BLEND_RGB_ADD 忽略 alpha，用 alpha 淡出会失效。
        fade = max(0.0, 1 - age / hold) * (220 / 255.0)
        ring = pygame.Surface((r * 2 + 8, r * 2 + 8))
        ring.fill((0, 0, 0))
        col = (int(255 * fade), int(246 * fade), int(210 * fade))
        pygame.draw.circle(ring, col, (r + 4, r + 4), r, max(2, int(3 * k)))
        self.screen.blit(ring, (int(cx) - r - 4, int(cy) - r - 4),
                         special_flags=pygame.BLEND_RGB_ADD)

    # --- 页面请求生命周期（R02） ---
    def _note_page_change(self):
        """物理翻页：先登记新版本，让在途旧请求的结果立即过期。

        这是**唯一**递增 _page_epoch 的地方。旧请求完成时只释放自己的执行槽，
        不得更新 page_id / objects / story / ready，也不得清掉新页的 pending。
        """
        self._page_epoch += 1
        self._session_t0 = time.perf_counter()
        self._page_next = None
        self._page_last_snapshot = None
        self._page_snapshot_version = -1
        # 新页档案未就绪前，旧页 ID/故事/锚点一律失效（硬规则 2）。
        self.page_id = ""
        self.objects = []
        self.characters = []
        self.char_anim = None
        self._char_burst_key = None
        self.story = ""
        self.page_text = ""
        self.open_question = ""
        self.story_audio = None
        self._page_ready_once = False
        self._page_same_once = False
        # 旧页的指物锚点/页坐标不能留到新页。
        self.anchor = None
        self.anchor_uv = None
        self._last_point_uv = None
        self._last_point_t = 0.0
        print(f"[page] 物理翻页 → version {self._page_epoch}")

    def _capture_page_snapshot(self):
        """固定本次提交的图像，后台不得再读会变化的 last_warped。

        B02：新会话（book.found / 翻页）开始后，只接受本会话内、当前有效且
        清晰的观测帧；旧 tracker 的 last_warped（上一本书）不满足条件，
        宁可返回 None 等下一帧，也不把 A 的图当 B 提交。
        """
        now = time.perf_counter()
        img = None
        obs = self.obs

        def _valid(value):
            # 测试替身/旧实现可能返回 Mock 等非图像，必须当无图处理。
            return value if isinstance(value, np.ndarray) and value.size else None

        # 多帧清晰度：优先从最近稳定帧挑最清晰的一帧（默认 select）。
        if (C.CAPTURE_FUSION != "off"
                and hasattr(self.page_tracker, "snapshot_best")):
            try:
                img = _valid(self.page_tracker.snapshot_best(
                    not_before=self._session_t0))
            except Exception as exc:                 # noqa: BLE001
                print(f"[page] 多帧选帧失败，回退当帧：{exc}")
        if img is None and (obs is not None and getattr(obs, "found", False)
                and not getattr(obs, "occluded", False)
                and not getattr(obs, "blurry", False)
                and now - self._last_frame_t <= 0.5):
            img = _valid(getattr(obs, "warped", None))
        if img is None:
            try:
                img = self.page_tracker.snapshot(
                    not_before=self._session_t0)
            except TypeError:
                # 兼容旧 tracker/测试替身：无新鲜度参数时不回落到旧图之外。
                img = self.page_tracker.snapshot()
                if (getattr(self.page_tracker, "last_warped_t", 0.0) or 0.0) \
                        < self._session_t0:
                    img = None
            # 无论 tracker 是否实现 not_before，都再校验一次观测时间：
            # 测试替身/旧实现可能忽略参数，不能因此把旧图当新图（B02）。
            obs_t = getattr(self.page_tracker, "last_warped_t", None)
            if obs_t is not None and obs_t < self._session_t0:
                img = None
        if img is None:
            return None
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / f"page_{int(time.time()*1000)}.jpg"
        page.save_image(img, path)
        return str(path)

    def _start_page_request(self, path: str, version: int):
        """提交一个页面请求；同一时刻只允许一个在途请求。"""
        if version != self._page_epoch or self._page_inflight:
            if version == self._page_epoch:
                self._page_next = (path, version)
                self._page_pending = True
            return
        self._page_last_snapshot = path
        self._page_snapshot_version = version
        # 翻回去/换回旧书：本地 dHash 命中就直接恢复，省掉一次 VLM+TTS 等待。
        h = page.hash_image_file(path)
        if h:
            cached = self.page_store.get(h)
            if cached is not None:
                self._page_pending = False
                self._apply_profile(cached)
                return
        self._page_inflight = True
        self._page_pending = True
        session = getattr(self, "book_session", "")
        if not session:
            # 极端路径（跳过 S0→S1 直接请求页）也要有隔离身份，绝不回落
            # 能力层的"最近一本书"猜测。
            session = f"live:{int(time.time() * 1000)}"
            self.book_session = session
        self._submit("page", self.backend.process_page_full, path, session)

    def _dispatch_pending_page(self):
        """旧请求释放后，派发最新待处理快照（只保留一个，避免无界队列）。"""
        if self._page_inflight:
            return
        if self._page_next is None:
            self._page_pending = False
            return
        path, version = self._page_next
        self._page_next = None
        if version != self._page_epoch:
            self._page_pending = False
            return
        self._start_page_request(path, version)

    def _request_page(self):
        if self.backend.mode == "off":
            self._fallback_page()
            return
        # 已有在途请求：只登记最新快照（B 在跑时看到 C、D，只留 D）。
        if self._page_inflight:
            if self._page_snapshot_version != self._page_epoch:
                path = self._capture_page_snapshot()
                if path is not None:
                    self._page_next = (path, self._page_epoch)
                    self._page_snapshot_version = self._page_epoch
                    self._page_pending = True
            return
        # 已有待处理快照：优先派发，避免重复拍照。
        if self._page_next is not None:
            path, version = self._page_next
            self._page_next = None
            if version == self._page_epoch:
                self._start_page_request(path, version)
                return
        # 同一页重试（S1/S2 等待超时）：复用上次快照，不反复读帧。
        if (self._page_snapshot_version == self._page_epoch
                and self._page_last_snapshot):
            self._start_page_request(self._page_last_snapshot,
                                     self._page_epoch)
            return
        path = self._capture_page_snapshot()
        if path is None:
            return
        self._page_snapshot_version = self._page_epoch
        self._page_last_snapshot = path
        self._start_page_request(path, self._page_epoch)

    def _start_explore(self):
        # 先把分支树建好：即使视频/能力层不可用，S7 的左右分支也有旁白可讲
        self.branches = explore.build_tree(self.objects, self.story)
        self.branch = self.branches.root
        if not self.args.explore_video or self.backend.mode == "off":
            # 无视频：分支树已同步建好，静态粒子+旁白即就绪，立刻可进 S7。
            # 演示无 GPU 也要走完探索，不能卡在 S6 等一个不会来的视频。
            self._explore_ready = True
            return
        self._explore_ready = False
        img = self.page_tracker.snapshot()
        if img is None:
            # 拿不到画面同样回落静态分支，避免 S6 永久等待
            self._explore_ready = True
            return
        self._scene_video(img, self.branch.prompt)

    def _scene_video(self, img, prompt: str):
        """把一张画面 + 一句提示交给能力层生成探索场景视频。"""
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / f"explore_{int(time.time()*1000)}.jpg"
        page.save_image(img, path)
        self._submit("scene", self.backend.scene_video, path, prompt)

    def _branch_play(self, data, now):
        """分支选定：切到该节点，重播视频/粒子，并把旁白读出来。"""
        path = explore.parse_path(data.get("path"))
        node = self.branches.node(path)
        self.branch = node
        if self.video is not None and self.video.cap is not None:
            self.video.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        self._say_async(node.caption)
        if self.args.explore_video and self.backend.mode != "off":
            img = self.page_tracker.snapshot()
            if img is not None:
                self._scene_video(img, node.prompt)
        print(f"[branch] 进入 {node.id}：{node.title}")

    def _branch_undo(self, data):
        """反向手势：退回父分支（路径为空就是回到故事开场）。"""
        path = explore.parse_path(data.get("path"))
        node = self.branches.node(path)
        self.branch = node
        self._say_async(node.caption)
        if self.video is not None and self.video.cap is not None:
            self.video.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        undone = data.get("undone")
        print(f"[branch] 撤销 {undone or '—'} → {node.id}：{node.title}")

    # --- 标定 ---
    def _apply_calibration(self, cal):
        """一键标定成功：立刻生效，并清掉漂移告警/重排自检。"""
        self.calib = cal
        self.calib_drift_mm = None
        self.page_tracker.set_roi_from_calib(cal)
        self.drift.reset()
        self.drift.schedule(time.perf_counter())
        print(f"[calib] 已应用：残差 {cal.residual_mm:.2f} mm")

    def _on_drift(self, mm: float):
        """漂移自检结果：超限就暂停指物并在投影上提示重标。"""
        over = mm > C.REPROJ_TOL_MM
        self.calib_drift_mm = mm if over else None
        if over:
            print(f"[calib] ⚠️ 漂移 {mm:.1f} mm 超限：已暂停指物，按 K 重标")

    def _page_diag(self, obs, now: float):
        """POINTATLAS_PAGE_DIAG=1 时落逐帧帧差/阈值，并定时存矫正页图。

        除帧差外还记录吸收窗、连续计时与投影状态，用于把"投影变化 → flip
        → 相机帧差 → 吸收结束 → page.changed"严格对齐。提示状态取自上一帧
        渲染（本帧 draw 尚未执行），正好对应相机此刻看到的光；只记布尔与
        数值，不记儿童 ASR 原文。
        """
        if self._page_diag_fp is None or obs is None:
            return
        tracker = self.page_tracker
        absorb_until = float(getattr(tracker, "_absorb_until", 0.0))
        change_since = getattr(tracker, "_change_since", None)
        absorb_last_t = getattr(tracker, "absorb_last_t", None)
        hold = C.VOICE_HINT_MS / 1000.0
        hint_visible = Renderer._voice_hint_visible(self, now)
        hint_age = now - getattr(self, "voice_hint_t", 0.0)
        elapsed = now - getattr(self, "onboard_t", 0.0)
        onboard_visible = (0.0 <= elapsed <= C.VOICE_ONBOARD_S
                           and self.machine.state != state.State.S10)
        card_shown = getattr(self, "card_shown_t", None)
        card_hidden = getattr(self, "card_hidden_t", None)
        def num(v):
            # 诊断字段只写数值：测试替身/未初始化时可能是 Mock 或 None，
            # 不能让 trace 因为一个非数值字段整行写不出去。
            return float(v) if isinstance(v, (int, float)) else None

        rec = {"t": round(now, 3), "state": self.machine.state.value,
               "found": bool(obs.found), "diff": num(obs.page_diff),
               "diff_c": num(getattr(tracker, "last_diff_center", None)),
               "occl_c": num(getattr(tracker, "last_center_occlusion", None)),
               "thr": num(tracker.page_threshold),
               "changed": bool(obs.page_changed),
               "occluded": bool(obs.occluded), "blurry": bool(obs.blurry),
               "area_m2": round(obs.area_m2, 5),
               "quad": (np.asarray(obs.quad).round(1).tolist()
                        if obs.quad is not None else None),
               "in_absorb": now < absorb_until,
               "absorb_left": round(max(0.0, absorb_until - now), 3),
               "absorb_rev": int(getattr(tracker, "absorb_rev", 0)),
               "absorb_age": (round(now - absorb_last_t, 3)
                              if absorb_last_t is not None else None),
               "change_age": (round(now - change_since, 3)
                              if change_since is not None else None),
               "feat_inl": num(getattr(tracker, "last_feature_inliers", None)),
               "hint_visible": bool(hint_visible),
               "hint_fading": bool(hint_visible
                                   and (hold - hint_age) < C.VOICE_HINT_FADE_S),
               "onboard_visible": bool(onboard_visible),
               "onboard_fading": bool(
                   onboard_visible
                   and (C.VOICE_ONBOARD_S - elapsed) < C.VOICE_ONBOARD_FADE_S),
               "card": self.card_surf is not None,
               "card_age": (round(now - card_shown, 3)
                            if card_shown is not None else None),
               "card_hidden_age": (round(now - card_hidden, 3)
                                   if card_hidden is not None else None)}
        self._page_diag_fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._page_diag_fp.flush()
        if obs.warped is None:
            return
        if obs.page_changed or now - self._page_diag_last_img > 2.0:
            self._page_diag_last_img = now
            tag = "chg" if obs.page_changed else "ok"
            cv2.imwrite(str(self._page_diag_dir / f"page_{now:.1f}_{tag}.png"),
                        obs.warped)

    # --- 开机 Max 试用模式询问 ---
    def _set_gate_vad(self, on: bool):
        """询问期间放宽 VAD 最短语音，接住孩子只答一个“要”。"""
        seg = getattr(getattr(self, "listener", None), "segmenter", None)
        if seg is None:
            return
        try:
            seg.min_speech_s = (C.MAX_GATE_MIN_SPEECH_S if on
                                else C.ALWAYS_ON_MIN_SPEECH_S)
        except Exception:
            pass

    def _max_gate_remaining(self, now: float) -> float:
        t0 = self._max_gate_t0
        if t0 is None:
            return C.MAX_TRIAL_ASK_S
        return max(0.0, C.MAX_TRIAL_ASK_S - (now - t0))

    def _max_gate_resolve(self, now: float, accept: bool):
        """回答开机询问；问句还在播时先记下选择，播完再生效。

        否则提问会被"开启语/欢迎词"拦腰切断：用户听到的是一半问题加一句
        "你好呀"，根本不知道自己在回答什么。
        """
        if self._max_gate != "ask":
            return
        if voice.is_playing() or voice.short_playing():
            if self._max_gate_pending is None:
                self._max_gate_pending = accept
                print(f"[max] 已选{'进入' if accept else '跳过'}，等提问播完再生效")
            return
        self._apply_max_gate(now, accept)

    def _apply_max_gate(self, now: float, accept: bool):
        if self._max_gate != "ask":
            return
        self._max_gate = "done"
        self._max_gate_pending = None
        self._max_gate_left = 0.0
        self._set_gate_vad(False)
        print(f"[max] 开机询问 → {'进入' if accept else '跳过'}")
        if accept:
            res = self.backend.set_max_trial(True)
            if res and res.get("enabled"):
                self._say_async(C.VOICE_MAX_ACK)
                # 已经说了开启语，就不再叠一遍欢迎词
                self._start_after_boot(now, say_welcome=False)
                return
            print(f"[max] 开启失败：{(res or {}).get('reason') or '能力层未连接'}")
            self._say_async("云端暂时连不上，我先用本地的本领陪你读")
        else:
            # 后端进程可能还开着上一轮投影留下的 Max：跳过时必须显式关掉，
            # 否则"跳过"之后仍按云端口径烧钱。
            self.backend.set_max_trial(False)
        self._start_after_boot(now)

    def _start_after_boot(self, now: float, say_welcome: bool = True):
        """开机询问结束后：欢迎词 / 手指校准 / 交互教程（沿用旧开机节奏）。"""
        self._boot_quiet = True
        finger_due = (tutorial_mod.should_finger_calib()
                      and self.calib is not None)
        if finger_due:
            self._finger_calib_start_at = now + C.UI_BOOT_S
            return
        if tutorial_mod.should_auto_start():
            self._tutorial_start_at = now + C.UI_BOOT_S
            return
        if C.GUIDE_V2 and say_welcome:
            self._say_async(C.VOICE_WELCOME)

    def _max_gate_voice(self, text: str, path, now: float):
        """开机询问的语音回答：先判否定，“不要”里的“要”不能算同意。"""
        t = intent_mod.normalize(text)
        no = any(k in t for k in ("不要", "不想", "不用", "不进", "不必",
                                  "跳过", "算了", "否", "no"))
        yes = any(k in t for k in ("要", "进", "开启", "试用", "max",
                                   "好", "可以", "行", "想进", "试试"))
        try:
            playing = bool(voice.is_playing() or voice.short_playing())
        except Exception:
            playing = False
        # 提问 TTS 还在播时，长句多半是扬声器自己的回声；但孩子常听到
        # 半句就答“要/不要”，这种很短又明确的回答要接住（先记下，
        # _max_gate_resolve 会等提问播完再生效）。
        clean = t.strip("。！？!? ，,、")
        short_answer = clean in (
            "要", "好", "可以", "行", "进", "进入", "开启", "开启吧",
            "要进", "想进", "想进入", "试试", "max",
            "不要", "不用", "不用了", "不进", "不想", "跳过", "算了")
        # 长句不替孩子作答：现场日志里提问尾音被 ASR 成 24 字，含“不要”，
        # 直接把询问答成了“跳过”。只接受短而明确的回答。
        clear = short_answer or (
            len(t) <= 12 and (no or yes)
            and not any(k in t for k in ("吗", "怎么", "什么", "说“")))
        if playing and not short_answer:
            self._drop_audio(path)
            return
        self._drop_audio(path)
        if clear and no:
            print(f"[max] 语音回答（{len(text)} 字）→ 跳过")
            self._max_gate_resolve(now, False)
            return
        if clear and yes:
            print(f"[max] 语音回答（{len(text)} 字）→ 进入")
            self._max_gate_resolve(now, True)
            return
        if playing:
            return
        line = "想进入就说“要”，不想就说“不要”"
        self._voice_hint(line)
        self._say_async(line)

    def _max_gate_tick(self, now: float):
        """每帧推进开机询问：倒计时、手指点按钮、超时按跳过。"""
        if self._max_gate != "ask":
            return
        if self._max_gate_pending is not None:
            # 选择已记下：等提问播完立刻生效，不再接受新的输入。
            if not (voice.is_playing() or voice.short_playing()):
                self._apply_max_gate(now, self._max_gate_pending)
            return
        self._max_gate_left = self._max_gate_remaining(now)
        if voice.is_playing() or voice.short_playing():
            # 问句还在播：手指/超时都先不判，避免截断自己的提问。
            return
        # 刚出现 1.5 s 内不接受手指：开机瞬间手指常还停在书位上，
        # 停留边沿会落在按钮框里，等于替用户"点了进入"。
        armed = (self._max_gate_t0 is not None
                 and now - self._max_gate_t0 >= 1.5)
        pos = getattr(self, "dwell_pos_px", None)
        if armed and self.dwell_fired and pos is not None:
            hit = self.renderer.max_prompt_hit(pos)
            if hit is not None:
                self._max_gate_resolve(now, hit == "enter")
                return
        if self._max_gate_left <= 0:
            self._max_gate_resolve(now, False)

    def _loop_error(self, where: str, exc: Exception, now: float):
        """主循环单点异常：限流打印，不改状态，下一帧继续跑。"""
        self._loop_err_n += 1
        if now - self._loop_err_t >= 5.0:
            self._loop_err_t = now
            print(f"[loop] {where} 异常（累计 {self._loop_err_n} 次）：{exc!r}")

    # --- 主循环 ---
    def run(self) -> int:
        mode_tip = {"ptt": "空格键说话", "wake": "唤醒词模式",
                    "always": "常开模式"}.get(self.voice_mode, "空格键说话")
        print(f"[main] 运行中：ESC/Q 退出，K 现场标定（Shift+K 用 ArUco），"
              f"语音输入={mode_tip}")
        # V2：开机主动欢迎，告诉孩子把书放好就能一起读（不再被动等书）。
        # _say_async 自带 no_audio / 静音 / 离线守卫。
        # 先问一句 Max 试用模式：不开就问欢迎词，开了就用云端 dpsk + 一条 5 s 动画。
        if self._max_gate == "ask":
            self._max_gate_t0 = time.perf_counter()
            self._set_gate_vad(True)
            self._say_async(C.VOICE_MAX_ASK)
        else:
            self._start_after_boot(time.perf_counter())
        running = True
        while running:
            now = time.perf_counter()
            if self._quit_requested:
                running = False
                break
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    if e.key in (pygame.K_ESCAPE, pygame.K_q):
                        if self.calib_wizard.active:
                            self.calib_wizard.cancel()
                        elif self.tutorial.active:
                            self.tutorial.stop()
                            print("[tutorial] 已跳过，按 T 可重新学习")
                        else:
                            running = False
                    elif e.key == pygame.K_y and self._max_gate == "ask":
                        self._max_gate_resolve(now, True)
                    elif e.key == pygame.K_n and self._max_gate == "ask":
                        self._max_gate_resolve(now, False)
                    elif e.key == pygame.K_t:
                        self.tutorial.start(now)
                        print("[tutorial] 重新开始交互教程")
                    elif e.key == pygame.K_f:
                        self.tutorial.stop(completed=False)
                        if self.finger_calib.start(self, now):
                            print("[finger] 重新校准手指偏移")
                    elif e.key == pygame.K_n and self.tutorial.active:
                        self.tutorial.next(now)
                    elif e.key == pygame.K_k:
                        # Shift+K 用 ArUco（抗遮挡备选）；默认棋盘格精度更高
                        method = (calib_auto.ARUCO
                                  if pygame.key.get_mods() & pygame.KMOD_SHIFT
                                  else calib_auto.CHECKER)
                        self.calib_wizard.start(now, method)
                    elif (e.key == pygame.K_SPACE
                          and (self.args.ptt or self.voice_mode == "ptt")):
                        self._start_ptt()
                    elif e.key == pygame.K_c:
                        # 认字：S4 → S10 出教学卡片；S10 里再按一次收回
                        self._lesson_on = not (self.machine.state == state.State.S10)
                elif (e.type == pygame.KEYUP and e.key == pygame.K_SPACE
                      and (self.args.ptt or self.voice_mode == "ptt")):
                    self._stop_ptt()

            # 开机询问还没答：暂停页识别与状态机，等回答（超时自动跳过）。
            gate_active = self._max_gate == "ask"

            # 标定向导占用画面：这段时间不做页/手检测，抓帧由向导自己 read
            if self.calib_wizard.active:
                try:
                    cal = self.calib_wizard.tick(now, self.camera)
                except Exception as exc:
                    self._loop_error("calib_wizard", exc, now)
                    cal = None
                if cal is not None:
                    self._apply_calibration(cal)
                self.screen.fill((0, 0, 0))
                try:
                    self.calib_wizard.draw(self.screen, self.origin, now)
                    pygame.display.flip()
                except Exception as exc:
                    self._loop_error("calib_draw", exc, now)
                self.clock.tick(60)
                continue

            # 漂移自检：全黑背景上投四个白点，同样暂停正常管线，
            # 否则白点会被当成书页内容，误触发翻页。
            if self.drift.due(now, self.calib):
                self.drift.start(now, self.calib)
            if self.drift.active:
                try:
                    mm = self.drift.tick(now, self.camera, self.calib)
                except Exception as exc:
                    self._loop_error("drift", exc, now)
                    mm = None
                if mm is not None:
                    self._on_drift(mm)
                self.screen.fill((0, 0, 0))
                try:
                    self.drift.draw(self.screen, self.origin)
                    pygame.display.flip()
                except Exception as exc:
                    self._loop_error("drift_draw", exc, now)
                self.clock.tick(60)
                continue

            try:
                ok, frame, _ = self.camera.read()
            except Exception as exc:
                ok, frame = False, None
                self._loop_error("camera.read", exc, now)
            self._camera_ok = ok and frame is not None
            if not self._camera_ok:
                self._cam_fail_n += 1
                # 单帧丢帧（USB 抖动/驱动偶发）不清停留进度：否则孩子手指稳稳
                # 指着，每掉一帧就得从头再停 T_POINT_DWELL，永远指不中。只有持续
                # 掉线（≥3 帧≈100ms）才清指尖与停留，恢复后不拿旧位置误命中。
                if self._cam_fail_n >= 3:
                    self.dwell.reset()
                    self.last_tip = None
                if self._cam_fail_n >= 15 and now - self._cam_retry_t >= 2.0:
                    self._cam_retry_t = now
                    print("[camera] 连续读帧失败，尝试重连…")
                    try:
                        # 非阻塞：DSHOW 打开可能卡数秒，放后台线程别冻住投影
                        self.camera.reopen_async()
                    except Exception as exc:
                        self._loop_error("camera.reopen", exc, now)
            else:
                self._cam_fail_n = 0
            # R03：每帧消费重连结果。旧实现只在本帧读取失败时轮询，
            # 后台已换好句柄、下一帧读取成功时完成状态会永远留在旧分支。
            try:
                done, reopened = self.camera.poll_reopen()
                if done and reopened:
                    print(f"[camera] 重连成功 index={self.camera.index}")
                    self._cam_fail_n = 0
            except Exception as exc:
                self._loop_error("camera.reopen", exc, now)
            hand_result = None
            hand_checked = False
            gesture = None
            page_fresh = False
            if ok and frame is not None:
                self._last_frame_t = now
                try:
                    # 页请求进行中时，投影上的“正在翻开新的一页”动画会落在
                    # 书页上；相机把它当真页差，会反复请求同一页。加载期间
                    # 持续吸收投影变化，并用长尾覆盖动画淡出。
                    if (getattr(self, "_page_inflight", False)
                            or getattr(self, "_page_pending", False)
                            or self.machine.state in (state.State.S4A,
                                                      state.State.S5)):
                        # 指物/回答期间，投影的光标光圈 + 孩子手臂阴影会落在
                        # 书页上，帧差与页图哈希都够“像翻页”，会把正在回答的
                        # 这一页误判成新页并丢弃 touch 结果。交互态持续吸收，
                        # 等离开 S4A/S5 后再恢复翻页判定（尾部再覆盖 1 s 淡出）。
                        self.page_tracker.absorb(now, duration=C.PAGE_ABSORB_S)
                    if self.obs is None or now >= self._page_track_next_t:
                        self._page_track_next_t = now + 1.0 / 8.0
                        self.obs = self.page_tracker.update(
                            frame, now, hand_bbox=self._last_hand_bbox,
                            hand_present=self._last_hand_bbox is not None)
                        page_fresh = True
                        # 新一轮采样：允许本帧（或下一帧）透出翻页边沿一次。
                        self._page_changed_edge = True
                        self._page_diag(self.obs, now)
                except Exception as exc:
                    self._loop_error("page_tracker", exc, now)
                # R02：物理翻页必须先登记新版本，再处理 listener 与异步结果。
                # 否则 B 在途时翻到 C，C 的 page_changed 在 S1/S2 被忽略，
                # B 的结果回来就会被当成当前页。S1/S2 也在这里排队。
                if (page_fresh and not gate_active
                        and self.obs is not None and self.obs.page_changed
                        and self.machine.state in (
                            state.State.S1, state.State.S2, state.State.S3,
                            state.State.S4, state.State.S4A,
                            state.State.S5)):
                    self._note_page_change()
                    try:
                        self._request_page()
                    except Exception as exc:
                        self._loop_error("page.request", exc, now)
                # 想象模式（S6–S9）书已推走、obs.found=False，但分支导航全靠
                # 左右/握拳手势：不能把手检测门控在"找到书"上，否则探索里手势全失效。
                exploring = self.machine.state in (
                    state.State.S6, state.State.S7,
                    state.State.S8, state.State.S9)
                # 注音卡 S10 也必须跑手检测：卡片盖在书页上时书轮廓常常检不到，
                # 若沿用"有书才检测"，孩子点卡片会完全没反应（现场复现）。
                card_mode = self.machine.state == state.State.S10
                # 开机询问 / 手指校准 / 交互教程都发生在"还没放书"的 S0：
                # 旧门控只认"找到书"，这三段的手指输入全部收不到，表现为
                # "手指停在按钮上没反应"。它们都按幅面坐标工作，不需要书页。
                guide_mode = (gate_active or self.finger_calib.active
                              or self.tutorial.active)
                if (((self.obs and self.obs.found) or exploring or card_mode
                     or guide_mode)
                        and now >= self._hand_next_t):
                    self._hand_next_t = now + 1.0 / 10.0
                    hand_checked = True     # 这一帧真的跑过检测，"没手"才是真的没手
                    try:
                        hand_result = self.hand_tracker.detect(frame)
                    except Exception as exc:
                        self._loop_error("hand.detect", exc, now)
                        hand_result = None
                    if hand_result is not None:
                        self._last_hand_bbox = hand_result.bbox
                        # 识字卡：任意手势都取食指尖做光标。孩子多半是"戳一下"，
                        # 手势分类不一定给 point；只认 point 会让卡片完全点不中。
                        if card_mode:
                            try:
                                # 用当帧指尖（不是上一帧的 pointing 滤波值）：
                                # 漏帧时 _tip_cam 可能是旧的，光标会跳到旧位置。
                                tip = (float(hand_result.tip[0]),
                                       float(hand_result.tip[1]))
                                tip = self._offset_tip_cam(tip)
                                p = self.calib.finger_to_mm([tip])[0]
                                kk = C.PX_PER_M / 1000.0
                                self._card_pos_px = (float(p[0]) * kk,
                                                     float(p[1]) * kk)
                                self._card_pos_t = now
                            except Exception:
                                self._card_pos_px = None
                        if self._hand_pointing(hand_result):
                            # One Euro 指尖滤波（POINTATLAS_TIP_FILTER=0 回滚原始值）：
                            # 静止时强平滑压住 ONNX 逐帧抖动，快速移动时低延迟跟上。
                            tip_cam = (self.tip_filter.update(hand_result.tip[0],
                                                              hand_result.tip[1], now)
                                       if C.TIP_FILTER else hand_result.tip)
                            self._tip_cam = tip_cam
                            # 捏合/轻点：MediaPipe 给 pinch 比值；旧 ONNX/肤色为 None。
                            pin = getattr(hand_result, "pinch", None)
                            self._pinch_pressed = bool(
                                self.pinch.update(pin, now).pressed)
                            # 存"补偿后"的指尖：S4A 命中测试与进度环必须用同一点，
                            # 否则孩子看到环在 A 处、判定却发生在偏 10 mm 的 B 处。
                            self.last_tip = (self.calib.finger_to_camera([tip_cam])[0]
                                             if self.calib is not None else tip_cam)
                            self.last_hand_t = now
                        else:
                            # 扶书/抓书的手：不产生光标、不判停留、不判捏合；
                            # 手势仍保留给探索态左右/握拳分支使用。
                            self._tip_cam = None
                            self._pinch_pressed = False
                            self.pinch.update(None, now)
                            self.last_tip = None
                        stable = self.gesture_hold.update(hand_result.gesture, now)
                        # 只把"刚稳定下来"的那一帧当手势边沿：保持同一个手势
                        # 不会每帧都触发，否则 S7 会一直往里切分支、握拳会一路退到底。
                        if stable is not None and stable != self._gesture_prev:
                            gesture = stable
                        self._gesture_prev = stable
                    else:
                        self._last_hand_bbox = None
                        self._tip_cam = None
                        self._pinch_pressed = False
                        self._card_pos_px = None
                        self.pinch.update(None, now)
                        self.gesture_hold.update(None, now)
                        self._gesture_prev = None
                elif not exploring and not (self.obs and self.obs.found):
                    # 书不在画面里：不能继续沿用上一帧的手 bbox 去证明"手还压着
                    # 书页"，否则肤色垫板会把书页四角永久冻结（无书自激环：
                    # 找书→书放好了→想去想象 无限循环）。
                    self._last_hand_bbox = None
                    self._tip_cam = None
                    self.last_tip = None
                    self._pinch_pressed = False
                    self._card_pos_px = None
                    self.pinch.update(None, now)
                    self.gesture_hold.update(None, now)
                    self._gesture_prev = None

            try:
                # 监听器 drain 自身异常不能连带跳过异步结果消费：否则
                # _page_inflight 会永远留在 true，页面卡死但画面还在跑。
                try:
                    self._poll_listener(now)
                except Exception as exc:
                    self._loop_error("listener", exc, now)
                self._drain_results(now)
                self._drain_say_queue(now)
                signals = self._build_signals(now, hand_result, gesture, hand_checked)
                self._update_low_conf(now)
                # 角色活化状态：状态机推进前先收敛（离开阅读态要立刻收光）
                self._update_char_anim(now)
                self._update_read_along(now)
                self._maybe_ask(now)
                # 开机第一句没说完前先不推进状态机：不打断自己的开场白。
                boot_speaking = (not gate_active and self._boot_quiet
                                 and (voice.is_playing() or voice.short_playing()
                                      or self._say_inflight > 0))
                if not boot_speaking:
                    self._boot_quiet = False
                if gate_active:
                    # 开机询问期间只推进询问本身：书页识别/状态机/教程全部等回答。
                    self._max_gate_tick(now)
                    transitions = []
                elif boot_speaking:
                    transitions = []
                else:
                    transitions = self.machine.tick(signals, now) or []
                if transitions:
                    self._handle_actions(transitions, now)
                self._publish_live(now)
                start_f = getattr(self, "_finger_calib_start_at", None)
                if start_f is not None and now >= start_f:
                    self._finger_calib_start_at = None
                    if not self.finger_calib.start(self, now):
                        if tutorial_mod.should_auto_start():
                            self._tutorial_start_at = now + 0.5
                if self.finger_calib.active:
                    if self.finger_calib.update(self, now):
                        if tutorial_mod.should_auto_start():
                            self._tutorial_start_at = now + 0.6
                start_at = getattr(self, "_tutorial_start_at", None)
                # 开机语没说完不自动开教程：教程第一句会直接把它顶掉
                # （现场："Max 试用模式开启啦"只响了 0.8 s）。
                if (start_at is not None and now >= start_at
                        and not self.finger_calib.active and not boot_speaking):
                    self._tutorial_start_at = None
                    self.tutorial.start(now)
                self.tutorial.update(self, now, signals, transitions)
            except Exception as exc:
                # 单帧异常不该让投影黑屏；记录后下一帧继续
                self._loop_error("state-machine", exc, now)

            # 离开 S10 就收回卡片并复位按键状态，避免立刻又跳回 S10
            if self.machine.state == state.State.S10:
                self._in_card = True
                self._card_tap(now)
            elif self._in_card:
                self._in_card = False
                self._lesson_on = False
                self._say_queue.clear()
                self._say_wait_t = None
                self._dict_char = ""
                self.card_surf = None
                self.card_ann = None
                self.card_hit = None
                App._card_reset_pages(self)
                self.card_hidden_t = now
                self.page_tracker.absorb(now)

            # 护眼休息：连续阅读满时长，在讲述空档柔光+轻声提醒（不打断故事）
            try:
                self._eye_rest_check(now)
            except Exception as exc:
                self._loop_error("eye_rest", exc, now)

            # 背景乐：只在非阅读氛围态轻放，TTS/静音即停（默认开，POINTATLAS_MUSIC=0 回滚）
            try:
                self._music_check()
            except Exception as exc:
                self._loop_error("music", exc, now)

            # S1/S2 里档案请求失败/太慢时重试，避免卡死在发现书或翻页等待
            # （R02：翻页后是 S2 在等新档案，不能只重试 S1）。
            if (self.machine.state in (state.State.S1, state.State.S2)
                    and not self._page_pending
                    and now - self._page_retry_t >= 1.0):
                self._page_retry_t = now
                self._request_page()

            t_render = time.perf_counter()
            try:
                self.renderer.draw(self, now)
                if self._max_gate == "ask":
                    self.renderer.draw_max_prompt(self, now)
                guide_active = (self.finger_calib.active
                                or self.tutorial.active
                                or self.calib_wizard.active
                                or self.drift.active)
                if (self.machine.state == state.State.S10
                        and self.card_surf is not None
                        and not guide_active):
                    _, cx, cy = self._card_fit
                    self.screen.blit(self.card_surf,
                                     (int(self.origin[0] + cx * self.scale),
                                      int(self.origin[1] + cy * self.scale)))
                    # 标题/操作提示画在卡面之上，否则会被卡顶裁掉
                    self.renderer.draw_card_overlay(self, now)
                    self._draw_card_cursor(now)
                    self._draw_card_hit(now)
                pygame.display.flip()
            except Exception as exc:
                self._loop_error("render", exc, now)
                self.screen.fill((0, 0, 0))
                pygame.display.flip()

            # 帧预算落地：单帧渲染超 16 ms 时限流打印，现场可据此调光效/降采样，
            # 而不是让 130 ms 的闭环预算只停留在 config 里。
            render_ms = (time.perf_counter() - t_render) * 1000.0
            if render_ms > C.BUDGET_RENDER_MS:
                self._slow_render_n = getattr(self, "_slow_render_n", 0) + 1
                if self._slow_render_n % 30 == 1:
                    print(f"[perf] 渲染 {render_ms:.1f} ms 超预算 "
                          f"{C.BUDGET_RENDER_MS} ms（累计 {self._slow_render_n} 帧）")

            if now - self._fps_t >= 0.5:
                self.fps = self.clock.get_fps()
                self._fps_t = now

            self.clock.tick(60)

        if self.listener is not None:
            self.listener.stop()
            self.listener = None
        # 取消排队中的页/语音任务：否则关窗后线程池还在等后端超时（最长 120 s），
        # 进程看起来“关了但没退”。已在跑的任务由后端超时兜底。
        pool = getattr(self, "_job_pool", None)
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        voice.stop()
        self.video.stop()
        # POINTATLAS_PAGE_DIAG=1 时打开的 trace.jsonl：显式关闭，避免缓冲丢尾部
        if self._page_diag_fp is not None:
            try:
                self._page_diag_fp.close()
            except Exception:
                pass
            self._page_diag_fp = None
        if self.camera is not None:
            self.camera.release()
        pygame.quit()
        return 0

    # --- 按键说话 ---
    def _start_ptt(self):
        if self.args.no_audio:
            return
        # 按住键会触发系统按键重复：已经在录音就不再 restart，
        # 否则每次重复都会清空缓冲区、把前面录到的话丢掉（R08）。
        if self._ptt_active:
            return
        if self._ptt is None:
            self._ptt = voice.Recorder()
        if not self._ptt.available:
            print("[voice] 未安装 sounddevice，无法按键说话")
            return
        try:
            self._ptt.start()
        except Exception as exc:
            self._ptt_active = False
            print(f"[voice] 录音启动失败：{exc}")
            return
        self._ptt_active = True
        self._ptt_t0 = time.perf_counter()
        try:
            # 按键说话即"抢麦"：先暂停正在播的讲述/回答，否则扬声器的声音会灌进
            # 麦克风，ASR 识别到设备自己的讲述（自问自答）。用暂停而非停止——孩子
            # 说"继续"还能续播；置 _paused 守住 story_done/answer_done，等 ASR 结果
            # 再决定 resume 还是 voice.interrupt。
            if voice.is_playing():
                voice.pause()
                self.machine.set_paused(True)
                if self.machine.state == state.State.S7:
                    self.video.paused = True
            print("[voice] 录音中…")
        except Exception as exc:
            print(f"[voice] 暂停旧播放失败（录音继续）：{exc}")

    def _stop_ptt(self):
        # 幂等：空格 KEYUP 重发/从未成功启动时直接忽略，不重复收尾。
        if not self._ptt_active or self._ptt is None:
            self._ptt_active = False
            return
        self._ptt_active = False
        # F11：先记下本次 PTT 区间（无论落盘成败），供重叠剔除使用。
        end_t = time.perf_counter()
        start_t = getattr(self, "_ptt_t0", None) or end_t
        self._ptt_t0 = None
        intervals = getattr(self, "_ptt_intervals", None)
        if intervals is None:
            intervals = []
            self._ptt_intervals = intervals
        intervals.append((start_t, end_t))
        self._ptt_intervals = intervals[-4:]
        ptt = self._ptt
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            path = CACHE / f"voice_{int(time.time()*1000)}.wav"
            ptt.stop_to_file(path)
            # 麦克风被占用/启动失败会写出 0 帧 wav；送进 ASR 只会得到
            # "我没听清"，还白等一次网络往返。直接丢弃并提示下一句可继续。
            try:
                import soundfile as sf
                frames = sf.info(str(path)).frames
            except Exception:
                frames = 1
            if frames <= 0:
                print(f"[voice] 录音为空，跳过 ASR：{path}")
                self._drop_audio(path)
                return
            print(f"[voice] 录音结束 {path}")
            # 先只识别，再决定是"指令"还是"提问"：指令不必等 LLM+TTS
            self._submit_voice(path, direct=True)
        except Exception as exc:
            # 停止/落盘失败也必须回到可再次按键的状态（active 已在上方清掉）。
            print(f"[voice] 录音停止失败：{exc}")


# ============================================================
# 离线干跑
# ============================================================

def dry_run() -> int:
    """不碰相机/显示器/后端，跑一遍 S0–S9，验证迁移与动作。"""
    m = state.StateMachine(now=0.0)
    print("== PointAtlas 状态机干跑 ==")

    def step(t, **kwargs):
        trs = m.tick(state.Signals(**kwargs), now=t)
        for tr in trs:
            acts = ",".join(a.kind for a in tr.actions) or "-"
            print(f"  t={t:5.2f}s  {tr.src.value:>3} → {tr.dst.value:<3}  "
                  f"{tr.reason:<18} [{acts}]")

    def cmd(name, t):
        for tr in m.command(name, now=t):
            acts = ",".join(a.kind for a in tr.actions) or "-"
            print(f"  t={t:5.2f}s  {tr.src.value:>3} → {tr.dst.value:<3}  "
                  f"{tr.reason:<18} [{acts}]")

    step(0.00, book_present=True)
    step(0.35, book_present=True)
    step(0.50, book_present=True, page_ready=True)
    step(0.55, book_present=True)              # S2 → S4：先问"要我讲这一页吗"
    cmd("confirm.accept", 0.60)                # 孩子同意 → S3
    step(3.00, book_present=True, story_done=True)
    step(4.00, book_present=True, point_dwell=True)
    step(4.10, book_present=True, point_hit=True)
    step(6.00, book_present=True, answer_done=True)
    # 书推走后要稳定 T_BOOK_GONE 才问"要去想象吗"。干跑按配置自适应：
    # legacy(1000ms) 与 GUIDE_V2(3000ms) 走同一序列，只是绝对时刻不同。
    gone0 = 7.10
    gone1 = gone0 + C.T_BOOK_GONE / 1000.0 + 0.10
    step(gone0, book_present=False)
    step(gone1, book_present=False)
    if C.EXPLORE_CHILD_INITIATED:
        # 2026-11-18 新默认：书推走不再自动邀约，孩子说关键词才进 S6。
        cmd("explore.start", gone1)
    else:
        # 回滚路径：书推走先问"要去想象吗"，孩子确认后启动。
        step(gone1, book_present=False)
        cmd("confirm.accept", gone1 + 0.10)
    step(gone1 + 0.30, book_present=False, explore_ready=True)
    step(gone1 + 0.80, book_present=False, gesture="right")
    step(gone1 + 2.10, book_present=False)
    step(gone1 + 2.80, book_present=True)
    step(gone1 + 3.40, book_present=True)
    step(gone1 + 3.90, book_present=True)

    print(f"== 共 {len(m.history)} 次迁移 ==")
    expect = [state.State.S0, state.State.S1, state.State.S2, state.State.S4,
              state.State.S3, state.State.S4, state.State.S4A, state.State.S5,
              state.State.S4, state.State.S6, state.State.S7, state.State.S8,
              state.State.S7, state.State.S9, state.State.S4]
    actual = [state.State.S0] + [t.dst for t in m.history]
    if actual != expect:
        print(f"❌ 序列不符：\n  期望 {[s.value for s in expect]}\n"
              f"  实际 {[s.value for s in actual]}")
        return 1
    print("✅ 状态序列正确")
    return 0


# ============================================================
# 入口
# ============================================================

_MUTEX_HANDLE = None


def _acquire_single_instance() -> bool:
    """Windows 命名互斥：同一会话只允许一个投影端实例。

    两个 app.main 同时跑会各自开教程/主循环，扬声器里就是两段语音。
    互斥由系统持有，进程崩溃也会自动释放；无法创建互斥时不阻断启动。
    """
    global _MUTEX_HANDLE
    if not hasattr(ctypes, "windll"):
        return True
    try:
        handle = ctypes.windll.kernel32.CreateMutexW(
            None, False, "Local\\PointAtlasProjectorInstance")
        if not handle:
            return True
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            ctypes.windll.kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:                                # noqa: BLE001
        return True


def _release_single_instance():
    global _MUTEX_HANDLE
    if _MUTEX_HANDLE is None:
        return
    try:
        ctypes.windll.kernel32.CloseHandle(_MUTEX_HANDLE)
    except Exception:                                # noqa: BLE001
        pass
    _MUTEX_HANDLE = None


def main(argv=None) -> int:
    harden_stdio()
    ap = argparse.ArgumentParser(description="PointAtlas 投影端主循环")
    ap.add_argument("--display", type=int, default=1, help="显示器索引")
    ap.add_argument("--camera", type=int, default=1, help="相机索引")
    ap.add_argument("--calib", default=None, help="calib.json 路径")
    ap.add_argument("--backend", default="auto",
                    choices=["auto", "http", "direct", "off"])
    ap.add_argument("--dry-run", action="store_true", help="离线状态机自检")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--ptt", action="store_true",
                    help="空格键按键说话（--voice-mode ptt 时默认开启）")
    ap.add_argument("--voice-mode", default="always",
                    choices=["ptt", "wake", "always"],
                    help="语音输入模式：always 常开 VAD（默认，孩子直接说）/ "
                         "wake 唤醒词 / ptt 空格键（仅调试用，孩子不会按键）")
    ap.add_argument("--wake-word", default=None,
                    help="唤醒词，多个用逗号分隔（默认取 config.VOICE_WAKE_WORDS）")
    ap.add_argument("--explore-video", action="store_true",
                    help="探索态请求生成视频（慢，默认粒子占位）")
    ap.add_argument("--no-lesson", action="store_true",
                    help="讲完一页不自动出拼音教学卡片（仍可按 C）")
    ap.add_argument("--allow-multiple", action="store_true",
                    help="调试用：允许多个投影端实例同时运行")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args(argv)

    if a.dry_run:
        return dry_run()

    if not a.allow_multiple:
        # 重开就生效：先把上一个投影端结束掉（含 venv 启动器），再抢单实例互斥。
        # 现场常见"改了代码重开，旧窗口还占着相机/投影"，新进程只能报错退出。
        kill_stale_siblings(("app.main", "_run_projector"),
                            label="投影端进程")
        for _ in range(10):
            if _acquire_single_instance():
                break
            time.sleep(0.2)
        else:
            print("[main] 已有投影端实例在运行：请先退出旧窗口（ESC/Q），"
                  "或加 --allow-multiple 调试")
            return 2

    try:
        app = App(a)
    except Exception as exc:
        print(f"[main] 启动失败：{exc}")
        _release_single_instance()
        return 1
    try:
        return app.run()
    finally:
        _release_single_instance()


if __name__ == "__main__":
    sys.exit(main())
