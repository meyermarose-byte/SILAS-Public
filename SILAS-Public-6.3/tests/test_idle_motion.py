"""Deterministic timing and rendering checks for restrained idle observation."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import math
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from silas.eye import IrisWidget


class IdleMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.eye = IrisWidget()
        self.eye.timer.stop()
        self.eye.resize(500,500)

    def tearDown(self):
        self.eye.close()
        self.eye.deleteLater()
        self.qt.processEvents()

    def test_glances_are_infrequent_small_smooth_and_return_to_centre(self):
        lengths, speeds = [], []
        previous = QPointF(self.eye.gaze)
        for _ in range(60*60):
            self.eye.advance_gaze(1/60)
            lengths.append(math.hypot(self.eye.gaze.x(),self.eye.gaze.y()))
            delta = self.eye.gaze-previous
            speeds.append(math.hypot(delta.x(),delta.y())*60)
            previous = QPointF(self.eye.gaze)
        self.assertEqual(max(lengths[:7*60]),0)
        self.assertGreater(max(lengths),.008)
        self.assertLess(max(lengths),.024)
        self.assertLess(max(speeds),.02)
        self.assertGreater(sum(value < .001 for value in lengths),len(lengths)*.5)
        self.assertLess(lengths[-1],.001)

    def test_listening_settles_gently_and_holds_attention(self):
        self.eye.gaze = QPointF(.02,-.01)
        initial = QPointF(self.eye.gaze)
        self.eye.set_state('listening')
        self.assertEqual(self.eye.gaze,initial)
        self.eye.advance_gaze(1/60)
        self.assertGreater(self.eye.gaze.x(),.018)
        self.assertLess(self.eye.gaze.x(),.02)
        for _ in range(5*60):
            self.eye.advance_gaze(1/60)
        self.assertLess(math.hypot(self.eye.gaze.x(),self.eye.gaze.y()),.00001)
        self.assertLess(self.eye.idle_motion,.00001)
        self.eye.set_state('idle')
        for _ in range(6*60):
            self.eye.advance_gaze(1/60)
        self.assertLess(math.hypot(self.eye.gaze.x(),self.eye.gaze.y()),.00001)

    def test_timing_is_consistent_at_different_frame_rates(self):
        other = IrisWidget()
        other.timer.stop()
        try:
            for _ in range(11*60):
                self.eye.advance_gaze(1/60)
            for _ in range(11*120):
                other.advance_gaze(1/120)
            self.assertAlmostEqual(self.eye.gaze.x(),other.gaze.x(),delta=.0005)
            self.assertAlmostEqual(self.eye.gaze.y(),other.gaze.y(),delta=.0005)
        finally:
            other.close()
            other.deleteLater()

    def test_fibre_drift_is_visible_without_moving_the_pupil_or_aperture(self):
        with patch('silas.eye.time.monotonic', return_value=self.eye.started+2):
            self.eye.idle_motion = 0
            still = self.eye.grab().toImage()
            self.eye.idle_motion = 1
            moving = self.eye.grab().toImage()
        self.assertNotEqual(bytes(still.constBits()),bytes(moving.constBits()))
        # Drift changes fibre curvature only, leaving the central pupil intact.
        crops = [image.copy(220,220,60,60) for image in (still,moving)]
        self.assertEqual(bytes(crops[0].constBits()),bytes(crops[1].constBits()))
        self.eye.gaze = QPointF(.02,-.01)
        with patch('silas.eye.time.monotonic', return_value=self.eye.started+2):
            shifted = self.eye.grab().toImage()
        # Outer diaphragm pixels stay fixed even during a gaze excursion.
        for y in range(30,470,4):
            for x in range(30,470,4):
                if math.hypot(x-250,y-250)>190:
                    self.assertEqual(moving.pixel(x,y),shifted.pixel(x,y))
