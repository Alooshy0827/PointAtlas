"""S0–S10 交互状态机（纯逻辑，不依赖相机/窗口/模型）。

状态迁移见 README.md §7：
  S0 待机 → S1 发现书 → S2 页确认 → S3 讲述 ⇄ S4 待指物 ⇄ S5 答问
  合书推走 → S6 入探索 → S7 探索中 ⇄ S8 选择 → 书回来 → S9 返回 → S4
  S10 拼音卡片（"教我认字/学拼音"进入）

设计约束：
  - 本模块只接收“已经判定好的布尔/枚举信号”，自己做计时与优先级；
  - 所有时间单位是秒，时间戳必须由调用方用 time.perf_counter() 传入；
  - 不 import pygame / cv2 / backend，便于离线单测（tests/test_state.py）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

from . import config as C


class State(str, Enum):
    S0 = "S0"   # 待机
    S1 = "S1"   # 发现书
    S2 = "S2"   # 页确认
    S3 = "S3"   # 讲述
    S4 = "S4"   # 待指物
    S4A = "S4a"  # 指认反馈
    S5 = "S5"   # 答问
    S6 = "S6"   # 进入探索
    S7 = "S7"   # 探索中
    S8 = "S8"   # 探索选择
    S9 = "S9"   # 返回阅读
    S10 = "S10"  # 拼音教学卡片（讲完一页 / 孩子要认字时）


@dataclass
class Signals:
    """一帧的输入信号。所有“稳定”判定都在上游完成。"""

    book_present: bool = False       # 画面里有书
    book_area_ratio: float = 0.0     # 书面积 / 画面面积，用于骤减判定
    occluded: bool = False           # 手掌遮挡，冻结页识别
    page_ready: bool = False         # 页档案已返回
    page_same: bool = False          # 与上一页相同
    page_changed: bool = False       # 翻页且已稳定 T_PAGE_STABLE
    point_dwell: bool = False        # 指尖停留已满
    point_press: bool = False        # 捏合/轻点确认（MediaPipe pinch）
    point_hit: bool | None = None    # S4a 的判定结果：True 命中 / False 未命中
    voice_start: bool = False        # 检测到儿童开口
    speaking: bool = False           # 设备正在出声（提问还没播完时不能开始倒计时）
    story_done: bool = False         # 讲述 TTS 播完
    answer_done: bool = False        # 回答 TTS 播完
    gesture: str | None = None       # open / fist / left / right / both
    explore_ready: bool = False      # 探索场景就绪
    branch_reverse: bool = False     # S8 反向手势撤销
    lesson: bool = False             # 认字：讲完一页 / 孩子按键要注音卡
    camera_lost: bool = False


@dataclass(frozen=True)
class Action:
    """给渲染/音频/网络层的指令。kind 用点号分层，data 为附加参数。"""

    kind: str
    data: dict = field(default_factory=dict)


@dataclass
class Transition:
    src: State
    dst: State
    reason: str
    actions: list[Action] = field(default_factory=list)
    at: float = 0.0


class PromptRotator:
    """提示语轮换：每类按池顺序取下一条，不连续重复。

    GUIDE_V2=0 或池只有一条时恒取第 0 条（== 旧固定文案），保证可整体回滚。
    轮换状态按状态机实例隔离，离线单测可确定性复现。
    """

    def __init__(self):
        self._last: dict[str, int] = {}

    def pick(self, kind: str) -> str:
        pool = C.PROMPT_POOLS.get(kind) or [""]
        if not C.GUIDE_V2 or len(pool) == 1:
            return pool[0]
        idx = (self._last.get(kind, -1) + 1) % len(pool)
        self._last[kind] = idx
        return pool[idx]


class StateMachine:
    def __init__(self, now: float | None = None):
        self._now = time.perf_counter() if now is None else now
        self.state = State.S0
        self.state_t0 = self._now
        self.last_active = self._now
        self.history: list[Transition] = []

        # 书的出现/离开计时
        self._book_since: float | None = None
        self._book_absent_since: float | None = None
        self._occluded_prev = False

        # 各状态的“只触发一次”标记
        self._s1_timeout = False
        self._s4_prompted = False
        self._explore_placeholder = False
        self._paused = False
        self._branch_side: str | None = None
        # 讲故事不是默认行为：None 未表态 / True 要听 / False 不听。
        # 每次重新放书（S0 发现书）重置，所以"开始阅读问一次"是按一本书算的。
        self.story_pref: bool | None = None
        self._story_asked = False
        # 书推走后先问"要不要想象"，只有明确同意才启动生成。
        self._explore_asked = False
        self._explore_confirmed = False
        # V2：自动探索邀请的冷却时间戳。S0 重新发现书时**不重置**，
        # 这样书抖动导致的"再发现"不会立刻又问一遍想象（斩断循环）。
        self._explore_last_offer_t: float | None = None
        # V2：提示语轮换器 + 开场带读只触发一次的标记。
        self._prompts = PromptRotator()
        self._onboarded = False
        # 2026-11-18：想象模式关键词只在第一次页就绪时教一次；之后不再主动提。
        self._explore_hinted = False
        # 书推走后显示一次不发声的关键词卡片；重新放书时复位。
        self._explore_card_shown = False
        # 探索分支路径（[] → ["left"] → ["left", "right"]）：
        # 内容层按路径取节点，撤销就是弹掉最后一节。
        self._branch_path: list[str] = []
        # S2 是“页档案已就绪”的确认态；从 S4 翻页进来时要等新档案回来，
        # 用这个闩锁区分“S1 已就绪”与“翻页后等待中”。
        self._page_ready_latch = False
        # 这一轮阅读里是否真的"书在眼前"读过页（S3/S4 且 book_present）。
        # 灰垫/投影被误检成书时，页档案会在书不在时到达并进 S4；这种页不能
        # 触发"书放好啦，想去想象吗"，否则会形成 找书→书放好了→想象 的循环。
        self._reading_ok = False
        # 刚从识字卡退回阅读：书通常被推到一边，此时的"书不在"是学认字的
        # 正常状态，不能立刻邀请想象。等书重新出现在画面里才恢复邀请。
        self._after_lesson = False

    # ---------- 对外查询 ----------
    def elapsed(self, now: float | None = None) -> float:
        return (self._now if now is None else now) - self.state_t0

    @property
    def branch_side(self) -> str | None:
        return self._branch_side

    @property
    def paused(self) -> bool:
        """讲述/回答/探索视频是否被"暂停"（语音或握拳触发）。"""
        return self._paused

    def set_paused(self, paused: bool) -> None:
        """按键说话抢麦时由主循环同步暂停标记。

        暂停后 is_playing() 即为 False，若不置 _paused，S3/S5 会把它误判成
        "讲完了/答完了"而提前退回 S4；置位后 story_done/answer_done 被守住，
        等 ASR 决定是"继续"（resume）还是提问（voice.interrupt 清 _paused）。
        """
        self._paused = paused

    @property
    def branch_path(self) -> tuple[str, ...]:
        return tuple(self._branch_path)

    @property
    def branch_id(self) -> str:
        return "root" + "".join("/" + s for s in self._branch_path)

    # ---------- 主入口 ----------
    def tick(self, s: Signals, now: float | None = None) -> list[Transition]:
        """推进一帧，返回本帧发生的状态迁移（可能为空）。"""
        if now is not None:
            self._now = now
        now = self._now
        out: list[Transition] = []

        # 相机丢失时冻结"书出现/消失"计时：否则恢复瞬间可能直接误判书被拿走
        if not s.camera_lost:
            self._update_presence(s, now)

        # 遮挡边沿：进入/解除各发一次，页面识别由调用方冻结
        if s.occluded != self._occluded_prev:
            out.append(Transition(
                self.state, self.state,
                "occlusion.start" if s.occluded else "occlusion.end",
                [Action("page.freeze" if s.occluded else "page.resume")],
                now,
            ))
            self._occluded_prev = s.occluded

        if s.camera_lost:
            out.append(Transition(self.state, self.state, "camera.lost",
                                  [Action("camera.lost")], now))
            return out

        # 全局空闲：5 min 无交互回 S0（[交互 S0]）
        if self.state != State.S0:
            if now - self.last_active >= C.T_IDLE_SLEEP / 1000.0:
                out.append(self._go(State.S0, now, "idle.sleep",
                                    [Action("audio.say", {"text": ""}),
                                     Action("visual.sleep")]))
                return out

        handler = {
            State.S0: self._s0,
            State.S1: self._s1,
            State.S2: self._s2,
            State.S3: self._s3,
            State.S4: self._s4,
            State.S4A: self._s4a,
            State.S5: self._s5,
            State.S6: self._s6,
            State.S7: self._s7,
            State.S8: self._s8,
            State.S9: self._s9,
            State.S10: self._s10,
        }[self.state]
        out.extend(handler(s, now))
        # 只有"书在 + 已经进入讲读/待指物"才算这一轮真的读过。放在迁移之后
        # 判断：S2→S4 那一帧书还在，也必须算读过。S2 本身不算——页档案到达
        # 时书可能已经不在，那正是垫板/投影伪页的特征。
        if s.book_present and self.state in (State.S3, State.S4):
            self._reading_ok = True
        return out

    # ---------- 语音指令 ----------
    def command(self, name: str, now: float | None = None) -> list[Transition]:
        """执行一条已通过白名单的语音指令，返回本帧动作。

        intent.py 只负责"这句话是什么意思、在当前状态能不能用"；
        真正的状态迁移与动作必须回到这里，保证语音和手势走同一条逻辑。
        """
        if now is not None:
            self._now = now
        now = self._now
        st = self.state
        self.last_active = now

        if name in ("social.greet", "unknown"):
            return []       # 问候/未知：由主循环决定怎么回复

        # --- 确认 / 拒绝（讲故事、想象模式共用） ---
        if name in ("confirm.accept", "confirm.decline"):
            accept = name == "confirm.accept"
            if st == State.S6 and not self._explore_confirmed:
                if accept:
                    self._explore_confirmed = True
                    return [Transition(st, st, "explore.confirm",
                                       [Action("explore.start")], now)]
                return [self._go(State.S0, now, "explore.declined",
                                 [Action("audio.say",
                                         {"text": C.VOICE_EXPLORE_DECLINED}),
                                  Action("visual.sleep")])]
            if st == State.S3 and not accept:
                self.story_pref = False
                return [self._go(State.S4, now, "story.decline",
                                 [Action("audio.stop"),
                                  Action("audio.say",
                                         {"text": C.VOICE_STORY_DECLINED}),
                                  Action("visual.page_halo")])]
            if st in (State.S2, State.S3, State.S4, State.S4A, State.S10):
                self.story_pref = accept
                if not accept:
                    return [self._go(State.S4, now, "story.decline",
                                     [Action("audio.stop"),
                                      Action("audio.say",
                                             {"text": C.VOICE_STORY_DECLINED}),
                                      Action("visual.page_halo")])]
                # S2 翻页等待中、新档案还没回来：不能拿旧页内容开讲（硬规则：
                # 档案就绪前不讲）。记下"要听"，等 _s2 收到 page_ready 走 page.new
                # 自动进 S3，而不是在这里抢跑。
                if st == State.S2 and not self._page_ready_latch:
                    return []
                acts = [Action("audio.stop")]
                if st == State.S10:
                    acts.append(Action("card.hide"))
                acts += [Action("story.start"), Action("visual.story_start")]
                return [self._go(State.S3, now, "story.accept", acts)]
            return []
        # --- 想象模式：孩子主动说“去想象的世界” ---
        # 新默认不在书推走时劝，所以入口必须在阅读态就能响应；进 S6 后
        # _start_explore 建分支树/生成场景，ready 后 _s6 自动进 S7。
        if name == "explore.start":
            if st == State.S6 and not self._explore_confirmed:
                self._explore_confirmed = True
                return [Transition(st, st, "explore.confirm",
                                   [Action("explore.start")], now)]
            if st in (State.S2, State.S3, State.S4, State.S4A,
                      State.S5, State.S10):
                acts = [Action("audio.stop")]
                if st == State.S10:
                    acts.append(Action("card.hide"))
                acts += [Action("explore.start"),
                         Action("visual.explore_fadein")]
                self._explore_asked = True
                self._explore_confirmed = True
                self._explore_last_offer_t = now
                return [self._go(State.S6, now, "explore.request", acts)]
            return []

        # --- 认字：说"教我认字"进入 S10；说"退出拼音"主动退出 ---
        if name == "lesson.start":
            if st == State.S10:
                return [self._go(State.S4, now, "lesson.close",
                                 [Action("card.hide"), Action("visual.page_halo")])]
            if st in (State.S2, State.S3, State.S4, State.S4A):
                return [self._go(State.S10, now, "lesson.start",
                                 [Action("audio.stop"), Action("card.show")])]
            return []
        if name == "lesson.close":
            # 卡片只在孩子明确说"退出拼音/不学了"时结束；别的状态说这句不动作。
            if st == State.S10:
                return [self._go(State.S4, now, "lesson.close",
                                 [Action("card.hide"), Action("visual.page_halo")])]
            return []

        # --- 暂停 / 继续 ---
        if name == "audio.pause":
            if st in (State.S3, State.S5, State.S7) and not self._paused:
                self._paused = True
                return [Transition(st, st, "voice.pause",
                                   [Action("audio.pause")], now)]
            return []
        if name == "audio.resume":
            if self._paused:
                self._paused = False
                return [Transition(st, st, "voice.resume",
                                   [Action("audio.resume")], now)]
            return []

        # --- 翻页引导：物理书翻不了，投影只指方向 ---
        if name in ("page.next", "page.prev"):
            if st not in (State.S2, State.S3, State.S4, State.S4A,
                          State.S5, State.S10):
                return []
            side = "right" if name == "page.next" else "left"
            text = "翻到下一页吧" if side == "right" else "翻回上一页吧"
            return [Transition(st, st, "voice.page_hint",
                               [Action("page.hint",
                                       {"side": side, "text": text})], now)]

        # --- 再讲一遍 ---
        if name == "story.repeat":
            if st == State.S5:
                return [Transition(st, st, "voice.repeat",
                                   [Action("audio.stop"),
                                    Action("answer.replay")], now)]
            if st in (State.S3, State.S4, State.S10):
                acts = [Action("audio.stop"), Action("story.replay"),
                        Action("visual.story_start")]
                if st == State.S10:
                    acts.insert(0, Action("card.hide"))
                return [self._go(State.S3, now, "voice.repeat", acts)]
            return []

        # --- 继续讲 ---
        if name == "story.continue":
            if st in (State.S3, State.S5):
                if self._paused:
                    self._paused = False
                    return [Transition(st, st, "voice.resume",
                                       [Action("audio.resume")], now)]
                # 没暂停时"继续"就是重放当前讲述/回答：TTS 无法从中途恢复
                if st == State.S3:
                    return [Transition(st, st, "voice.continue",
                                       [Action("audio.stop"),
                                        Action("story.replay")], now)]
                return [Transition(st, st, "voice.continue",
                                   [Action("audio.stop"),
                                    Action("answer.replay")], now)]
            return []

        # --- 回去 / 退一步 ---
        if name == "nav.back":
            if st == State.S7:
                undone = self._branch_path.pop() if self._branch_path else None
                return [Transition(st, st, "voice.back",
                                   [Action("branch.undo",
                                           {"undone": undone,
                                            "path": self.branch_id})], now)]
            if st == State.S8:
                return [self._go(State.S7, now, "voice.back",
                                 [Action("branch.cancel")])]
            if st == State.S3:
                return [self._go(State.S4, now, "voice.back",
                                 [Action("audio.stop"),
                                  Action("visual.page_halo")])]
            if st == State.S5:
                return [self._go(State.S4, now, "voice.back",
                                 [Action("audio.stop"),
                                  Action("visual.page_halo")])]
            if st == State.S10:
                return [self._go(State.S4, now, "voice.back",
                                 [Action("card.hide"),
                                  Action("visual.page_halo")])]
            if st == State.S4:
                return [Transition(st, st, "voice.back",
                                   [Action("voice.say",
                                           {"text": "我们就在书里呀"})], now)]
            return []

        # --- 探索分支：往左 / 往右（与指左/指右同一套路径） ---
        if name in ("branch.left", "branch.right"):
            side = "left" if name == "branch.left" else "right"
            if st == State.S7:
                if len(self._branch_path) >= C.BRANCH_MAX_DEPTH:
                    return [Transition(st, st, "voice.branch_limit",
                                       [Action("voice.say",
                                               {"text": "这里已经是最里面啦"})], now)]
                path = self.branch_id + "/" + side
                tr = self._go(State.S8, now, "voice.branch",
                              [Action("branch.highlight",
                                      {"side": side, "path": path})])
                self._branch_side = side
                return [tr]
            if st == State.S8:
                if side == self._branch_side:
                    # 已经选过这一侧："往右"就是确认，不用再等 T_BRANCH_PLAY
                    self._branch_path.append(side)
                    return [self._go(State.S7, now, "voice.branch_play",
                                     [Action("branch.play",
                                             {"side": side,
                                              "path": self.branch_id})])]
                path = self.branch_id + "/" + side
                tr = self._go(State.S8, now, "voice.branch",
                              [Action("branch.highlight",
                                      {"side": side, "path": path})])
                self._branch_side = side
                return [tr]
            return []

        # --- 退出探索，回到书 ---
        if name == "explore.exit":
            if st in (State.S6, State.S7, State.S8):
                return [self._go(State.S9, now, "voice.explore_exit",
                                 [Action("audio.say",
                                         {"text": "再看看书里是怎么做的"}),
                                  Action("visual.return_collapse")])]
            return []

        return []

    # ---------- 计时 ----------
    def _update_presence(self, s: Signals, now: float):
        # 手遮住书页时 obs.found 会短暂变 false：遮挡期间不能算"书离开"。
        # 否则孩子一扶书/指字就触发"书没了"→探索邀请或回待机，状态来回跳。
        present = bool(s.book_present or s.occluded)
        if present:
            if self._book_since is None:
                self._book_since = now
            self._book_absent_since = None
        else:
            if self._book_since is not None:
                self._book_absent_since = now
            self._book_since = None

    def _book_found_stable(self, now: float) -> bool:
        return (self._book_since is not None
                and now - self._book_since >= C.T_BOOK_FOUND / 1000.0)

    def _book_gone_stable(self, now: float) -> bool:
        return (self._book_absent_since is not None
                and now - self._book_absent_since >= C.T_BOOK_GONE / 1000.0)

    def _book_back_stable(self, now: float) -> bool:
        return (self._book_since is not None
                and now - self._book_since >= C.T_BOOK_BACK / 1000.0)

    def _explore_cooldown_ok(self, now: float) -> bool:
        """V2：距上次自动探索邀请是否已过冷却（孩子主动说"想"不走这里）。"""
        if not C.GUIDE_V2 or self._explore_last_offer_t is None:
            return True
        return now - self._explore_last_offer_t >= C.T_EXPLORE_COOLDOWN_S

    # ---------- 迁移 ----------
    def _go(self, dst: State, now: float, reason: str,
            actions: list[Action] | None = None) -> Transition:
        src = self.state
        self.state = dst
        self.state_t0 = now
        self.last_active = now
        self._s1_timeout = False
        self._s4_prompted = False
        self._explore_placeholder = False
        was_paused = self._paused
        self._paused = False
        self._branch_side = None
        self._page_ready_latch = False
        # 进入/离开探索：分支路径必须清空，否则孩子下次进来会"凭空"站在
        # 上一次走过的深层分支里。
        if dst in (State.S6, State.S9):
            self._branch_path.clear()
        # 识字卡退回阅读：先等书回到画面里，再允许"要不要想象"的邀请。
        if src == State.S10 and dst == State.S4:
            self._after_lesson = True
        acts = list(actions or [])
        if was_paused:
            # 迁移会清 _paused，但 mixer 仍停在 paused：补一次 audio.stop 复位，
            # 否则下次"继续"因 _paused=False 被忽略，讲述永久静音。
            acts.insert(0, Action("audio.stop"))
        tr = Transition(src, dst, reason, acts, now)
        self.history.append(tr)
        # 长时运行防内存增长：状态迁移记录只保留最近 N 条，更早的不再持有。
        # 决策逻辑只看最近一次迁移（见 transition 消费处），旧记录无决策价值。
        MAX_HISTORY = 200
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]
        return tr

    def _page_turn(self, s: Signals, now: float,
                   extra: list[Action] | None = None) -> list[Transition] | None:
        """翻页硬规则：page_changed 是单帧边沿，讲读/答问态漏接就永久丢失。

        S3/S4A/S5 检测到稳定翻页（非遮挡）都要停音频、清上下文、回 S2 重取档案，
        与 S4/S10 走同一条 page.changed 通道，避免孩子翻页后还在讲旧页。
        """
        if s.page_changed and not s.occluded:
            acts = [Action("audio.stop")]
            if extra:
                acts += extra
            acts.append(Action("page.reload"))
            return [self._go(State.S2, now, "page.changed", acts)]
        return None

    # ---------- 各状态 ----------
    def _s0(self, s: Signals, now: float) -> list[Transition]:
        # 待机：呼吸光点由渲染层按 T_BREATH 画，这里只等书
        if self._book_found_stable(now):
            # 新的一次阅读：重新征求"要不要听故事"
            self.story_pref = None
            self._story_asked = False
            self._explore_asked = False
            self._explore_confirmed = False
            self._s4_prompted = False
            self._explore_card_shown = False
            self._reading_ok = False
            acts = [Action("visual.corners")]
            # V2：开场主动带读——首次发现书时说一句欢迎+邀请，不再被动等。
            # 只触发一次（_onboarded），避免每次重新发现书都重复开场白。
            if C.GUIDE_V2 and not self._onboarded:
                self._onboarded = True
                acts.insert(0, Action("audio.say",
                                      {"text": self._prompts.pick("onboard")}))
            return [self._go(State.S1, now, "book.found", acts)]
        return []

    def _s1(self, s: Signals, now: float) -> list[Transition]:
        if s.page_ready:
            tr = self._go(State.S2, now, "page.ready",
                          [Action("visual.ready_collapse"),
                           Action("audio.chime")])
            self._page_ready_latch = True   # S1 进来时档案已经在手
            return [tr]
        if self._book_gone_stable(now):
            # 书已经稳定离开：不能再挂着"正在找这本书"等一个不会来的档案。
            # 旧实现 S1 没有回 S0 的出口，垫子/投影误检一次就永久卡在找书态。
            return [self._go(State.S0, now, "book.lost",
                             [Action("visual.sleep")])]
        if (not self._s1_timeout
                and now - self.state_t0 >= C.T_S1_TIMEOUT / 1000.0):
            self._s1_timeout = True
            wait_text = (self._prompts.pick("page_wait") if C.GUIDE_V2
                         else "把书往中间放一点")
            return [Transition(self.state, self.state, "page.timeout", [
                Action("audio.say", {"text": wait_text}),
                Action("visual.blink", {"level": "L1", "period_ms": C.T_BLINK_SLOW}),
            ], now)]
        return []

    def _s2(self, s: Signals, now: float) -> list[Transition]:
        # 翻页后档案还没回来：停在 S2 等，不拿旧页内容讲新页
        if not self._page_ready_latch:
            if s.page_ready:
                self._page_ready_latch = True
            elif self._book_gone_stable(now):
                # 等档案期间书已经离开：名额等不到了，回待机而不是永久挂在 S2。
                return [self._go(State.S0, now, "book.lost",
                                 [Action("visual.sleep")])]
            else:
                return []
        if s.voice_start:
            # 翻页等待中孩子提问：页档案可能还是旧的，主循环会先挡掉；
            # 这里只处理"新页已就绪"的情况。
            return [self._go(State.S5, now, "voice.start",
                             [Action("audio.stop"),
                              Action("qa.start", {"mode": "question"})])]
        if s.page_same:
            # 同一页不重讲，直接待指物
            return [self._go(State.S4, now, "page.same",
                             [Action("visual.page_halo")])]
        # 新页：只在孩子明确说"要听"时才自动讲；没表态就先问一次。
        if self.story_pref is False:
            return [self._go(State.S4, now, "page.new.silent", [
                Action("audio.say",
                       {"text": self._prompts.pick("page_ready_silent")}),
                Action("visual.page_halo")])]
        if self.story_pref is True:
            return [self._go(State.S3, now, "page.new",
                             [Action("story.start"), Action("visual.story_start")])]
        acts = [Action("visual.page_halo")]
        if not self._story_asked:
            self._story_asked = True
            # 刚翻开就一次说清玩法；想象模式的触发词只在第一次页就绪时教一次。
            # 之后书推走不再劝，孩子主动说“去想象的世界”才进入（见 command）。
            if C.EXPLORE_CHILD_INITIATED and not self._explore_hinted:
                self._explore_hinted = True
                text = self._prompts.pick("page_ready_explore")
            else:
                text = self._prompts.pick("page_ready")
            acts.insert(0, Action("audio.say", {"text": text}))
        return [self._go(State.S4, now, "story.offer", acts)]

    def _s3(self, s: Signals, now: float) -> list[Transition]:
        # 通道优先级：语音 > 手势。孩子开口永远最先响应（打断讲读），
        # 手势只是"辅助"——讲读中想停一下又不愿开口时的备选，
        # 所以它保持 900 ms 才生效，且不参与任何必须完成的动作。
        if s.voice_start:
            return [self._go(State.S5, now, "voice.interrupt",
                             [Action("audio.stop"),
                              Action("qa.start", {"mode": "question"})])]
        turn = self._page_turn(s, now)
        if turn:
            return turn
        if s.gesture == "fist" and not self._paused:
            self._paused = True
            return [Transition(self.state, self.state, "story.pause",
                               [Action("audio.pause")], now)]
        if s.gesture == "open" and self._paused:
            self._paused = False
            return [Transition(self.state, self.state, "story.resume",
                               [Action("audio.resume")], now)]
        if s.story_done:
            return [self._go(State.S4, now, "story.done",
                             [Action("visual.page_halo")])]
        return []

    def _s4(self, s: Signals, now: float) -> list[Transition]:
        # 优先级：语音 > 场景切换 > 翻页 > 指物 > 自动推进 [交互 §5]
        if s.book_present:
            # 书回到画面里：识字卡之后的那段"书在旁边"结束，恢复普通阅读流程。
            self._after_lesson = False
        if s.voice_start:
            return [self._go(State.S5, now, "voice.start",
                             [Action("audio.stop"),
                              Action("qa.start", {"mode": "question"})])]
        if s.lesson:
            # 认字：把这一页的字重排成注音教学卡片（读完一页 / 孩子按键）
            return [self._go(State.S10, now, "lesson.start",
                             [Action("audio.stop"), Action("card.show")])]
        if self._book_gone_stable(now) and not self._reading_ok:
            # 页档案是在书不在时到达的（灰垫/投影被当成书）：这不是一次
            # 真实阅读，不能拿它邀请想象。安静回待机，等孩子重新放书。
            return [self._go(State.S0, now, "page.stale",
                             [Action("visual.sleep")])]
        if self._after_lesson and self._book_gone_stable(now):
            # 刚退出拼音卡：书本来就被推到旁边学字，不能立刻问"要不要想象"。
            # 静默回待机，等孩子把书拿回来重新开始阅读。
            return [self._go(State.S0, now, "lesson.away",
                             [Action("visual.sleep")])]
        if (self._book_gone_stable(now) and not self._explore_asked
                and not C.EXPLORE_CHILD_INITIATED
                and self._explore_cooldown_ok(now)):
            # 回滚路径（POINTATLAS_EXPLORE_CHILD_INITIATED=0）：书推走先问一句，
            # 孩子同意才生成场景。V2 冷却用于斩断书抖动时的重复邀请。
            self._explore_asked = True
            self._explore_confirmed = False
            self._explore_last_offer_t = now
            return [self._go(State.S6, now, "explore.offer",
                             [Action("audio.say",
                                     {"text": self._prompts.pick("explore_offer")}),
                              Action("visual.explore_fadein")])]
        if self._book_gone_stable(now) and self._reading_ok:
            # 新默认（2026-11-18）：书推走不等于想进想象。安静等孩子主动说
            # “去想象的世界”，不主动开口；只显示一次不发声的关键词卡片。
            if not self._explore_card_shown:
                self._explore_card_shown = True
                return [Transition(
                    self.state, self.state, "explore.keywords",
                    [Action("visual.explore_keywords",
                            {"text": C.EXPLORE_KEYWORD_CARD})], now)]
            return []
        if s.page_changed and not s.occluded:
            return [self._go(State.S2, now, "page.changed",
                             [Action("page.reload")])]
        if s.point_dwell or s.point_press:
            reason = "point.dwell" if s.point_dwell else "point.press"
            return [self._go(State.S4A, now, reason,
                             [Action("point.feedback")])]
        # 2026-11-18 用户拍板：删除 S4 的 20 s 主动问句。孩子不开口时保持安静，
        # 只在书离开时显示关键词卡；不再周期性发“你想知道什么”。
        return []

    def _s4a(self, s: Signals, now: float) -> list[Transition]:
        if s.voice_start:
            # 指纹已落在锚点上、还没来得及出反馈时孩子改口提问
            return [self._go(State.S5, now, "voice.start",
                             [Action("audio.stop"),
                              Action("qa.start", {"mode": "question"})])]
        turn = self._page_turn(s, now)
        if turn:
            return turn
        if s.point_hit is True:
            return [self._go(State.S5, now, "point.hit",
                             [Action("point.highlight"),
                              Action("qa.start", {"mode": "describe"})])]
        if s.point_hit is False:
            # 指空只保留光圈反馈，不再次播“请点一点”教学；玩法已在新页
            # 就绪时说明，孩子已经操作后再说教会打断探索并放大误触感。
            return [self._go(State.S4, now, "point.miss",
                             [Action("point.miss")])]
        return []

    def _s5(self, s: Signals, now: float) -> list[Transition]:
        if s.voice_start:
            # 真正接受了一轮新问题：旧回答的播放暂停必须在这里清掉（R09）。
            # qa.restart 是 S5→S5 的同状态迁移，不会走 _go 的暂停清理；
            # 若保留 _paused=True，新回答播完后 answer_done 会被永久抑制，
            # 孩子必须再说一次“继续”才能退出 S5。正常暂停没有 voice_start，
            # 家长静音也不经过这里，语义不受影响。
            self._paused = False
            return [Transition(self.state, self.state, "qa.restart",
                               [Action("audio.stop"),
                                Action("qa.start", {"mode": "question"})], now)]
        turn = self._page_turn(s, now)
        if turn:
            return turn
        if s.answer_done:
            return [self._go(State.S4, now, "answer.done",
                             [Action("visual.page_halo")])]
        return []

    def _s10(self, s: Signals, now: float) -> list[Transition]:
        """拼音教学卡片：孩子可以问、可以合书，**不会按时间自己消失**。

        现场要求：卡片要等孩子主动说"退出拼音/不学了"才结束。旧实现 12 s
        自动收卡，孩子刚看清一行就跳走，点字也随之中断。
        卡片态**完全停止页识别**：书被拿走、被手挡住、镜头里的"页变化"
        一律不处理。孩子进入拼音后常把书推开腾出手点字，旧实现会把拿书
        动作当成翻页，直接退出卡片去识别"新书"（现场复现）。
        翻页等页识别在退出卡片回到 S4 后再恢复。
        """
        if s.voice_start:
            return [self._go(State.S5, now, "voice.start",
                             [Action("audio.stop"), Action("card.hide"),
                              Action("qa.start", {"mode": "question"})])]
        if not s.lesson:
            return [self._go(State.S4, now, "card.close",
                             [Action("card.hide"), Action("visual.page_halo")])]
        return []

    def _s6(self, s: Signals, now: float) -> list[Transition]:
        # 还没确认要不要想象：不生成、不占显存；提问播完 6 s 没回应就回待机。
        if not self._explore_confirmed:
            if s.speaking:
                # 提问还在播：孩子听完整句才来得及回答，窗口从播完开始算。
                # 旧实现从进 S6 就计时，6 s 里有一半是提示音，孩子说"想"
                # 常被 6 s 超时抢走，表现为"回答了没反应"。
                self.state_t0 = now
                return []
            if now - self.state_t0 >= C.T_EXPLORE_CONFIRM / 1000.0:
                return [self._go(State.S0, now, "explore.declined",
                                 [Action("audio.say",
                                         {"text": self._prompts.pick("explore_timeout")}),
                                  Action("visual.sleep")])]
            return []
        if s.explore_ready:
            return [self._go(State.S7, now, "explore.ready",
                             [Action("explore.play")])]
        if (not self._explore_placeholder
                and now - self.state_t0 >= C.T_EXPLORE_GEN_TIMEOUT / 1000.0):
            self._explore_placeholder = True
            return [Transition(self.state, self.state, "explore.placeholder",
                               [Action("explore.placeholder")], now)]
        return []

    def _s7(self, s: Signals, now: float) -> list[Transition]:
        # 回阅读的主通道是"把书拿回来"（book_back_stable）；双手手势是辅助捷径。
        if self._book_back_stable(now) or s.gesture == "both":
            return [self._go(State.S9, now, "explore.exit",
                             [Action("audio.say", {"text": "再看看书里是怎么做的"}),
                              Action("visual.return_collapse")])]
        # 反向手势（握拳）= 退一级：回到父分支，路径弹掉最后一节。
        # 已经在 root 就原地重讲一次开场，给孩子"到头了"的确认。
        if s.branch_reverse:
            undone = self._branch_path.pop() if self._branch_path else None
            self.last_active = now
            return [Transition(self.state, self.state, "branch.undo",
                               [Action("branch.undo",
                                       {"undone": undone,
                                        "path": self.branch_id})], now)]
        # 分支选择：语音说"左边/右边"为主（见 command() 的 branch.left/right），
        # 指左/指右手势是辅助通道，允许孩子不动手也能选。
        # 到 BRANCH_MAX_DEPTH 就不再多开一层：路径无限变长孩子会迷路，
        # 也给不出更多有区分度的内容。
        if (s.gesture in ("left", "right")
                and len(self._branch_path) < C.BRANCH_MAX_DEPTH):
            path = self.branch_id + "/" + s.gesture
            tr = self._go(State.S8, now, "branch.select",
                          [Action("branch.highlight",
                                  {"side": s.gesture, "path": path})])
            # _go 会清空 _branch_side，必须在它之后记下本次选择
            self._branch_side = s.gesture
            return [tr]
        return []

    def _s8(self, s: Signals, now: float) -> list[Transition]:
        side = self._branch_side
        if s.branch_reverse or (s.gesture is not None and s.gesture != side):
            return [self._go(State.S7, now, "branch.cancel",
                             [Action("branch.cancel")])]
        if now - self.state_t0 >= C.T_BRANCH_PLAY / 1000.0:
            self._branch_path.append(side)
            return [self._go(State.S7, now, "branch.play",
                             [Action("branch.play",
                                     {"side": side,
                                      "path": self.branch_id})])]
        return []

    def _s9(self, s: Signals, now: float) -> list[Transition]:
        if self._book_back_stable(now):
            return [self._go(State.S4, now, "return.done",
                             [Action("visual.page_halo")])]
        # 书迟迟不回来（孩子走开/误触退出）：别卡在收拢动画里等 5 min 全局空闲，
        # 短超时回待机 S0，书再回来时仍能正常重新开始阅读。
        if now - self.state_t0 >= C.T_S9_RETURN / 1000.0:
            return [self._go(State.S0, now, "return.timeout",
                             [Action("visual.sleep")])]
        return []


# ---------- 搜索锚点（供主循环做 15 mm 命中测试） ----------

def nearest_anchor(objects: list[dict], u: float, v: float,
                   radius_norm: float, radius_v: float | None = None) -> dict | None:
    """在页档案 objects 里找落点对应的锚点。

    两条规则：
      1. 指尖落在 bbox 内优先，多个重叠时取面积最小的（小物体更具体）；
      2. 都不在框内时，才退回“中心点距离 ≤ 命中半径”的最近锚点。
    旧实现只看中心距，大物体的边角离中心远，孩子指在物体上也可能判不中；
    反过来，两个物体中心都远时又会随便挑一个最近但不相交的。

    radius_norm 是 u 轴归一化半径；radius_v 是 v 轴归一化半径。书宽≠书高
    （0.42×0.30 m），同一个物理命中圆在 uv 空间是椭圆——只给一个半径会把
    竖直方向容差压扁（15 mm 变成 ~10.7 mm）。省略 radius_v 时退化为各向同性。
    """
    ru = radius_norm
    rv = radius_norm if radius_v is None else radius_v
    inside_best = None
    inside_key = None
    near_best = None
    near_d = float("inf")
    for obj in objects or []:
        bbox = obj.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        x, y, w, h = bbox
        du = (u - (x + w / 2)) / ru
        dv = (v - (y + h / 2)) / rv
        d = (du * du + dv * dv) ** 0.5
        if x <= u <= x + w and y <= v <= y + h:
            key = (w * h, d)
            if inside_key is None or key < inside_key:
                inside_key, inside_best = key, obj
        elif d <= 1.0 and d < near_d:
            near_d, near_best = d, obj
    return inside_best if inside_best is not None else near_best
