"""运行期死帧判定：必须在全幅上算帧差，缩略图会把噪声平均掉导致误判。"""
import threading
import unittest
from unittest import mock

import numpy as np

from app import camera, config as C


class _DeadStub:
    """只带 _dead_frame 需要的字段，避免开真实相机。"""

    def __init__(self):
        self._last_gray = None
        self._dead_n = 0


class TestImageFrameSource(unittest.TestCase):
    def _write(self, color):
        import cv2
        import tempfile
        from pathlib import Path
        p = Path(tempfile.mkdtemp()) / "frame.png"
        cv2.imwrite(str(p), np.full((180, 320, 3), color, dtype=np.uint8))
        return str(p)

    def test_synthetic_adds_desk_border(self):
        cap = camera._ImageCap(self._write(255), 320, 180, synthetic=True)
        ok, frame = cap.read()
        self.assertTrue(ok)
        # 合成模式：原图只占中间，左上角是深色桌面
        self.assertLess(int(frame[0, 0].mean()), 80)
        self.assertGreater(int(frame[90, 160].mean()), 200)

    def test_full_frame_keeps_image_edges(self):
        cap = camera._ImageCap(self._write(255), 320, 180, synthetic=False)
        ok, frame = cap.read()
        self.assertTrue(ok)
        # 整帧模式：原图铺满，不再套桌面
        self.assertGreater(int(frame[0, 0].mean()), 240)
        self.assertEqual(frame.shape, (180, 320, 3))


class TestDeadFrame(unittest.TestCase):
    def test_live_static_scene_not_dead(self):
        # 安静看书：画面静止但有传感器噪声。缩略图 diff≈0.1 会被误判死帧，
        # 全幅 diff≈1.5 远高于阈值，连续多帧都不该判死。
        stub = _DeadStub()
        rng = np.random.default_rng(0)
        base = rng.integers(40, 200, (1080, 1920, 3), dtype=np.uint8)
        for _ in range(12):
            frame = np.clip(
                base.astype(np.float32) + rng.normal(0, 2.0, base.shape),
                0, 255).astype(np.uint8)
            self.assertFalse(camera.Camera._dead_frame(stub, frame))

    def test_frozen_feed_flagged_dead(self):
        # 真正冻结（OBS/驱动卡住）：每帧完全相同，diff=0，连续 N 次后判死。
        stub = _DeadStub()
        frame = np.full((1080, 1920, 3), 128, dtype=np.uint8)
        results = [camera.Camera._dead_frame(stub, frame)
                   for _ in range(C.CAM_DEAD_FRAME_N + 2)]
        self.assertFalse(any(results[:C.CAM_DEAD_FRAME_N]))
        self.assertTrue(all(results[C.CAM_DEAD_FRAME_N:]))

    def test_resolution_change_does_not_stick(self):
        # 重连后分辨率变化：形状不匹配那帧跳过帧差、更新基准，下一帧恢复判定，
        # 不能因 absdiff 抛异常而永久卡在"永不判死"。
        stub = _DeadStub()
        big = np.full((1080, 1920, 3), 128, dtype=np.uint8)
        small = np.full((720, 1280, 3), 128, dtype=np.uint8)
        camera.Camera._dead_frame(stub, big)
        self.assertFalse(camera.Camera._dead_frame(stub, small))  # 形状变，跳过
        results = [camera.Camera._dead_frame(stub, small)
                   for _ in range(C.CAM_DEAD_FRAME_N + 1)]
        self.assertTrue(results[-1])                            # 恢复后能判死


class _FakeCap:
    def __init__(self, w, h, cc):
        self._w, self._h, self._cc = w, h, cc
        self.released = False

    def isOpened(self):
        return True

    def set(self, *a):
        pass

    def get(self, prop):
        import cv2
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return self._w
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return self._h
        if prop == cv2.CAP_PROP_FOURCC:
            return cv2.VideoWriter_fourcc(*self._cc)
        if prop == cv2.CAP_PROP_FPS:
            return 30.0
        return 0

    def release(self):
        self.released = True

    def read(self):
        return True, np.zeros((self._h, self._w, 3), np.uint8)


class TestFingerprintEnforcement(unittest.TestCase):
    def test_open_camera_skips_mismatched_device(self):
        """重连强制指纹：分辨率/编码不符的候选必须跳过，不能静默换相机。"""
        import cv2
        caps = {1: _FakeCap(1280, 720, "MJPG"),   # 另一台相机（分辨率不符）
                0: _FakeCap(1920, 1080, "MJPG")}  # 原设备
        match = {"w": 1920, "h": 1080, "fourcc": "MJPG"}
        with mock.patch.object(camera, "_alive", lambda cap: (True, 5.0)), \
                mock.patch.object(camera, "_configure", lambda *a: None), \
                mock.patch.object(camera.cv2, "VideoCapture",
                                  lambda idx, *a: caps[idx]):
            cap, idx = camera.open_camera(prefer=1, match=match)
        self.assertEqual(idx, 0)
        self.assertTrue(caps[1].released)      # 不符的被释放跳过
        self.assertFalse(caps[0].released)

    def test_open_camera_no_match_accepts_first_alive(self):
        caps = {1: _FakeCap(1920, 1080, "MJPG")}
        with mock.patch.object(camera, "_alive", lambda cap: (True, 5.0)), \
                mock.patch.object(camera, "_configure", lambda *a: None), \
                mock.patch.object(camera.cv2, "VideoCapture",
                                  lambda idx, *a: caps.get(idx, _FakeCap(0, 0, ""))):
            cap, idx = camera.open_camera(prefer=1)
        self.assertEqual(idx, 1)


