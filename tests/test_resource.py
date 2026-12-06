"""资源编排：GPU 租约互斥、预算门控、ComfyUI 按需启动开关。

全部离线：torch 只在 vram_gb() 里 import，这里全部 mock 掉，不碰真显卡。
"""
import os
import threading
import time
import unittest
from unittest import mock

from backend import resource

VRAM_AMPLE = {"free_gb": 15.9, "total_gb": 16.0, "allocated_gb": 0.1}
VRAM_TIGHT = {"free_gb": 2.0, "total_gb": 16.0, "allocated_gb": 14.0}
RAM_AMPLE = {"total_gb": 32.0, "avail_gb": 30.0}
RAM_TIGHT = {"total_gb": 32.0, "avail_gb": 4.0}
RAM_MEDIUM = {"total_gb": 32.0, "avail_gb": 15.0}


class TestLease(unittest.TestCase):
    def test_interactive_preempts_comfy_across_threads(self):
        started, release, errors = threading.Event(), threading.Event(), []

        def holder():
            try:
                with resource.gpu_lease("comfy", timeout=2):
                    started.set()
                    release.wait(5)
            except Exception as exc:   # pragma: no cover - 失败即测试失败
                errors.append(exc)

        t = threading.Thread(target=holder)
        with mock.patch.object(resource, "unload_torch_models", return_value=[]), \
             mock.patch.object(resource, "_release_comfy_for_torch"), \
             mock.patch.object(resource.COMFY, "interrupt",
                               side_effect=release.set) as interrupt:
            t.start()
            self.assertTrue(started.wait(5))
            with resource.gpu_lease("torch", timeout=1.0):
                self.assertEqual(resource._owner(), "torch")
            interrupt.assert_called_once()
            t.join(5)
        self.assertEqual(errors, [])
        self.assertIsNone(resource._owner())

    def test_nested_same_kind_is_reentrant(self):
        with mock.patch.object(resource, "_release_comfy_for_torch"):
            with resource.gpu_lease("torch", timeout=0.5):
                with resource.gpu_lease("torch", timeout=0.5):
                    self.assertEqual(resource._owner(), "torch")
                self.assertEqual(resource._owner(), "torch")
        self.assertIsNone(resource._owner())

    def test_released_on_exception(self):
        with mock.patch.object(resource, "_release_comfy_for_torch"):
            with self.assertRaises(ValueError):
                with resource.gpu_lease("torch", timeout=0.5):
                    raise ValueError("boom")
        self.assertIsNone(resource._owner())

    def test_comfy_lease_unloads_torch_first(self):
        with mock.patch.object(resource, "unload_torch_models",
                               return_value=["tts"]) as unload:
            with resource.gpu_lease("comfy", timeout=0.5):
                pass
        unload.assert_called_once()

    def test_comfy_busy_reflects_owner(self):
        self.assertFalse(resource.comfy_busy())
        with mock.patch.object(resource, "_release_comfy_for_torch"):
            with resource.gpu_lease("torch", timeout=0.5):
                self.assertFalse(resource.comfy_busy())
        with mock.patch.object(resource, "unload_torch_models", return_value=[]):
            with resource.gpu_lease("comfy", timeout=0.5):
                self.assertTrue(resource.comfy_busy())
        self.assertFalse(resource.comfy_busy())


