"""新交互：讲故事先征询、想象模式先征询、认字入口。"""
import unittest

from app import config as _C
from app.state import Signals, State, StateMachine

_SAVED = {}


def setUpModule():
    """强制 GUIDE_V2=0 + 旧想象入口：验证回滚开关下旧征询时序不变。

    新默认（2026-11-18）由 test_guide_v2.py 的 child-initiated 用例覆盖。
    """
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


def to_page_ready(m):
    """S0 → S1 → S2 → S4（新页就绪，等孩子表态）。"""
    run(m, [
        (0.00, dict(book_present=True)),
        (0.35, dict(book_present=True)),
        (0.50, dict(book_present=True, page_ready=True)),
        (0.55, dict(book_present=True)),
    ])
    assert m.state == State.S4


class TestStoryOffer(unittest.TestCase):
    def test_first_page_asks_before_story(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        offer = [t for t in m.history if t.reason == "story.offer"]
        self.assertTrue(offer)
        acts = offer[0].actions
        self.assertTrue(any(a.kind == "audio.say" for a in acts))
        self.assertFalse(any(a.kind == "story.start" for a in acts))
        self.assertIsNone(m.story_pref)

    def test_offer_only_once_per_book(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        m.command("confirm.decline", 0.6)
        # 第二页：已经表过态，不再问
        run(m, [(1.0, dict(book_present=True, page_changed=True)),
                (1.1, dict(book_present=True, page_ready=True))])
        self.assertEqual(m.state, State.S4)
        self.assertNotIn("story.offer", [t.reason for t in m.history[-3:]])

    def test_accept_starts_story(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        trs = m.command("confirm.accept", 0.6)
        self.assertEqual(m.state, State.S3)
        self.assertEqual(trs[0].reason, "story.accept")
        self.assertTrue(any(a.kind == "story.start" for a in trs[0].actions))
        self.assertTrue(m.story_pref)

    def test_decline_keeps_silent(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        trs = m.command("confirm.decline", 0.6)
        self.assertEqual(m.state, State.S4)
        self.assertFalse(m.story_pref)
        self.assertTrue(any(a.kind == "audio.say" for a in trs[0].actions))
        # 翻到新页也不自动讲
        run(m, [(1.0, dict(book_present=True, page_changed=True)),
                (1.1, dict(book_present=True, page_ready=True))])
        self.assertEqual(m.state, State.S4)
        self.assertNotIn(State.S3, [t.dst for t in m.history])

    def test_decline_during_story_stops(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        m.command("confirm.accept", 0.6)
        trs = m.command("confirm.decline", 1.0)
        self.assertEqual(m.state, State.S4)
        self.assertFalse(m.story_pref)
        self.assertTrue(any(a.kind == "audio.stop" for a in trs[0].actions))


class TestExploreOffer(unittest.TestCase):
    def _to_s6(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        run(m, [(4.1, dict(book_present=False)),
                (5.3, dict(book_present=False))])
        assert m.state == State.S6
        return m

    def test_book_gone_asks_first(self):
        m = self._to_s6()
        offer = [t for t in m.history if t.reason == "explore.offer"]
        self.assertTrue(offer)
        self.assertTrue(any(a.kind == "audio.say" for a in offer[0].actions))
        self.assertFalse(any(a.kind == "explore.start" for a in offer[0].actions))

    def test_accept_starts_generation(self):
        m = self._to_s6()
        trs = m.command("confirm.accept", 5.31)
        self.assertTrue(any(a.kind == "explore.start" for a in trs[0].actions))
        run(m, [(5.5, dict(book_present=False, explore_ready=True))])
        self.assertEqual(m.state, State.S7)

    def test_decline_returns_to_standby(self):
        m = self._to_s6()
        trs = m.command("confirm.decline", 5.31)
        self.assertEqual(m.state, State.S0)
        self.assertTrue(any(a.kind == "audio.say" for a in trs[0].actions))

    def test_timeout_returns_to_standby(self):
        m = self._to_s6()
        trs = m.tick(Signals(book_present=False), now=12.0)
        self.assertEqual(m.state, State.S0)
        self.assertEqual(trs[0].reason, "explore.declined")

    def test_page_arriving_without_book_does_not_offer_explore(self):
        """页档案在书不在时到达（垫子/投影伪页）：安静回待机，不邀请想象。

        现场实测无书时：垫板被当成书 → 档案到达进 S4 → 书不在 3 s →
        "书放好啦，想去想象的世界看看吗？" → 回待机 → 再误检，无限循环。
        """
        m = StateMachine(now=0.0)
        run(m, [
            (0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (0.50, dict(book_present=False)),
            (1.00, dict(book_present=False, page_ready=True)),
            (1.10, dict(book_present=False, page_ready=True, page_same=True)),
            (2.20, dict(book_present=False)),
        ])
        self.assertEqual(m.state, State.S0)
        self.assertEqual([t for t in m.history
                          if t.reason == "explore.offer"], [])
        self.assertIn("page.stale", [t.reason for t in m.history])

    def test_s1_returns_to_s0_when_book_gone(self):
        """书稳定离开后 S1 必须有回 S0 的出口，否则会出现"永久找书"。"""
        m = StateMachine(now=0.0)
        run(m, [
            (0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (1.50, dict(book_present=False)),
            (2.60, dict(book_present=False)),
        ])
        self.assertEqual(m.state, State.S0)
        self.assertIn("book.lost", [t.reason for t in m.history])

    def test_occluded_book_is_not_gone(self):
        """手遮住书页（found 短暂变 false）不能当成书离开，否则反复邀请想象。"""
        m = StateMachine(now=0.0)
        to_page_ready(m)
        run(m, [
            (1.0, dict(book_present=False, occluded=True)),
            (2.5, dict(book_present=False, occluded=True)),
            (4.0, dict(book_present=False, occluded=True)),
        ])
        self.assertEqual(m.state, State.S4)
        self.assertEqual([t for t in m.history
                          if t.reason == "explore.offer"], [])

    def test_s1_keeps_waiting_while_hand_covers_book(self):
        """S1 等页时手扶书/挡书不能让状态跳回待机（阅读页来回跳的主因）。"""
        m = StateMachine(now=0.0)
        run(m, [
            (0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (1.50, dict(book_present=False, occluded=True)),
            (3.00, dict(book_present=False, occluded=True)),
        ])
        self.assertEqual(m.state, State.S1)
        self.assertNotIn("book.lost", [t.reason for t in m.history])

    def test_confirm_window_starts_after_prompt(self):
        """提示音还在播时不计时：孩子听完再回答“想”仍然来得及。"""
        m = self._to_s6()
        m.tick(Signals(book_present=False, speaking=True), now=12.0)
        self.assertEqual(m.state, State.S6)
        m.tick(Signals(book_present=False), now=13.0)      # 播完 1 s
        self.assertEqual(m.state, State.S6)
        m.tick(Signals(book_present=False), now=18.1)      # 播完 6 s
        self.assertEqual(m.state, State.S0)
        self.assertIn("explore.declined", [t.reason for t in m.history])


class TestLesson(unittest.TestCase):
    def test_voice_lesson_enters_card(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        trs = m.command("lesson.start", 0.6)
        self.assertEqual(m.state, State.S10)
        self.assertTrue(any(a.kind == "card.show" for a in trs[0].actions))

    def test_lesson_toggles_out(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        m.command("lesson.start", 0.6)
        trs = m.command("lesson.start", 0.7)
        self.assertEqual(m.state, State.S4)
        self.assertTrue(any(a.kind == "card.hide" for a in trs[0].actions))

    def test_lesson_ignored_when_no_book(self):
        m = StateMachine(now=0.0)
        self.assertEqual(m.command("lesson.start", 0.1), [])
        self.assertEqual(m.state, State.S0)


if __name__ == "__main__":
    unittest.main()
