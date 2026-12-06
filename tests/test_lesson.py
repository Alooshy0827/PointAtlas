"""页内剧本（LessonScript）：邀约节拍的三条铁律。

1. **不能变成唠叨**：讲完先留空窗，两问之间有最小间隔，一页最多 3 轮。
2. **孩子一动就让路**：指物/说话会重置节拍——他已经在互动了。
3. **只在 S4 且空闲时开口**：讲述中/答问中/探索态/正在播都不打扰。
"""
from __future__ import annotations

import unittest

from app import lesson as L


class TestAsk(unittest.TestCase):
    def setUp(self):
        self.st = L.reset_for_page("p1")

    def _story_done(self, t=100.0):
        self.st.note_story_done(t)

    def test_not_before_story_done(self):
        self.assertFalse(L.should_ask(self.st, 500.0),
                         "讲述没结束绝不能开口")

    def test_idle_window_then_ask(self):
        self._story_done(100.0)
        self.assertFalse(L.should_ask(self.st, 100.0 + 5.0),
                         "空窗期内不问")
        self.assertTrue(L.should_ask(self.st, 100.0 + 12.5))

    def test_interval_between_asks(self):
        self._story_done(100.0)
        self.st.note_asked(100.0 + 13.0)
        self.assertFalse(L.should_ask(self.st, 100.0 + 30.0),
                         "两问之间必须隔 interval_s")
        self.assertTrue(L.should_ask(self.st, 100.0 + 38.5))

    def test_child_activity_resets_the_clock(self):
        self._story_done(100.0)
        self.st.note_asked(113.0)
        self.st.note_active(120.0)          # 孩子指了东西
        self.assertFalse(L.should_ask(self.st, 121.0 + 10.0),
                         "孩子刚互动过，不该马上又问")
        self.assertTrue(L.should_ask(self.st, 120.0 + 25.5))

    def test_max_turns(self):
        self._story_done(0.0)
        for t in (12.0, 40.0, 68.0):
            self.assertTrue(L.should_ask(self.st, t))
            self.st.note_asked(t)
        self.assertTrue(self.st.exhausted)
        self.assertFalse(L.should_ask(self.st, 500.0), "问满 3 轮就闭嘴")

    def test_busy_blocks(self):
        self._story_done(0.0)
        self.assertFalse(L.should_ask(self.st, 100.0, busy=True))
        self.assertFalse(L.should_ask(self.st, 100.0, in_s4=False))

    def test_none_state_safe(self):
        self.assertFalse(L.should_ask(None, 100.0))


class TestReset(unittest.TestCase):
    def test_age_band_3_4_fewer_slower(self):
        st = L.reset_for_page("p1", age_band="3-4")
        self.assertLessEqual(st.max_turns, 2)
        self.assertGreaterEqual(st.idle_s, 15.0)

    def test_older_kids_more_turns(self):
        st = L.reset_for_page("p1", age_band="9-10")
        self.assertGreaterEqual(st.max_turns, 3)
        self.assertLessEqual(st.idle_s, 9.0)

    def test_turn_index_follows_asked(self):
        st = L.reset_for_page("p1")
        self.assertEqual(0, L.turn_index(st))
        st.note_asked(1.0)
        self.assertEqual(1, L.turn_index(st))


if __name__ == "__main__":
    unittest.main(verbosity=2)