class TestBudget(unittest.TestCase):
    def test_ensure_comfy_rejects_when_vram_short(self):
        with mock.patch.object(resource, "vram_gb", return_value=VRAM_TIGHT), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_AMPLE):
            with self.assertRaises(resource.ResourceBusy) as ctx:
                resource.ensure_comfy("minimax")
        self.assertIn("显存不足", str(ctx.exception))

    def test_ensure_comfy_rejects_when_ram_below_floor(self):
        with mock.patch.object(resource, "vram_gb", return_value=VRAM_AMPLE), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_TIGHT):
            with self.assertRaises(resource.ResourceBusy) as ctx:
                resource.ensure_comfy("minimax")
        self.assertIn("内存不足", str(ctx.exception))

    def test_ensure_comfy_tolerates_tight_ram(self):
        """内存只是偏紧（未破底线）要放行，让 pagefile 硬撑——实测能跑完。"""
        with mock.patch.object(resource, "vram_gb", return_value=VRAM_AMPLE), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_MEDIUM), \
             mock.patch.object(resource.COMFY, "start",
                               return_value={"running": True}) as start:
            out = resource.ensure_comfy("wan")
        self.assertTrue(out["running"])
        start.assert_called_once()
        self.assertEqual(resource.COMFY.busy, 0)

    def test_ensure_comfy_autostart_off(self):
        with mock.patch.dict(os.environ, {"VIDEO_COMFY_AUTOSTART": "0"}), \
             mock.patch.object(resource, "vram_gb", return_value=VRAM_AMPLE), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_AMPLE), \
             mock.patch.object(resource.COMFY, "running", return_value=False):
            with self.assertRaises(resource.ComfyUnavailable):
                resource.ensure_comfy("wan")
        self.assertEqual(resource.COMFY.busy, 0, "busy 计数必须回正")

    def test_budget_report_blocks(self):
        with mock.patch.object(resource, "vram_gb", return_value=VRAM_AMPLE), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_AMPLE):
            rep = resource.budget_report()
        self.assertTrue(rep["need"]["wan"]["ok"])
        self.assertTrue(rep["need"]["minimax"]["ok"])
        self.assertFalse(rep["need"]["wan"]["tight_ram"])

        with mock.patch.object(resource, "vram_gb", return_value=VRAM_TIGHT), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_AMPLE):
            rep = resource.budget_report()
        self.assertEqual(rep["need"]["wan"]["blocked_by"], "vram")

        # 内存偏紧不算阻塞，只打标记
        with mock.patch.object(resource, "vram_gb", return_value=VRAM_AMPLE), \
             mock.patch.object(resource, "ram_gb", return_value=RAM_MEDIUM):
            rep = resource.budget_report()
        self.assertTrue(rep["need"]["wan"]["ok"])
        self.assertTrue(rep["need"]["wan"]["tight_ram"])

    def test_autostart_flag_parsing(self):
        for raw, want in (("0", False), ("false", False), ("OFF", False),
                          ("1", True), ("yes", True), ("", True)):
            with mock.patch.dict(os.environ, {"VIDEO_COMFY_AUTOSTART": raw}):
                self.assertEqual(resource.autostart_enabled(), want, raw)


class TestComfyJob(unittest.TestCase):
    """comfy_job()：真实生成任务必须让空转看门狗闭嘴（14B 竖屏 >10 分钟）。"""

    def setUp(self):
        # 保存全局 COMFY 状态，测试后还原，避免污染其他用例
        self._saved = (resource.COMFY.proc, resource.COMFY.busy,
                       resource.COMFY.last_used)
        resource.COMFY.proc = mock.MagicMock()   # 有进程（truthy）
        resource.COMFY.busy = 0
        resource.COMFY.last_used = time.time() - resource.COMFY_IDLE_S - 60

    def tearDown(self):
        resource.COMFY.proc, resource.COMFY.busy, resource.COMFY.last_used = \
            self._saved

    def test_idle_watchdog_stops_when_not_busy(self):
        with mock.patch.object(resource.COMFY, "stop", return_value=True) as st:
            self.assertTrue(resource.COMFY.stop_if_idle())
            st.assert_called_once()

    def test_watchdog_blocked_inside_comfy_job(self):
        with mock.patch.object(resource.COMFY, "stop", return_value=True) as st:
            with resource.comfy_job():
                self.assertEqual(resource.COMFY.busy, 1)
                self.assertFalse(resource.COMFY.stop_if_idle(),
                                 "采样中看门狗绝不能杀进程")
                st.assert_not_called()
            self.assertEqual(resource.COMFY.busy, 0)
        # 出了 comfy_job：touch 会刷新 last_used，需要再空转过 COMFY_IDLE_S
        # 才会被回收——这正是长任务结束后给下游留的正常缓冲。
        resource.COMFY.last_used = time.time() - resource.COMFY_IDLE_S - 60
        with mock.patch.object(resource.COMFY, "stop", return_value=True) as st:
            self.assertTrue(resource.COMFY.stop_if_idle())
            st.assert_called_once()

    def test_comfy_job_touch_updates_last_used(self):
        old = resource.COMFY.last_used
        with resource.comfy_job():
            self.assertGreater(resource.COMFY.last_used, old)
        self.assertGreaterEqual(resource.COMFY.last_used, old)

    def test_comfy_job_released_on_exception(self):
        with self.assertRaises(RuntimeError):
            with resource.comfy_job():
                self.assertEqual(resource.COMFY.busy, 1)
                raise RuntimeError("boom")
        self.assertEqual(resource.COMFY.busy, 0, "异常退出 busy 也必须回正")


if __name__ == "__main__":
    unittest.main()
