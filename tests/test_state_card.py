"""S10 拼音教学卡片：进入、停留、退出、提问打断；卡片期间暂停页识别。"""
import unittest

from app import config as _C
from app.state import Signals, State, StateMachine

_SAVED = {}


def setUpModule():
    """强制 GUIDE_V2=0 + 旧想象入口：验证回滚开关下卡片态旧时序不变。"""
    _SAVED.update(GUIDE_V2=_C.GUIDE_V2, T_BOOK_GONE=_C.T_BOOK_GONE,
                  T_S1_TIMEOUT=_C.T_S1_TIMEOUT,
                  EXPLORE_CHILD_INITIATED=_C.EXPLORE_CHILD_INITIATED)
    _C.GUIDE_V2 = False
    _C.T_BOOK_GONE = 1000
    _C.T_S1_TIMEOUT = 3000
    _C.EXPLORE_CHILD_INITIATED = False


def tearDownModule():
    for k, v in _SAVED.items():
        setattr(_C, k, v)


def run(m, steps):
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


class TestCard(unittest.TestCase):
    def test_lesson_enters_card(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        trs = m.tick(Signals(book_present=True, lesson=True), now=4.0)
        self.assertEqual(m.state, State.S10)
        kinds = [a.kind for tr in trs for a in tr.actions]
        self.assertIn("card.show", kinds)

    def test_card_holds_while_lesson(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        self.assertEqual(m.tick(Signals(book_present=True, lesson=True), now=5.0), [])

    def test_exit_lesson_with_book_away_returns_standby_not_explore(self):
        """退出拼音时书本来就推在旁边：不能再弹“要不要想象”（现场反复被打断）。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.command("lesson.close", 4.5)
        self.assertEqual(m.state, State.S4)
        run(m, [(5.0, dict(book_present=False)),
                (6.5, dict(book_present=False))])
        self.assertEqual(m.state, State.S0)
        self.assertNotIn("explore.offer", [t.reason for t in m.history])
        self.assertIn("lesson.away", [t.reason for t in m.history])

    def test_explore_offer_resumes_after_book_comes_back(self):
        """书拿回来再推走，想象邀请照常（只是识字卡退出那一下不弹）。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.command("lesson.close", 4.5)
        run(m, [(5.0, dict(book_present=True)),
                (5.2, dict(book_present=False)),
                (6.6, dict(book_present=False))])
        self.assertIn("explore.offer", [t.reason for t in m.history])

    def test_card_stays_until_child_exits(self):
        """卡片不自动超时：孩子不说退出就一直留着（现场要求）。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        for t in (30.0, 60.0, 120.0):
            self.assertEqual(
                m.tick(Signals(book_present=True, lesson=True), now=t), [])
        self.assertEqual(m.state, State.S10)

    def test_lesson_off_command_closes_card(self):
        """"退出拼音" → lesson.close：卡片收掉回 S4。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        trs = m.command("lesson.close", now=5.0)
        self.assertEqual(m.state, State.S4)
        kinds = [a.kind for tr in trs for a in tr.actions]
        self.assertIn("card.hide", kinds)

    def test_lesson_off_closes_card(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.tick(Signals(book_present=True, lesson=False), now=4.5)
        self.assertEqual(m.state, State.S4)

    def test_voice_on_card_goes_to_s5(self):
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.tick(Signals(book_present=True, voice_start=True), now=5.0)
        self.assertEqual(m.state, State.S5)

    def test_page_changed_ignored_while_card_open(self):
        """卡片期间完全停止页识别：拿书/推书的动作不能被当成翻页。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        for t in (5.0, 6.0, 8.0):
            self.assertEqual(m.tick(Signals(book_present=True,
                                            page_changed=True,
                                            lesson=True), now=t), [])
        self.assertEqual(m.state, State.S10)

    def test_page_change_resumes_after_card_closes(self):
        """退出卡片回到阅读后，翻页识别照常恢复。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.command("lesson.close", 4.5)
        m.tick(Signals(book_present=True, page_changed=True), now=5.0)
        self.assertEqual(m.state, State.S2)

    def test_book_gone_keeps_card(self):
        """手/手臂盖住书页 ≠ 书被拿走：卡片保持，点读不被打断。

        现场实测：孩子点字时手盖住书页，page tracker 判定书消失 → S10 直接
        跳 S6 想象邀请，卡片被收走，点读被打断。
        """
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        run(m, [(5.0, dict(book_present=False, occluded=True, lesson=True)),
                (6.5, dict(book_present=False, occluded=True, lesson=True)),
                (30.0, dict(book_present=False, occluded=True, lesson=True))])
        self.assertEqual(m.state, State.S10)

    def test_book_removed_keeps_card(self):
        """书被拿走也不收卡：卡片投在桌面上，仍可继续点字（现场要求）。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.tick(Signals(book_present=False, lesson=True), now=6.0)   # 记录离开时刻
        trs = m.tick(Signals(book_present=False, lesson=True), now=7.1)
        self.assertEqual(m.state, State.S10)
        self.assertEqual(trs, [])

    def test_page_change_with_book_away_ignored(self):
        """书不在时的"页变化"更不是翻页：卡片不能被带进 S2/S1。"""
        m = StateMachine(now=0.0)
        to_s4(m)
        m.tick(Signals(book_present=True, lesson=True), now=4.0)
        m.tick(Signals(book_present=False, page_changed=True, lesson=True), now=4.5)
        self.assertEqual(m.state, State.S10)


if __name__ == "__main__":
    unittest.main()
