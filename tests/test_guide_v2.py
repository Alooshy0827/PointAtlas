"""语音引导 V2（POINTATLAS_GUIDE_V2=1）新行为回归。

覆盖：书抖动去抖 + 探索冷却斩断循环、开场带读只触发一次、提示语轮换不连续重复、
新页前置玩法提示、指空后不重复教学、建档等待诚实提示、OCR 文字锚点兜底（离线指读）。
旧行为（GUIDE_V2=0）由 test_state / test_state_offer / test_state_card 强制回滚验证。
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app import config as _C
from app.state import Signals, State, StateMachine, PromptRotator

_SAVED = {}


def setUpModule():
    _SAVED.update(GUIDE_V2=_C.GUIDE_V2, T_BOOK_GONE=_C.T_BOOK_GONE,
                  T_S1_TIMEOUT=_C.T_S1_TIMEOUT)
    _C.GUIDE_V2 = True
    _C.T_BOOK_GONE = 3000
    _C.T_S1_TIMEOUT = 10000


def tearDownModule():
    for k, v in _SAVED.items():
        setattr(_C, k, v)


def run(m, steps):
    out = []
    for t, kwargs in steps:
        out.extend(m.tick(Signals(**kwargs), now=t))
    return out


def to_page_ready(m):
    run(m, [(0.00, dict(book_present=True)),
            (0.35, dict(book_present=True)),
            (0.50, dict(book_present=True, page_ready=True)),
            (0.55, dict(book_present=True))])
    assert m.state == State.S4


def _says(trs):
    return [a.data.get("text") for t in trs for a in t.actions
            if a.kind == "audio.say"]


class TestExploreChildInitiated(unittest.TestCase):
    """2026-11-18 拍板 A：书推走不再劝，孩子说关键词才进入。"""

    def test_book_gone_does_not_offer(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        run(m, [(4.0, dict(book_present=False)),
                (7.1, dict(book_present=False)),
                (12.0, dict(book_present=False))])
        self.assertEqual(m.state, State.S4)
        self.assertNotIn("explore.offer", [t.reason for t in m.history])

    def test_child_keyword_enters_s6(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        trs = m.command("explore.start", 0.6)
        self.assertEqual(m.state, State.S6)
        self.assertEqual(trs[0].reason, "explore.request")
        self.assertTrue(any(a.kind == "explore.start" for a in trs[0].actions))
        # 没有视频的离线路径：_start_explore 由 App 处理；状态机只等 ready。
        run(m, [(0.7, dict(book_present=True, explore_ready=True))])
        self.assertEqual(m.state, State.S7)

    def test_keyword_interrupts_story(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        m.command("confirm.accept", 0.6)
        self.assertEqual(m.state, State.S3)
        trs = m.command("explore.start", 1.0)
        self.assertEqual(m.state, State.S6)
        self.assertTrue(any(a.kind == "audio.stop" for a in trs[0].actions))

    def test_book_gone_shows_silent_keyword_card_once(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        trs = run(m, [(4.0, dict(book_present=False)),
                      (7.1, dict(book_present=False)),
                      (12.0, dict(book_present=False))])
        self.assertEqual(m.state, State.S4)
        cards = [t for t in trs if t.reason == "explore.keywords"]
        self.assertEqual(len(cards), 1)
        self.assertTrue(any(a.kind == "visual.explore_keywords"
                            for a in cards[0].actions))
        # 关键词卡只是视觉提示，不能在孩子没开口时发声。
        self.assertFalse(any(a.kind == "audio.say" for t in trs for a in t.actions))


class TestOnboarding(unittest.TestCase):
    def test_onboard_once_per_session(self):
        m = StateMachine(now=0.0)
        run(m, [(0.00, dict(book_present=True)),
                (0.35, dict(book_present=True))])
        self.assertEqual(m.state, State.S1)
        # 书在 S1 又离开：回 S0；再放书 = 第二次 book.found。
        run(m, [(4.0, dict(book_present=False)),
                (7.1, dict(book_present=False))])
        self.assertEqual(m.state, State.S0)
        run(m, [(8.0, dict(book_present=True)),
                (8.4, dict(book_present=True)),
                (8.5, dict(book_present=True, page_ready=True)),
                (8.6, dict(book_present=True))])
        found = [t for t in m.history if t.reason == "book.found"]
        self.assertEqual(len(found), 2)
        onboard_pool = _C.PROMPT_POOLS["onboard"]
        self.assertTrue(any(a.kind == "audio.say" and a.data.get("text") in onboard_pool
                            for a in found[0].actions))
        # 第二次发现书不再重复开场白
        self.assertFalse(any(a.kind == "audio.say" and a.data.get("text") in onboard_pool
                             for a in found[1].actions))


class TestPromptRotation(unittest.TestCase):
    def test_no_immediate_repeat(self):
        r = PromptRotator()
        pool = _C.PROMPT_POOLS["explore_offer"]
        seq = [r.pick("explore_offer") for _ in range(8)]
        self.assertEqual(seq[0], pool[0])
        self.assertTrue(all(s in pool for s in seq))
        self.assertTrue(all(seq[i] != seq[i + 1] for i in range(len(seq) - 1)))

    def test_legacy_returns_fixed(self):
        r = PromptRotator()
        old = _C.GUIDE_V2
        _C.GUIDE_V2 = False
        try:
            seq = [r.pick("explore_offer") for _ in range(4)]
            self.assertTrue(all(s == _C.PROMPT_POOLS["explore_offer"][0] for s in seq))
        finally:
            _C.GUIDE_V2 = old


class TestPageReadyGuidance(unittest.TestCase):
    def test_new_page_explains_story_and_pointing_upfront(self):
        m = StateMachine(now=0.0)
        trs = run(m, [(0.00, dict(book_present=True)),
                      (0.35, dict(book_present=True)),
                      (0.50, dict(book_present=True, page_ready=True)),
                      (0.55, dict(book_present=True))])
        self.assertTrue(any(s in _C.PROMPT_POOLS["page_ready_explore"]
                            or s in _C.PROMPT_POOLS["page_ready"]
                            for s in _says(trs)))


class TestPointMissHint(unittest.TestCase):
    def test_miss_does_not_repeat_tutorial_after_action(self):
        m = StateMachine(now=0.0)
        to_page_ready(m)
        run(m, [(4.0, dict(book_present=True, point_dwell=True))])
        self.assertEqual(m.state, State.S4A)
        trs = run(m, [(4.1, dict(book_present=True, point_hit=False))])
        self.assertEqual(m.state, State.S4)
        self.assertEqual(_says(trs), [])


class TestPageWaitHint(unittest.TestCase):
    def test_timeout_waits_for_generation(self):
        m = StateMachine(now=0.0)
        run(m, [(0.0, dict(book_present=True)), (0.35, dict(book_present=True))])
        self.assertEqual(m.state, State.S1)
        # 3.4 s 仍在建档（本地模型约 8 s）：不该过早喊"把书往中间放"
        self.assertEqual(m.tick(Signals(book_present=True), now=3.4), [])
        trs = m.tick(Signals(book_present=True), now=10.4)
        self.assertEqual(trs[0].reason, "page.timeout")
        self.assertTrue(any(s in _C.PROMPT_POOLS["page_wait"] for s in _says(trs)))


class TestTextAnchors(unittest.TestCase):
    def test_text_anchors_normalized(self):
        from backend.agents.orchestrator import _text_anchors
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.png"
            Image.new("RGB", (100, 200), "white").save(p)
            rows = [{"text": "你好世界",
                     "box": [(10, 20), (90, 20), (90, 40), (10, 40)]}]
            anchors = _text_anchors(rows, str(p))
        self.assertEqual(len(anchors), 1)
        a = anchors[0]
        self.assertEqual(a["kind"], "text")
        self.assertEqual(a["name"], "你好世界")
        self.assertAlmostEqual(a["bbox"][0], 0.1, places=3)
        self.assertAlmostEqual(a["bbox"][1], 0.1, places=3)
        self.assertAlmostEqual(a["bbox"][2], 0.8, places=3)
        self.assertAlmostEqual(a["bbox"][3], 0.1, places=3)

    def test_touch_text_anchor_reads_line(self):
        from backend.agents import retrieval
        anchor = {"name": "你好世界", "desc": "你好世界", "kind": "text",
                  "bbox": [0.1, 0.1, 0.8, 0.1]}
        content = SimpleNamespace(objects=[anchor], scene="")
        res = retrieval.recognize_touch(content, 0.5, 0.15, name="你好世界")
        self.assertTrue(res["matched"])
        self.assertEqual(res["kind"], "text")
        self.assertEqual(res["description"], "你好世界")


if __name__ == "__main__":
    unittest.main()