"""读后开放小问题：页档案捕获/重置/恢复 + 讲述结束一次性轻声问（非游戏化）。

不构造完整 App（pygame/相机太重），用桩对象驱动真实的 App 方法：
_on_page / _fallback_page / _apply_profile 负责捕获，_handle_actions 负责注入。
"""
import unittest
from types import SimpleNamespace

from app import main as main_mod
from app import page, state


def _action_stub(question):
    said, hints = [], []
    stub = SimpleNamespace(
        _read_since=None, _lesson_on=False, _explore_ready=False,
        open_question=question,
        _say_async=lambda text: said.append(text),
        _voice_hint=lambda text, now=None: hints.append(text),
    )
    return stub, said, hints


def _story_done():
    return state.Transition(state.State.S3, state.State.S4, "story.done",
                            [state.Action("visual.page_halo")])


class TestOpenQuestionCapture(unittest.TestCase):
    def test_on_page_captures_and_caches(self):
        stub = SimpleNamespace(_page_pending=True, _prev_page_id=None,
                               page_store=page.PageStore(),
                               _voice_hint=lambda *a, **k: None)
        res = {"page_id": "p1", "audio_path": None,
               "content": {"objects": [], "story": "故事。",
                           "open_question": "你觉得乌龟开心吗"}}
        main_mod.App._on_page(stub, res)
        self.assertEqual(stub.open_question, "你觉得乌龟开心吗")
        prof = stub.page_store.get("p1")
        self.assertEqual(prof.open_question, "你觉得乌龟开心吗")

    def test_on_page_missing_question_is_empty(self):
        stub = SimpleNamespace(_page_pending=True, _prev_page_id=None,
                               page_store=page.PageStore(),
                               _voice_hint=lambda *a, **k: None)
        res = {"page_id": "p1", "content": {"story": "故事。"}}
        main_mod.App._on_page(stub, res)
        self.assertEqual(stub.open_question, "")

    def test_fallback_resets(self):
        stub = SimpleNamespace(_page_epoch=0, open_question="旧问题",
                               story="旧故事", objects=[1])
        main_mod.App._fallback_page(stub)
        self.assertEqual(stub.open_question, "")

    def test_apply_profile_restores(self):
        stub = SimpleNamespace(_prev_page_id=None)
        prof = page.PageProfile(page_id="p1", story="故事。",
                                open_question="你想怎么帮助乌龟呢")
        main_mod.App._apply_profile(stub, prof)
        self.assertEqual(stub.open_question, "你想怎么帮助乌龟呢")

    def test_page_change_replaces_question(self):
        stub = SimpleNamespace(_page_pending=True, _prev_page_id="p1",
                               page_store=page.PageStore(),
                               _voice_hint=lambda *a, **k: None)
        main_mod.App._on_page(stub, {
            "page_id": "p1", "content": {"story": "一", "open_question": "问题一"}})
        main_mod.App._on_page(stub, {
            "page_id": "p2", "content": {"story": "二", "open_question": "问题二"}})
        self.assertEqual(stub.open_question, "问题二")


class TestOpenQuestionInjection(unittest.TestCase):
    def test_asked_once_on_story_done(self):
        stub, said, hints = _action_stub("你觉得乌龟开心吗")
        main_mod.App._handle_actions(stub, [_story_done()], 1000.0)
        self.assertEqual(said, ["你觉得乌龟开心吗"])
        self.assertEqual(hints, ["你觉得乌龟开心吗"])
        self.assertEqual(stub.open_question, "")     # 一次性，问过即清

    def test_empty_question_not_asked(self):
        stub, said, hints = _action_stub("")
        main_mod.App._handle_actions(stub, [_story_done()], 1000.0)
        self.assertEqual(said, [])
        self.assertEqual(hints, [])

    def test_no_repeat_on_second_story_done(self):
        stub, said, _ = _action_stub("问题")
        main_mod.App._handle_actions(stub, [_story_done()], 1000.0)
        main_mod.App._handle_actions(stub, [_story_done()], 1001.0)
        self.assertEqual(said, ["问题"])

    def test_other_transition_keeps_question(self):
        stub, said, _ = _action_stub("问题")
        tr = state.Transition(state.State.S1, state.State.S3, "story.accept")
        main_mod.App._handle_actions(stub, [tr], 1000.0)
        self.assertEqual(said, [])
        self.assertEqual(stub.open_question, "问题")  # 还没讲完，留着


if __name__ == "__main__":
    unittest.main()