class _FrozenCap:
    def __init__(self, frame, fail_once=False):
        self.frame = frame
        self.fail_once = fail_once
        self.released = False

    def read(self):
        if self.fail_once:
            self.fail_once = False
            return False, None
        return True, self.frame.copy()

    def get(self, prop):
        import cv2
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return self.frame.shape[1]
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return self.frame.shape[0]
        if prop == cv2.CAP_PROP_FPS:
            return 30.0
        return 0

    def release(self):
        self.released = True


def _bare_read_cam(cap):
    cam = camera.Camera.__new__(camera.Camera)
    cam.cap = cap
    cam.index = 1
    cam.t_last = 0.0
    cam.fps = 0.0
    cam._dead_n = 0
    cam._last_gray = None
    cam._frame_n = 0
    cam._frozen = False
    cam.fingerprint = {"index": 1, "w": 1920, "h": 1080,
                       "fourcc": "MJPG", "fps": 30.0}
    cam._reopen_thread = None
    cam._reopen_ok = None
    return cam


class TestFrozenLatch(unittest.TestCase):
    def test_frozen_feed_latches_until_reopen_succeeds(self):
        frozen = np.full((1080, 1920, 3), 128, dtype=np.uint8)
        cam = _bare_read_cam(_FrozenCap(frozen))
        for _ in range(200):
            cam.read()
            if cam._frozen:
                break
        self.assertTrue(cam._frozen)
        # 锁存后每次都必须失败：主循环才能攒满 15 帧连续失败并重连。
        failures = 0
        for _ in range(20):
            ok, frame, _ = cam.read()
            self.assertFalse(ok)
            self.assertIsNone(frame)
            failures += 1
        self.assertGreaterEqual(failures, 15)

        live = np.random.default_rng(1).integers(
            40, 200, (1080, 1920, 3), dtype=np.uint8)
        with mock.patch.object(camera, "open_camera",
                               return_value=(_FrozenCap(live), 1)):
            self.assertTrue(cam._reopen_sync())
        self.assertFalse(cam._frozen)
        ok, frame, _ = cam.read()
        self.assertTrue(ok)
        self.assertIsNotNone(frame)

    def test_live_noise_feed_never_latches(self):
        rng = np.random.default_rng(2)
        base = rng.integers(40, 200, (1080, 1920, 3), dtype=np.uint8)
        cam = _bare_read_cam(_FrozenCap(base))
        # 每帧加一点传感器噪声，模拟"安静看书"而不是冻结。
        def noisy_read():
            return True, np.clip(
                base.astype(np.float32) + rng.normal(0, 2.0, base.shape),
                0, 255).astype(np.uint8)
        cam.cap.read = noisy_read
        for _ in range(40):
            ok, _, _ = cam.read()
            self.assertTrue(ok)
        self.assertFalse(cam._frozen)

    def test_single_read_failure_does_not_latch(self):
        live = np.random.default_rng(3).integers(
            40, 200, (1080, 1920, 3), dtype=np.uint8)
        cam = _bare_read_cam(_FrozenCap(live, fail_once=True))
        ok, _, _ = cam.read()
        self.assertFalse(ok)
        self.assertFalse(cam._frozen)
        ok, _, _ = cam.read()
        self.assertTrue(ok)
        self.assertFalse(cam._frozen)


class TestAsyncReopen(unittest.TestCase):
    def _bare_cam(self):
        cam = camera.Camera.__new__(camera.Camera)
        cam.cap = None
        cam.index = 1
        cam.fingerprint = {"index": 1, "w": 1920, "h": 1080,
                           "fourcc": "MJPG", "fps": 30.0}
        cam._reopen_thread = None
        cam._reopen_ok = None
        return cam

    def test_reopen_async_passes_fingerprint_and_polls(self):
        cam = self._bare_cam()
        old_fp = dict(cam.fingerprint)
        captured = {}
        fake_cap = mock.MagicMock()
        fake_cap.get.return_value = 0

        def fake_open(prefer=1, min_width=1280, match=None):
            captured["match"] = match
            return fake_cap, 1

        with mock.patch.object(camera, "open_camera", fake_open):
            self.assertEqual(cam.poll_reopen(), (False, False))
            cam.reopen_async()
            cam._reopen_thread.join(timeout=2.0)
            done, ok = cam.poll_reopen()
        self.assertTrue(done)
        self.assertTrue(ok)
        self.assertEqual(captured["match"], old_fp)   # 强制按原指纹找
        self.assertEqual(cam.poll_reopen(), (False, False))  # 取过即清

    def test_reopen_async_does_not_stack_threads(self):
        cam = self._bare_cam()
        gate = threading.Event()
        started = []

        def blocking_open(prefer=1, min_width=1280, match=None):
            started.append(1)
            gate.wait(timeout=2.0)
            return None, None

        with mock.patch.object(camera, "open_camera", blocking_open):
            cam.reopen_async()
            cam.reopen_async()        # 仍在重连，不应再开线程
            cam.reopen_async()
            self.assertEqual(len(started), 1)
            self.assertEqual(cam.poll_reopen(), (False, False))
            gate.set()
            cam._reopen_thread.join(timeout=2.0)
            done, ok = cam.poll_reopen()
        self.assertTrue(done)
        self.assertFalse(ok)          # open_camera 返回 None → 失败


if __name__ == "__main__":
    unittest.main()