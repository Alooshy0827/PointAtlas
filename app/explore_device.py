"""Desk geometry, unoccluded views and the PointAtlas device session."""
from __future__ import annotations

import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import httpx
import numpy as np

from . import config as C

# The footer is always outside the photographed surface. Coordinates refer to
# the same projected, letterboxed canvas as the calibration pattern.
LEFT, TOP, RIGHT, BOTTOM = .07, .07, .93, .77
WIDTH = 1280
HEIGHT = round(WIDTH * (BOTTOM - TOP) * C.OUT_H / ((RIGHT - LEFT) * C.OUT_W))


def relative_point(canvas_point):
    x, y = canvas_point[0] / C.OUT_W, canvas_point[1] / C.OUT_H
    if LEFT <= x <= RIGHT and TOP <= y <= BOTTOM:
        return (x - LEFT) / (RIGHT - LEFT), (y - TOP) / (BOTTOM - TOP)
    return None


def working_image(frame, calibration):
    sx = (WIDTH - 1) / ((RIGHT - LEFT) * C.OUT_W)
    sy = (HEIGHT - 1) / ((BOTTOM - TOP) * C.OUT_H)
    desk_to_image = np.array([[sx, 0, -LEFT * C.OUT_W * sx],
                              [0, sy, -TOP * C.OUT_H * sy], [0, 0, 1]])
    return cv2.warpPerspective(frame, desk_to_image @ calibration.matrix, (WIDTH, HEIGHT))


def view_changed(old, new):
    delta = cv2.absdiff(old, new)
    # Local changes also count, e.g. turning a small item on a large empty desk.
    hot = (delta > 26).astype(np.float32)
    return hot.mean() > .03 or cv2.blur(hot, (12, 12)).max() > .42


class ClearView:
    """Commit a new clean image only after hand-free, stationary observations."""
    def __init__(self):
        self.version = 0
        self.clear()

    def clear(self):
        self.jpeg = None
        self.saved = None
        self.candidate = None
        self.since = 0.

    def observe(self, frame, now):
        if frame is None:
            self.candidate = None
            return False
        small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (96, 54),
                           interpolation=cv2.INTER_AREA)
        if self.candidate is None or view_changed(self.candidate, small):
            self.candidate, self.since = small, now
            return False
        if now - self.since < .65 or self.saved is not None and not view_changed(self.saved, small):
            return False
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            return False
        self.saved, self.jpeg = small, encoded.tobytes()
        self.version += 1
        return True


@dataclass(frozen=True)
class Selection:
    version: int
    serial: int


class DeskSession:
    """One child, one server session. Only the newest operation may be displayed."""
    def __init__(self, base_url):
        self.client = httpx.Client(base_url=base_url.rstrip('/'), timeout=httpx.Timeout(75., connect=4.))
        try:
            r = self.client.post('/api/explore/session', json={})
            r.raise_for_status()
            self.client.headers['Authorization'] = 'Bearer ' + r.json()['token']
        except Exception:
            self.client.close()
            raise
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='pointatlas')
        self.current = Selection(0, 0)
        self.upload: Future | None = None
        self.pending: Future | None = None
        self.jpeg = None

    def set_view(self, view):
        self.interrupt()
        self.current = Selection(view.version, 0)
        self.jpeg, self.upload = view.jpeg, None

    def _json(self, route, data):
        r = self.client.post('/api/explore/' + route, json=data)
        r.raise_for_status()
        return r.json()

    def _upload(self, version, jpeg):
        r = self.client.post('/api/explore/image', data={'version': str(version)},
                             files={'file': ('desk.jpg', jpeg, 'image/jpeg')})
        r.raise_for_status()

    def interrupt(self):
        old = self.current
        self.current = Selection(old.version, old.serial + 1)
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
        if self.upload is not None and old.serial:
            self.pool.submit(self._json, 'stop', {'version': old.version, 'selection': self.current.serial})

    def point(self, xy, question=''):
        if self.jpeg is None:
            return
        if self.pending is not None:
            self.pending.cancel()
        key = Selection(self.current.version, self.current.serial + 1)
        self.current = key
        if self.upload is None or self.upload.done() and self.upload.exception():
            self.upload = self.pool.submit(self._upload, key.version, self.jpeg)
        def resolve(upload):
            upload.result()
            if self.current != key:
                return None
            return self._json('point', dict(version=key.version, selection=key.serial,
                                            request_id=uuid.uuid4().hex, x=xy[0], y=xy[1],
                                            question=question))
        self.pending = self.pool.submit(resolve, self.upload)

    def result(self):
        future = self.pending
        if future is None or not future.done():
            return None
        self.pending = None
        try:
            data = future.result()
        except httpx.HTTPStatusError as exc:
            expired = exc.response.status_code in (401, 403, 404)
            return {'text': '探索连接已过期，请重新启动投影端。' if expired else '这次没连好，再指一下试试。'}
        except (httpx.HTTPError, ValueError):
            return {'text': '暂时连不上探索服务，再指一下试试。'}
        if data and Selection(data['version'], data['selection']) == self.current:
            return data
        return None

    def close(self):
        self.interrupt()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.client.close()
