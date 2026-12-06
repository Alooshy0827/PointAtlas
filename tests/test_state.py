"""S0–S9 状态机：主链路 + 超时 + 遮挡 + 翻页等待 + 分支撤销。"""
import unittest

from app import state
from app import config as _C
from app.state import Signals, State, StateMachine

_SAVED = {}


def setUpModule():
    """V2 之前的状态机用例：强制 GUIDE_V2=0，验证单一回滚开关精确复现旧行为。
    V2 新行为（去抖/冷却/开场/轮换/指读）见 test_guide_v2.py。"""
    _SAVED.update(GUIDE_V2=_C.GUIDE_V2, T_BOOK_GONE=_C.T_BOOK_GONE,
                  T_S1_TIMEOUT=_C.T_S1_TIMEOUT,
                  EXPLORE_CHILD_INITIATED=_C.EXPLORE_CHILD_INITIATED)
    _C.GUIDE_V2 = False
    _C.T_BOOK_GONE = 1000
    _C.T_S1_TIMEOUT = 3000
    # 这组用例验证旧“书推走自动邀约”链路；新默认（孩子主动说关键词）
    # 由 test_guide_v2.py 覆盖。设 0 保留回滚路径的精确复现。
    _C.EXPLORE_CHILD_INITIATED = False


def tearDownModule():
    for k, v in _SAVED.items():
        setattr(_C, k, v)


def run(m, steps):
    """steps: [(t, kwargs)]，返回所有迁移。"""
    out = []
    for t, kwargs in steps:
        out.extend(m.tick(Signals(**kwargs), now=t))
    return out


def to_s4(m):
    run(m, [
        (0.00, dict(book_present=True)),
        (0.35, dict(book_present=True)),
        (0.50, dict(book_present=True, page_ready=True)),
        (0.55, dict(book_present=True)),
        (3.00, dict(book_present=True, story_done=True)),
    ])
    assert m.state == State.S4


