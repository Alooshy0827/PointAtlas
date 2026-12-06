"""语音指令进入状态机后，迁移与动作必须和手势走同一套逻辑。"""
import unittest

from app.state import Action, Signals, State, StateMachine


def _machine(st: State, now: float = 100.0) -> StateMachine:
    m = StateMachine(now=now)
    m.state = st
    m.state_t0 = now
    m.last_active = now
    return m


def _kinds(trs):
    return [a.kind for tr in trs for a in tr.actions]


class TestPageHint(unittest.TestCase):
    def test_next_page_is_guidance_not_fake_flip(self):
        m = _machine(State.S4)
        trs = m.command("page.next", 101.0)
        self.assertEqual(trs[0].dst, State.S4)
        kinds = _kinds(trs)
        self.assertIn("page.hint", kinds)
        self.assertEqual(trs[0].actions[0].data["side"], "right")

    def test_no_hint_when_book_not_ready(self):
        self.assertEqual(_machine(State.S0).command("page.next", 101.0), [])


class TestPauseResume(unittest.TestCase):
    def test_pause_and_resume(self):
        m = _machine(State.S3)
        trs = m.command("audio.pause", 101.0)
        self.assertTrue(m.paused)
        self.assertIn("audio.pause", _kinds(trs))
        trs = m.command("audio.resume", 102.0)
        self.assertFalse(m.paused)
        self.assertIn("audio.resume", _kinds(trs))

    def test_pause_ignored_when_idle(self):
        m = _machine(State.S4)
        self.assertEqual(m.command("audio.pause", 101.0), [])
        self.assertFalse(m.paused)


class TestRepeatContinue(unittest.TestCase):
    def test_repeat_from_reading_restarts_story(self):
        m = _machine(State.S4)
        trs = m.command("story.repeat", 101.0)
        self.assertEqual(trs[0].dst, State.S3)
        kinds = _kinds(trs)
        self.assertIn("story.replay", kinds)
        self.assertIn("audio.stop", kinds)

    def test_repeat_from_card_hides_card(self):
        m = _machine(State.S10)
        kinds = _kinds(m.command("story.repeat", 101.0))
        self.assertIn("card.hide", kinds)
        self.assertIn("story.replay", kinds)

    def test_continue_when_paused_resumes(self):
        m = _machine(State.S3)
        m.command("audio.pause", 101.0)
        kinds = _kinds(m.command("story.continue", 102.0))
        self.assertIn("audio.resume", kinds)
        self.assertNotIn("story.replay", kinds)

    def test_continue_when_playing_replays(self):
        m = _machine(State.S3)
        kinds = _kinds(m.command("story.continue", 102.0))
        self.assertIn("story.replay", kinds)


class TestVoiceEntryPoints(unittest.TestCase):
    """提问不只发生在 S3/S4：确认页和指认反馈页也要能进 S5。"""

    def test_voice_from_s4a_enters_answer(self):
        m = _machine(State.S4A)
        trs = m.tick(Signals(book_present=True, voice_start=True), now=101.0)
        self.assertEqual(m.state, State.S5)
        self.assertIn("qa.start", _kinds(trs))

    def test_voice_from_s2_after_page_ready(self):
        m = _machine(State.S2)
        m._page_ready_latch = True
        m.tick(Signals(book_present=True, voice_start=True), now=101.0)
        self.assertEqual(m.state, State.S5)


class TestAnswerRestartClearsPause(unittest.TestCase):
    """R09：PTT 追问替换旧回答时，必须清掉旧播放留下的暂停标记。"""

    def test_voice_start_in_s5_clears_pause(self):
        m = _machine(State.S5)
        m.set_paused(True)               # PTT 抢麦时主循环置的暂停
        trs = m.tick(Signals(book_present=True, voice_start=True), now=101.0)
        self.assertEqual(m.state, State.S5)
        self.assertFalse(m.paused, "接受新问题后旧回答的暂停必须清掉")
        self.assertIn("qa.start", _kinds(trs))

    def test_plain_pause_without_new_question_is_kept(self):
        m = _machine(State.S5)
        m.set_paused(True)
        trs = m.command("audio.pause", 101.0)
        self.assertEqual(trs, [], "已暂停时不重复暂停")
        self.assertTrue(m.paused, "没有新问题不得解除正常暂停")

    def test_parent_style_pause_survives_idle_tick(self):
        m = _machine(State.S5)
        m.set_paused(True)
        trs = m.tick(Signals(book_present=True), now=101.0)
        self.assertEqual(trs, [])
        self.assertTrue(m.paused)


class TestBack(unittest.TestCase):
    def test_back_from_reading_stops_story(self):
        m = _machine(State.S3)
        trs = m.command("nav.back", 101.0)
        self.assertEqual(trs[0].dst, State.S4)
        self.assertIn("audio.stop", _kinds(trs))

    def test_back_from_explore_undoes_branch(self):
        m = _machine(State.S7)
        m._branch_path = ["left", "right"]
        trs = m.command("nav.back", 101.0)
        self.assertEqual(m._branch_path, ["left"])
        act = trs[0].actions[0]
        self.assertEqual(act.kind, "branch.undo")
        self.assertEqual(act.data["undone"], "right")

    def test_back_from_select_cancels(self):
        m = _machine(State.S8)
        trs = m.command("nav.back", 101.0)
        self.assertEqual(trs[0].dst, State.S7)
        self.assertIn("branch.cancel", _kinds(trs))


class TestBranchVoice(unittest.TestCase):
    def test_left_selects_then_confirms(self):
        m = _machine(State.S7)
        trs = m.command("branch.left", 101.0)
        self.assertEqual(trs[0].dst, State.S8)
        self.assertEqual(m.branch_side, "left")
        trs = m.command("branch.left", 102.0)
        self.assertEqual(trs[0].dst, State.S7)
        self.assertEqual(m.branch_path, ("left",))
        self.assertIn("branch.play", _kinds(trs))

    def test_switching_side_stays_in_select(self):
        m = _machine(State.S7)
        m.command("branch.left", 101.0)
        trs = m.command("branch.right", 102.0)
        self.assertEqual(trs[0].dst, State.S8)
        self.assertEqual(m.branch_side, "right")

    def test_voice_side_ignored_while_reading(self):
        self.assertEqual(_machine(State.S4).command("branch.left", 101.0), [])


class TestExitExplore(unittest.TestCase):
    def test_exit_from_explore(self):
        m = _machine(State.S7)
        trs = m.command("explore.exit", 101.0)
        self.assertEqual(trs[0].dst, State.S9)
        kinds = _kinds(trs)
        self.assertIn("audio.say", kinds)
        self.assertIn("visual.return_collapse", kinds)


if __name__ == "__main__":
    unittest.main()
