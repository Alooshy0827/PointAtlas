"""页内教学剧本（LessonScript）：讲述结束之后，什么时候开口邀约孩子。

## 它解决什么问题

现在的链路是：讲述 → 投一句提示"这一页可以读啦" → 等孩子指物或提问。
问题是**孩子不知道接下来该干什么**：他不指、不问，界面就一直静着，
家长也不知道该不该插话。

CROWD 五问已经有了（`/api/co_read`），但没有任何东西决定"什么时候问"。
这个模块就是那个调度器。

## 为什么不做成"接管整个 S3/S4/S5"的大剧本

做过取舍：把"播故事、提问、跟读、反馈"全塞进一个剧本，会和物理状态机
（翻页/合书/走开）撞车——物理事件必须立刻响应，剧本只能让路。与其维护
两套抢占逻辑，不如只让剧本管**一件物理状态机管不了的事：静默多久之后该
主动说句话**。

所以它的边界很小：
  - 输入：现在是不是空闲（没有在播、没有在识别、孩子在 S4）
  - 输出：该不该问下一句、问第几轮
  - 不做：不接管播放、不解析孩子的话、不改变状态机迁移

## 节流规则（避免变成"逼问"）

- 讲述刚结束先留 `idle_s`（默认 12 s）给孩子自己探索，别急着开口；
- 两次邀约之间至少隔 `interval_s`（默认 25 s）；
- 孩子一有动作（指物/说话），立刻重置计时——他已经在互动了，不需要招呼；
- 一页最多问 `max_turns` 轮（生产默认 1，见 `app/config.py::LESSON_MAX_TURNS`），之后彻底安静。

这三条是"适时"和"唠叨"的分界线。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class LessonState:
    """一页的邀约节拍。纯数据，所有判断都在 `should_ask` 里。"""

    page_id: str = ""
    turns: int = 0
    max_turns: int = 3
    idle_s: float = 12.0
    interval_s: float = 25.0
    # 讲述结束的时刻；None 表示还没讲完（此期间不问）
    story_done_t: float | None = None
    last_ask_t: float = 0.0
    # 孩子最近一次主动互动（指物/说话）；0 表示还没互动过
    last_active_t: float = 0.0
    # 累计被"打扰"次数：孩子主动互动会重置它，用于日志/调试
    resets: int = 0
    extra: dict = field(default_factory=dict)

    def note_story_done(self, now: float) -> None:
        self.story_done_t = now

    def note_active(self, now: float) -> None:
        """孩子指了/说了：重置节拍，并把"等第一句"的时间重新算。"""
        self.last_active_t = now
        self.resets += 1

    def note_asked(self, now: float) -> int:
        """记一次已问，返回这是第几轮（0 起）。"""
        self.turns += 1
        self.last_ask_t = now
        return self.turns - 1

    @property
    def exhausted(self) -> bool:
        return self.turns >= self.max_turns


def _last_action(st: LessonState) -> float:
    """最近一次"有事发生"的时刻：讲述结束 / 提问 / 孩子互动，取最晚。"""
    return max(float(st.story_done_t or 0.0),
               float(st.last_ask_t or 0.0),
               float(st.last_active_t or 0.0))


def wait_until(st: LessonState) -> float:
    """下一次可以开口的时刻（给 UI/日志用，不参与判断）。"""
    if st.story_done_t is None:
        return 0.0
    if st.turns == 0:
        return float(st.story_done_t) + float(st.idle_s)
    return _last_action(st) + float(st.interval_s)


def should_ask(st: LessonState | None, now: float, *,
               busy: bool = False, in_s4: bool = True) -> bool:
    """现在该不该主动问下一句。

    busy：正在播/正在识别/正在等回答——这时开口会盖住孩子正在听的东西。
    in_s4：只在"待指物"态问；讲述中/答问中/探索态都不打扰。
    """
    if st is None or not st.page_id:
        return False
    if st.exhausted:
        return False
    if busy or not in_s4:
        return False
    if st.story_done_t is None:
        return False
    return float(now) >= wait_until(st)


def turn_index(st: LessonState) -> int:
    """下一问该用第几类 CROWD（与 /api/co_read 的 turn 参数同义）。"""
    return max(0, int(st.turns))


def reset_for_page(page_id: str, *, age_band: str = "",
                   max_turns: int | None = None,
                   idle_s: float | None = None) -> LessonState:
    """换页时重建节拍。

    年龄档只调两个数：小龄慢一点开口、少问几轮（注意力短）。
    """
    turns = 3 if max_turns is None else int(max_turns)
    idle = 12.0 if idle_s is None else float(idle_s)
    band = str(age_band or "")
    if band.startswith("3") or band.startswith("4"):
        turns = min(turns, 2)
        idle = max(idle, 15.0)
    elif band.startswith("9") or band.startswith("10"):
        # 大龄可以多问，但不能超过调用方给的上限（默认 1 轮）。
        turns = min(turns, 3)
        idle = min(idle, 9.0)
    return LessonState(page_id=str(page_id), max_turns=max(1, turns),
                       idle_s=max(3.0, idle))
