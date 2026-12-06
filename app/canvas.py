"""标定/自检共用的画布工具（2026-11-14 自 app/main.py 拆出，代码未改动）。"""
from __future__ import annotations

import cv2
import numpy as np
import pygame

from . import config as C


def _canvas_surface(canvas: np.ndarray):
    """BGR 画布 → pygame 表面（只做一次，绘制时再缩放）。"""
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    return pygame.image.frombuffer(rgb.tobytes(), (w, h), "RGB")


def _dots_canvas(points) -> np.ndarray:
    """黑底 + 四个过曝白点：标定/漂移自检共用同一个靶。"""
    canvas = np.zeros((C.OUT_H, C.OUT_W, 3), np.uint8)
    for x, y in np.asarray(points).reshape(-1, 2):
        cv2.circle(canvas, (int(round(x)), int(round(y))),
                   int(C.CALIB_DOT_R_PX), (255, 255, 255), -1,
                   lineType=cv2.LINE_AA)
    return canvas
