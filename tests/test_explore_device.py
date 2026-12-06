"""Synthetic camera geometry and device race regressions. No camera or web needed."""
import threading
import unittest
from unittest.mock import patch

import cv2
import httpx
import numpy as np

from app import config as C
from app.calib import Calibration
from app.explore_device import (TOP, LEFT, RIGHT, BOTTOM, ClearView, DeskSession,
                                relative_point, working_image)


class DeviceTest(unittest.TestCase):
    def test_projected_fingertip_hits_same_patch_in_uploaded_image(self):
        cal = Calibration([], [], np.eye(3).tolist(), 0, 0, 0)
        frame = np.zeros((C.OUT_H, C.OUT_W, 3), dtype=np.uint8)
        for rx, ry in ((.15, .26), (.82, .7)):
            point = (round(C.OUT_W * (LEFT + rx * (RIGHT - LEFT))),
                     round(C.OUT_H * (TOP + ry * (BOTTOM - TOP))))
            cv2.circle(frame, point, 12, (255, 255, 255), -1)
            image = working_image(frame, cal)
            px, py = relative_point(point)
            self.assertGreater(image[round(py * (image.shape[0]-1)), round(px * (image.shape[1]-1))].mean(), 240)
        self.assertIsNone(relative_point((C.OUT_W / 2, C.OUT_H * .92)))

    def test_stationary_and_clear_before_changing_view(self):
        view = ClearView()
        frame = np.zeros((200, 300, 3), dtype=np.uint8)
        self.assertFalse(view.observe(frame, 0))
        self.assertTrue(view.observe(frame, 1))
        changed = frame.copy()
        changed[60:105, 80:125] = 240
        self.assertFalse(view.observe(changed, 1.2))
        self.assertFalse(view.observe(None, 2))   # finger obscures the picture
        self.assertFalse(view.observe(changed, 2.1))
        self.assertTrue(view.observe(changed, 3))
        self.assertFalse(view.observe(changed, 4))
        self.assertEqual(view.version, 2)

    def test_slow_answer_from_old_face_is_discarded(self):
        first = threading.Event()
        release = threading.Event()
        posted = []
        def handle(r):
            import json
            route = r.url.path.rsplit('/', 1)[-1]
            if route == 'session':
                return httpx.Response(200, json={'token':'local-test'})
            if route != 'point':
                return httpx.Response(200, json={})
            point = json.loads(r.content)
            posted.append(point)
            if point['version'] == 1:
                first.set()
                release.wait(4)
            return httpx.Response(200, json=dict(version=point['version'], selection=point['selection'], text=str(point['x'])))
        client = httpx.Client(base_url='http://test', transport=httpx.MockTransport(handle))
        with patch('app.explore_device.httpx.Client', return_value=client):
            session = DeskSession('http://test')
        try:
            view = ClearView()
            view.version, view.jpeg = 1, b'image1'
            session.set_view(view)
            session.point((.2, .3))
            self.assertTrue(first.wait(3))
            view.version, view.jpeg = 2, b'image2'
            session.set_view(view)
            session.point((.7, .4))
            session.pending.result(3)
            self.assertEqual(session.result()['text'], '0.7')
            release.set()
            self.assertIsNone(session.result())
            self.assertEqual(len(posted), 2)
        finally:
            release.set()
            session.close()


if __name__ == '__main__':
    unittest.main()
