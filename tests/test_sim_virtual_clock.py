"""仿真虚拟时钟 helpers 的单测：锁住确定性时序根因修复。

sim_camera 偶发 FAIL 的根因是宿主掉帧时 int(now*30)%3 手检测时隙混叠、
翻页门控采样饿死。VirtualClock 每帧恒定 +1/60s 解耦墙钟，这里验证 helpers
本身正确，且虚拟 60fps 下手检测时隙规律命中（不会整段不跑）。
"""
import time as real_time
import unittest

from tools.sim_camera import VirtualClock, _TimeShim, _FrameClock


class TestVirtualClock(unittest.TestCase):
    def test_advance_fixed_dt(self):
        vc = VirtualClock(fps=60.0, base=1000.0)
        self.assertEqual(vc.perf_counter(), 1000.0)
        vc.advance()
        self.assertAlmostEqual(vc.perf_counter(), 1000.0 + 1 / 60, places=9)
        for _ in range(59):
            vc.advance()
        self.assertAlmostEqual(vc.perf_counter(), 1001.0, places=6)

    def test_frame_clock_one_advance_per_tick(self):
        vc = VirtualClock()
        clk = _FrameClock(vc)
        t0 = vc.perf_counter()
        ms = clk.tick(60)
        self.assertEqual(ms, int(vc.dt * 1000))
        self.assertAlmostEqual(vc.perf_counter() - t0, vc.dt, places=9)
        self.assertAlmostEqual(clk.get_fps(), 60.0, places=6)

    def test_time_shim_redirects_and_delegates(self):
        vc = VirtualClock(base=1000.0)
        shim = _TimeShim(vc, real_time)
        self.assertEqual(shim.perf_counter(), 1000.0)
        self.assertEqual(shim.monotonic(), 1000.0)
        vc.advance()
        self.assertEqual(shim.perf_counter(), vc.t)
        self.assertIs(shim.strftime, real_time.strftime)
        self.assertAlmostEqual(shim.time(), real_time.time(), delta=2.0)

    def test_hand_slot_gate_not_starved_at_virtual_60fps(self):
        # 手检测门 int(now*30)%3==0：虚拟 60fps 下 60 帧应规律命中约 1/3，
        # 绝不会像掉帧混叠那样整段为 0。>=12 留足浮点抖动余量。
        vc = VirtualClock(fps=60.0, base=1000.0)
        hits = 0
        for _ in range(60):
            if int(vc.perf_counter() * 30) % 3 == 0:
                hits += 1
            vc.advance()
        self.assertGreaterEqual(hits, 12)


if __name__ == "__main__":
    unittest.main()