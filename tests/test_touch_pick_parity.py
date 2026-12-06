"""B1 根治回归：真机 _object_near 与离线 eval_touch 判定一致性。

背景：真机用 0.12 页 + 到 bbox 矩形最短距离，离线 eval_touch 曾走
backend.retrieval.recognize_touch 的 0.08 + 中心点距离，同一触点两套答案。
修复后两者共用 app.touch_pick.pick_object_near，本文件锁住这条约束。

运行：python -m unittest tests.test_touch_pick_parity -v
"""
import types
import unittest
from unittest import mock

from app import config as C
from app.main import App
from app.touch_pick import DEFAULT_TOUCH_MAX_D, pick_object_near
from backend.agents.retrieval import recognize_touch


def _objects():
    """两对象页：避免单锚点兜底掩盖判定差异。"""
    return [
        {"name": "小和尚", "desc": "小和尚在挑水", "kind": "object",
         "bbox": [0.20, 0.20, 0.10, 0.10]},
        {"name": "水桶", "desc": "木桶放在地上", "kind": "object",
         "bbox": [0.60, 0.60, 0.10, 0.10]},
    ]


def _fake_app(objects):
    """_object_near 只依赖 objects / _last_pick_d / C.TOUCH_LOCAL_VLM。"""
    return types.SimpleNamespace(objects=objects, _last_pick_d=None)


class TestParity(unittest.TestCase):
    def test_default_max_d_is_real_device_012(self):
        self.assertEqual(DEFAULT_TOUCH_MAX_D, 0.12)
        self.assertEqual(App._object_near.__defaults__[-1], 0.12)

    def test_app_wrapper_matches_pure_function(self):
        """同一输入下 App._object_near 与共享函数必须给同一对象与同一距离。"""
        objects = _objects()
        points = [(0.25, 0.25), (0.32, 0.25), (0.42, 0.25),
                  (0.50, 0.50), (0.95, 0.95)]
        for vlm in (True, False):
            with mock.patch.object(C, "TOUCH_LOCAL_VLM", vlm):
                for u, v in points:
                    fake = _fake_app(objects)
                    got_app = App._object_near(fake, u, v)
                    got_pure, dist = pick_object_near(
                        objects, u, v, touch_local_vlm=vlm)
                    self.assertIs(got_app, got_pure,
                                  f"parity broken at ({u},{v}) vlm={vlm}")
                    self.assertEqual(fake._last_pick_d, dist)

    def test_012_boundary_is_inclusive(self):
        """距 bbox 右边界 0.12 命中，0.13 不命中（非单锚点页）。"""
        objects = _objects()
        picked, _ = pick_object_near(objects, 0.42, 0.25,
                                     touch_local_vlm=True)
        self.assertEqual(picked["name"], "小和尚")
        picked, dist = pick_object_near(objects, 0.43, 0.25,
                                        touch_local_vlm=True)
        self.assertIsNone(picked)
        self.assertIsNone(dist)

    def test_same_distance_prefers_smaller_box(self):
        """同距取小框：大框先出现也不能抢走小框。"""
        objects = [
            {"name": "大框", "desc": "", "bbox": [0.10, 0.10, 0.30, 0.30]},
            {"name": "小框", "desc": "", "bbox": [0.50, 0.20, 0.04, 0.04]},
        ]
        # 点在两框之间（x=0.45）：到大框右边界 0.40、小框左边界 0.50 都是
        # 0.05，y=0.22 同时落在两框的 y 跨度内，故距离严格相等。
        picked, _ = pick_object_near(objects, 0.45, 0.22,
                                     touch_local_vlm=True)
        self.assertEqual(picked["name"], "小框")

    def test_named_object_wins_over_closer_unnamed(self):
        """乱码名不参与『有名字优先』，真正可读的名字即使稍远也优先。"""
        objects = [
            {"name": "rmywon", "desc": "", "bbox": [0.20, 0.20, 0.04, 0.04]},
            {"name": "小和尚", "desc": "", "bbox": [0.40, 0.20, 0.04, 0.04]},
        ]
        picked, _ = pick_object_near(objects, 0.28, 0.22,
                                     touch_local_vlm=True)
        self.assertEqual(picked["name"], "小和尚")

    def test_single_anchor_fallback_follows_vlm_switch(self):
        """单锚点兜底只在局部 VLM 关闭时出现，真机默认开关下不误命中。"""
        objects = [{"name": "太阳", "desc": "太阳在天上", "bbox": [0.2, 0.2, 0.05, 0.05]}]
        picked_on, dist_on = pick_object_near(objects, 0.9, 0.9,
                                              touch_local_vlm=True)
        self.assertIsNone(picked_on)
        self.assertIsNone(dist_on)
        picked_off, dist_off = pick_object_near(objects, 0.9, 0.9,
                                                touch_local_vlm=False)
        self.assertEqual(picked_off["name"], "太阳")
        self.assertIsNotNone(dist_off)


class TestEvalTouchUsesRealJudge(unittest.TestCase):
    def test_judge_matches_pure_function(self):
        import tools.eval_touch as et

        page = types.SimpleNamespace(objects=_objects())
        with mock.patch.object(C, "TOUCH_LOCAL_VLM", True):
            for u, v in [(0.25, 0.25), (0.42, 0.25), (0.95, 0.95)]:
                picked, _ = pick_object_near(page.objects, u, v)
                expected = picked["name"] if picked else ""
                self.assertEqual(et.judge(page, u, v), expected)

    def test_judge_diverges_from_legacy_008_semantics(self):
        """证明口径真的换了：旧 recognize_touch 中心距 0.10>0.08 判未命中，
        真机 bbox 矩形距 0.05<0.12 判命中。"""
        import tools.eval_touch as et

        page = types.SimpleNamespace(scene="", objects=[
            {"name": "小和尚", "desc": "", "bbox": [0.2, 0.2, 0.1, 0.1]},
        ])
        with mock.patch.object(C, "TOUCH_LOCAL_VLM", True):
            legacy = recognize_touch(page, 0.25, 0.35)
            got = et.judge(page, 0.25, 0.35)
        self.assertFalse(legacy["matched"])   # 中心距 0.10 > 0.08
        self.assertEqual(got, "小和尚")        # 矩形距 0.05 < 0.12

    def test_report_carries_judge_metadata(self):
        """输出报告必须自证口径，防止历史 0.08 数字被混进基线。"""
        import tools.eval_touch as et

        self.assertEqual(et.JUDGE_ALGORITHM, "app.touch_pick.pick_object_near")
        self.assertEqual(et.JUDGE_MAX_D, 0.12)


if __name__ == "__main__":
    unittest.main()