class TestCameraLost(unittest.TestCase):
    def test_camera_loss_freezes_book_timers(self):
        """相机丢失期间不能累计"书被拿走"的计时，恢复后也不该立刻进探索。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        run(m, [(10.0, dict(camera_lost=True)),
                (20.0, dict(camera_lost=True))])
        self.assertEqual(m.state, State.S4)
        run(m, [(20.1, dict(book_present=False))])
        self.assertEqual(m.state, State.S4)


class TestMainFlow(unittest.TestCase):
    def test_full_sequence(self):
        m = StateMachine(now=0.0)
        run(m, [
            (0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (0.50, dict(book_present=True, page_ready=True)),
            (0.55, dict(book_present=True)),
        ])
        # 新交互：S2 新页先问"要不要听故事"，同意后才进 S3
        self.assertEqual(m.state, State.S4)
        trs = m.command("confirm.accept", 0.60)
        trs += run(m, [
            (3.00, dict(book_present=True, story_done=True)),
            (4.00, dict(book_present=True, point_dwell=True)),
            (4.10, dict(book_present=True, point_hit=True)),
            (6.00, dict(book_present=True, answer_done=True)),
            (7.10, dict(book_present=False)),
            (8.20, dict(book_present=False)),
        ])
        self.assertEqual(m.state, State.S6)
        # 书推走后先问"要不要想象"，同意才生成场景
        m.command("confirm.accept", 8.30)
        run(m, [
            (8.50, dict(book_present=False, explore_ready=True)),
            (9.00, dict(book_present=False, gesture="right")),
            (10.30, dict(book_present=False)),
            (11.00, dict(book_present=True)),
            (11.60, dict(book_present=True)),
            (12.10, dict(book_present=True)),
        ])
        actual = [t.dst for t in trs]
        expect = [State.S3, State.S4, State.S4A, State.S5, State.S4,
                  State.S6]
        self.assertEqual(actual, expect)
        self.assertEqual(m.state, State.S4)
        self.assertEqual(m.history[-1].reason, "return.done")

    def test_same_page_skips_story(self):
        m = StateMachine(now=0.0)
        run(m, [
            (0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (0.50, dict(book_present=True, page_ready=True)),
        ])
        self.assertEqual(m.state, State.S2)
        run(m, [(0.51, dict(book_present=True, page_same=True))])
        self.assertEqual(m.state, State.S4)

    def test_s1_timeout_only_once(self):
        m = StateMachine(now=0.0)
        run(m, [(0.0, dict(book_present=True)), (0.35, dict(book_present=True))])
        self.assertEqual(m.state, State.S1)
        trs = m.tick(Signals(book_present=True), now=3.40)
        self.assertEqual(trs[0].reason, "page.timeout")
        self.assertTrue(any(a.kind == "audio.say" for a in trs[0].actions))
        self.assertEqual(m.tick(Signals(book_present=True), now=4.0), [])


class TestTimeouts(unittest.TestCase):
    def test_s4_no_idle_prompt_then_sleep(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        # 2026-11-18：用户拍板删除 S4 的 20 s 主动问句；只保留长时间无交互回 S0。
        self.assertEqual(m.tick(Signals(book_present=True), now=23.1), [])
        trs = m.tick(Signals(book_present=True), now=303.1)
        self.assertEqual(trs[0].reason, "idle.sleep")
        self.assertEqual(m.state, State.S0)

    def test_explore_placeholder_after_timeout(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        run(m, [(4.1, dict(book_present=False)), (5.3, dict(book_present=False))])
        self.assertEqual(m.state, State.S6)
        # 先同意进入想象，生成的 6 s 超时才轮到占位粒子流
        m.command("confirm.accept", 5.31)
        trs = m.tick(Signals(book_present=False), now=11.4)
        self.assertEqual(trs[0].reason, "explore.placeholder")


class TestGuards(unittest.TestCase):
    def test_occlusion_blocks_page_change(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        trs = m.tick(Signals(book_present=True, occluded=True,
                             page_changed=True), now=4.1)
        self.assertEqual(m.state, State.S4)
        self.assertTrue(any(a.kind == "page.freeze" for a in trs[0].actions))
        # 解除遮挡后翻页生效
        m.tick(Signals(book_present=True, occluded=False), now=4.2)
        trs = m.tick(Signals(book_present=True, page_changed=True), now=4.3)
        self.assertEqual(m.state, State.S2)

    def test_s2_waits_for_new_page_profile(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        run(m, [(4.1, dict(book_present=True, page_changed=True))])
        self.assertEqual(m.state, State.S2)
        # 新页档案没回来：停在 S2
        self.assertEqual(m.tick(Signals(book_present=True), now=4.2), [])
        self.assertEqual(m.state, State.S2)
        run(m, [(4.3, dict(book_present=True, page_ready=True))])
        self.assertEqual(m.state, State.S4)
        self.assertEqual(m.history[-1].reason, "story.offer")

    def test_branch_cancel(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        run(m, [
            (4.1, dict(book_present=False)),
            (5.3, dict(book_present=False)),
        ])
        m.command("confirm.accept", 5.31)
        run(m, [
            (5.5, dict(book_present=False, explore_ready=True)),
            (5.6, dict(book_present=False, gesture="right")),
        ])
        self.assertEqual(m.state, State.S8)
        run(m, [(5.8, dict(book_present=False, gesture="left"))])
        self.assertEqual(m.state, State.S7)


class TestPageTurnCrossState(unittest.TestCase):
    """翻页是单帧边沿：讲读/指认/答问态漏接就永久丢失（_page_turn 回归）。"""

    def test_s3_story_consumes_page_turn(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.command("confirm.accept", 3.1)        # S4 → S3 讲述中
        self.assertEqual(m.state, State.S3)
        trs = m.tick(Signals(book_present=True, page_changed=True), now=3.5)
        self.assertEqual(m.state, State.S2)
        self.assertEqual(trs[-1].reason, "page.changed")
        self.assertTrue(any(a.kind == "audio.stop" for a in trs[-1].actions))
        self.assertTrue(any(a.kind == "page.reload" for a in trs[-1].actions))

    def test_s4a_point_consumes_page_turn(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, point_dwell=True), now=4.0)   # → S4A
        self.assertEqual(m.state, State.S4A)
        trs = m.tick(Signals(book_present=True, page_changed=True), now=4.1)
        self.assertEqual(m.state, State.S2)
        self.assertEqual(trs[-1].reason, "page.changed")

    def test_s5_answer_consumes_page_turn(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, voice_start=True), now=4.0)   # → S5
        self.assertEqual(m.state, State.S5)
        trs = m.tick(Signals(book_present=True, page_changed=True), now=4.1)
        self.assertEqual(m.state, State.S2)
        self.assertEqual(trs[-1].reason, "page.changed")

    def test_occlusion_blocks_turn_in_s3(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.command("confirm.accept", 3.1)
        m.tick(Signals(book_present=True, occluded=True,
                       page_changed=True), now=3.5)
        self.assertEqual(m.state, State.S3)     # 遮挡冻结，不翻页


class TestS2LatchAndBargeIn(unittest.TestCase):
    """S2 翻页等待 latch + 按键说话抢麦暂停（#12 回归）。"""

    def test_s2_accept_waits_for_page_ready(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, page_changed=True), now=4.0)
        self.assertEqual(m.state, State.S2)
        self.assertFalse(m._page_ready_latch)
        # 档案没回来孩子就抢着说"讲吧"：记住意愿，但不能拿旧页开讲（硬规则）
        trs = m.command("confirm.accept", 4.1)
        self.assertEqual(trs, [])
        self.assertEqual(m.state, State.S2)
        self.assertTrue(m.story_pref)
        # 新页就绪 → 兑现刚才记下的"要听"，自动 page.new 进 S3
        trs = m.tick(Signals(book_present=True, page_ready=True), now=4.2)
        self.assertEqual(m.state, State.S3)
        self.assertEqual(trs[-1].reason, "page.new")

    def test_barge_in_pause_then_question_clears_paused(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.command("confirm.accept", 3.1)        # → S3 讲述中
        m.set_paused(True)                      # 按键说话抢麦，暂停讲述
        self.assertTrue(m.paused)
        # ASR 判定为提问 → voice.interrupt：停音频、清暂停、进 S5
        trs = m.tick(Signals(book_present=True, voice_start=True), now=3.2)
        self.assertEqual(m.state, State.S5)
        self.assertEqual(trs[-1].reason, "voice.interrupt")
        self.assertFalse(m.paused)
        self.assertTrue(any(a.kind == "audio.stop" for a in trs[-1].actions))

    def test_barge_in_pause_then_resume_continues(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.command("confirm.accept", 3.1)
        m.set_paused(True)
        # ASR 判定为"继续" → 从暂停处续播，留在 S3
        trs = m.command("audio.resume", 3.2)
        self.assertFalse(m.paused)
        self.assertEqual(m.state, State.S3)
        self.assertTrue(any(a.kind == "audio.resume" for a in trs[-1].actions))


def to_s7(m):
    to_s4(m)
    run(m, [
        (4.10, dict(book_present=False)),
        (5.30, dict(book_present=False)),
    ])
    m.command("confirm.accept", 5.31)
    run(m, [(5.50, dict(book_present=False, explore_ready=True))])
    assert m.state == State.S7


class TestExploreBranches(unittest.TestCase):
    """S7/S8 的分支路径：往里切一层、握拳退一层、到深度上限不再切。"""

    def test_branch_play_reports_path(self):
        m = StateMachine(now=0.0)
        to_s7(m)
        trs = run(m, [(5.60, dict(book_present=False, gesture="left"))])
        self.assertEqual(trs[-1].actions[0].data["path"], "root/left")
        self.assertEqual(m.branch_path, ())     # 还没播放，路径不前进
        trs = run(m, [(7.00, dict(book_present=False))])
        self.assertEqual(m.state, State.S7)
        self.assertEqual(m.branch_path, ("left",))
        self.assertEqual(m.branch_id, "root/left")
        self.assertEqual(trs[-1].actions[0].data["path"], "root/left")

    def test_reverse_undoes_one_level(self):
        m = StateMachine(now=0.0)
        to_s7(m)
        run(m, [(5.60, dict(book_present=False, gesture="left")),
                (7.00, dict(book_present=False))])
        self.assertEqual(m.branch_path, ("left",))
        trs = run(m, [(7.20, dict(book_present=False, branch_reverse=True))])
        self.assertEqual(m.state, State.S7)
        self.assertEqual(m.branch_path, ())
        act = trs[-1].actions[0]
        self.assertEqual(act.kind, "branch.undo")
        self.assertEqual(act.data["path"], "root")
        self.assertEqual(act.data["undone"], "left")

    def test_reverse_at_root_stays(self):
        m = StateMachine(now=0.0)
        to_s7(m)
        trs = run(m, [(5.60, dict(book_present=False, branch_reverse=True))])
        self.assertEqual(m.branch_id, "root")
        self.assertEqual(trs[-1].actions[0].kind, "branch.undo")
        self.assertIsNone(trs[-1].actions[0].data["undone"])

    def test_depth_limit(self):
        m = StateMachine(now=0.0)
        to_s7(m)
        for i, side in enumerate(["left", "right"]):
            run(m, [(5.6 + i * 2, dict(book_present=False, gesture=side)),
                    (7.0 + i * 2, dict(book_present=False))])
        self.assertEqual(m.branch_path, ("left", "right"))
        # 已经到 BRANCH_MAX_DEPTH，再指也不进 S8
        self.assertEqual(run(m, [(12.0, dict(book_present=False, gesture="left"))]),
                         [])
        self.assertEqual(m.state, State.S7)

    def test_enter_explore_clears_path(self):
        m = StateMachine(now=0.0)
        to_s7(m)
        run(m, [(5.6, dict(book_present=False, gesture="left")),
                (7.0, dict(book_present=False))])
        self.assertEqual(m.branch_path, ("left",))
        run(m, [(8.0, dict(book_present=True)), (8.6, dict(book_present=True))])
        self.assertEqual(m.branch_path, ())     # 回到 S9 就清空

    def test_s9_return_timeout_falls_back_to_idle(self):
        """退出探索后书一直没回来：短超时回 S0，不卡收拢动画等 5 min 全局空闲。"""
        m = StateMachine(now=0.0)
        to_s7(m)
        trs = run(m, [(5.60, dict(book_present=False, gesture="both"))])
        self.assertEqual(m.state, State.S9)
        self.assertEqual(trs[-1].reason, "explore.exit")
        trs = run(m, [(13.70, dict(book_present=False))])
        self.assertEqual(m.state, State.S0)
        self.assertEqual(trs[-1].reason, "return.timeout")


class TestAnchor(unittest.TestCase):
    def test_nearest_anchor(self):
        objs = [
            {"name": "太阳", "bbox": [0.0, 0.0, 0.2, 0.2]},
            {"name": "树", "bbox": [0.6, 0.6, 0.2, 0.2]},
        ]
        self.assertEqual(state.nearest_anchor(objs, 0.1, 0.1, 0.05)["name"], "太阳")
        self.assertEqual(state.nearest_anchor(objs, 0.7, 0.7, 0.05)["name"], "树")
        self.assertIsNone(state.nearest_anchor(objs, 0.45, 0.45, 0.05))
        self.assertIsNone(state.nearest_anchor([{"name": "无框"}], 0.1, 0.1, 0.05))

    def test_point_inside_bbox_hits_even_far_from_center(self):
        """大物体边角离中心很远，但孩子确实指在物体上，必须命中。"""
        objs = [{"name": "太阳", "bbox": [0.0, 0.0, 0.2, 0.2]}]
        self.assertEqual(
            state.nearest_anchor(objs, 0.19, 0.19, 0.05)["name"], "太阳")

    def test_overlapping_bboxes_pick_smallest(self):
        objs = [
            {"name": "大框", "bbox": [0.0, 0.0, 0.5, 0.5]},
            {"name": "小框", "bbox": [0.10, 0.10, 0.05, 0.05]},
        ]
        self.assertEqual(
            state.nearest_anchor(objs, 0.12, 0.12, 0.2)["name"], "小框")

    def test_outside_bbox_falls_back_to_radius(self):
        objs = [{"name": "树", "bbox": [0.6, 0.6, 0.2, 0.2]}]
        self.assertIsNone(state.nearest_anchor(objs, 0.55, 0.55, 0.05))
        self.assertEqual(
            state.nearest_anchor(objs, 0.55, 0.55, 0.3)["name"], "树")

    def test_hit_radius_v_axis_uses_book_height(self):
        """书宽≠书高：竖直 12 mm 仍在 15 mm 命中圆内，单一半径会漏判。"""
        objs = [{"name": "树", "bbox": [0.49, 0.49, 0.02, 0.02]}]
        ru = 15.0 / (0.42 * 1000.0)      # u 轴归一化半径 ≈ 0.0357
        rv = 15.0 / (0.30 * 1000.0)      # v 轴归一化半径 = 0.05
        v = 0.5 + 12.0 / (0.30 * 1000.0)  # 竖直偏 12 mm → 归一化 0.04
        self.assertIsNone(state.nearest_anchor(objs, 0.5, v, ru))
        self.assertEqual(
            state.nearest_anchor(objs, 0.5, v, ru, rv)["name"], "树")


if __name__ == "__main__":
    unittest.main()
