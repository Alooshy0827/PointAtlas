"""MediaPipe Tasks HandLandmarker 适配层。

为什么换：官方 HandLandmarker 自带手掌检测、21 点、左右手、VIDEO 模式跟踪，
CPU 约 17ms（Pixel 6 基准）；比自写 ONNX 前处理 + 肤色兜底稳定，尤其暖光/
深肤色/手快速移动时。保留 `HAND_BACKEND=onnx` 一键回滚旧链路。

模型：models/hand/hand_landmarker.task（7.8MB，官方 float16 完整版）。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import cv2
import numpy as np

from . import config as C
from .hand import HandResult, _classify_from_landmarks

WRIST = 0
THUMB_TIP = 4
INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP = 5, 9, 13, 17
INDEX_TIP = 8


def model_path() -> Path:
    p = Path(os.getenv("POINTATLAS_HAND_MP_MODEL", C.HAND_MP_MODEL))
    return p if p.is_absolute() else Path(C.ASSET_ROOT) / p


def available() -> bool:
    try:
        import mediapipe  # noqa: F401
    except Exception:
        return False
    return model_path().is_file()


class MediaPipeHandTracker:
    source = "mediapipe"

    def __init__(self, model: str | Path | None = None):
        import mediapipe as mp
        from mediapipe.tasks import python as mpp
        from mediapipe.tasks.python import vision

        self._mp = mp
        self._last_ts = 0
        opts = vision.HandLandmarkerOptions(
            base_options=mpp.BaseOptions(
                model_asset_path=str(model or model_path())),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=max(1, int(C.HAND_MP_MAX_HANDS)),
            min_hand_detection_confidence=C.HAND_MP_MIN_HAND_CONF,
            min_hand_presence_confidence=C.HAND_MP_MIN_PRESENCE,
            min_tracking_confidence=C.HAND_MP_MIN_TRACKING,
        )
        self._detector = vision.HandLandmarker.create_from_options(opts)
        print(f"[hand] 已加载 MediaPipe HandLandmarker：{model or model_path()}")

    def _next_ts(self) -> int:
        ts = int(time.perf_counter() * 1000)
        if ts <= self._last_ts:
            ts = self._last_ts + 1
        self._last_ts = ts
        return ts

    def detect(self, frame: np.ndarray) -> HandResult | None:
        if frame is None or frame.size == 0:
            return None
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_img = self._mp.Image(
            image_format=self._mp.ImageFormat.SRGB,
            data=np.ascontiguousarray(rgb))
        try:
            res = self._detector.detect_for_video(mp_img, self._next_ts())
        except Exception as exc:                     # noqa: BLE001
            print(f"[hand] MediaPipe 推理失败：{exc}")
            return None
        if not res.hand_landmarks:
            return None

        h, w = frame.shape[:2]
        best = None
        best_key = None
        for i, lm in enumerate(res.hand_landmarks):
            pts = np.array([[float(p.x) * w, float(p.y) * h, float(p.z) * w]
                            for p in lm], dtype=np.float32)
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            area = max(1.0, (x1 - x0) * (y1 - y0))
            gesture = _classify_from_landmarks(pts)
            scale = max(1.0, float(np.linalg.norm(
                pts[MIDDLE_MCP, :2] - pts[WRIST, :2])))
            pinch = float(np.linalg.norm(
                pts[THUMB_TIP, :2] - pts[INDEX_TIP, :2])) / scale
            # 两只手时只优先食指伸出的手；扶书时拇指/食指靠近不算交互。
            key = (1 if gesture in ("point", "left", "right") else 0, area)
            if best_key is None or key > best_key:
                handed = ""
                try:
                    handed = res.handedness[i][0].display_name or ""
                except Exception:
                    pass
                best_key = key
                best = (area, pts, handed, gesture, pinch)

        if best is None:
            return None
        _, pts, handed, gesture, pinch = best
        palm = pts[[INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP], :2].mean(axis=0)
        bx, by = int(pts[:, 0].min()), int(pts[:, 1].min())
        bw = int(pts[:, 0].max() - bx)
        bh = int(pts[:, 1].max() - by)
        return HandResult(
            bbox=(bx, by, bw, bh),
            tip=(float(pts[INDEX_TIP, 0]), float(pts[INDEX_TIP, 1])),
            palm=(float(palm[0]), float(palm[1])),
            landmarks=pts,
            gesture=gesture,
            source="mediapipe",
            pinch=pinch,
            handedness=handed or None,
        )
