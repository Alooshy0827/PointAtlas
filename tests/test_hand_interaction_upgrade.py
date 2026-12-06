"""五修：MediaPipe/捏合点击/置信度澄清/指代融合的离线回归。"""
import unittest

from app import hand, state
from backend import interaction


class TestPinchTap(unittest.TestCase):
    def test_pinch_needs_two_frames_and_fires_once(self):
        det = hand.PinchTapDetector(on_ratio=0.30, off_ratio=0.48,
                                    hold_frames=2, cooldown_s=0.4)
        self.assertFalse(det.update(0.20, 0.0).pressed)
        self.assertTrue(det.update(0.20, 0.05).pressed)
        self.assertFalse(det.update(0.20, 0.10).pressed)
        ev = det.update(0.60, 0.15)
        self.assertTrue(ev.released)
        self.assertTrue(ev.tap)

    def test_reset_on_no_hand(self):
        det = hand.PinchTapDetector()
        det.update(0.1, 0.0)
        ev = det.update(None, 0.1)
        self.assertFalse(ev.pressed)
        self.assertFalse(ev.holding)


class TestPointPressState(unittest.TestCase):
    def test_point_press_enters_s4a(self):
        m = state.StateMachine()
        m.state = state.State.S4
        sig = state.Signals(book_present=True, point_press=True)
        out = m.tick(sig, 1.0)
        self.assertTrue(out)
        self.assertEqual(out[0].dst, state.State.S4A)
        self.assertEqual(out[0].reason, "point.press")


class TestClarifyAndDeictic(unittest.TestCase):
    def _index(self):
        return {
            "scenes": [],
            "entities": [{
                "entity_id": "e1", "name": "小猫", "aliases": [],
                "visible": [{"shot_id": "s1", "start_ms": 0, "end_ms": 10000,
                             "bbox_xywh_norm": [0.2, 0.2, 0.2, 0.2]}]}],
            "texts": [
                {"text": "积木城堡", "start_ms": 1000, "end_ms": 5000,
                 "bbox_xywh_norm": [0.1, 0.1, 0.2, 0.1]},
                {"text": "城堡", "start_ms": 1000, "end_ms": 5000,
                 "bbox_xywh_norm": [0.1, 0.1, 0.1, 0.1]},
            ],
        }

    def test_weak_text_match_asks_clarify(self):
        idx = self._index()
        mem = {}
        out = interaction.respond(idx, "高亮积木城堡没有倒",
                                  frame_time_ms=1000, language="zh",
                                  memory=mem)
        self.assertIn("clarify", out)
        self.assertEqual(len(out["clarify"]["options"]), 2)
        # 下一句“第一个”继续解析，不再重新猜
        out2 = interaction.respond(idx, "第一个", frame_time_ms=1000,
                                   language="zh", memory=mem)
        self.assertTrue(any(a.get("type") == "highlight_text"
                            for a in out2.get("actions") or []))

    def test_deictic_uses_point(self):
        idx = self._index()
        out = interaction.respond(idx, "这是什么？", frame_time_ms=1000,
                                  language="zh", memory={},
                                  point_xy=[0.3, 0.3])
        self.assertIn("小猫", out.get("answer", ""))
        self.assertTrue(any(a.get("type") == "highlight_entity"
                            for a in out.get("actions") or []))


if __name__ == "__main__":
    unittest.main()
