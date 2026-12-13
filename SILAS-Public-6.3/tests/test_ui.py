"""Offscreen Qt tests; no real API requests or audio devices."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import time
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow
from silas.ui import SilasApp, main
from silas.eye import STATES

class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = QMainWindow()
        self.app = SilasApp(self.root, preview=True)
        self.root.show()
        self.qt.processEvents()

    def tearDown(self):
        self.root.close()
        self.root.deleteLater()
        self.qt.processEvents()

    def live(self):
        self.app.preview = False
        self.app.recorder = Mock()
        self.app.recorder.stop.return_value = b'wav'
        self.app.ready()

    def test_preview_has_no_services_and_renders_all_states_at_multiple_sizes(self):
        self.assertIsNone(self.app.recorder)
        self.assertIsNone(self.app.groq)
        self.assertIsNone(self.app.fish)
        self.assertFalse(self.app.talk.isEnabled())
        hashes = set()
        for size in [(520,640), (1200,1000)]:
            self.root.resize(*size)
            for state in STATES:
                self.app.preview_state(state)
                self.app.eye.last_frame = time.monotonic()-.1
                for _ in range(5):
                    self.app.eye.advance()
                self.qt.processEvents()
                image = self.app.eye.grab().toImage()
                self.assertFalse(image.isNull())
                hashes.add(bytes(image.constBits()))
        self.assertGreater(len(hashes), 5)
        self.assertFalse(self.app.preview_timer.isActive())

    def test_fullscreen_and_escape(self):
        QTest.keyClick(self.root, Qt.Key.Key_F11)
        self.qt.processEvents()
        self.assertTrue(self.root.isFullScreen())
        QTest.keyClick(self.root, Qt.Key.Key_Escape)
        self.qt.processEvents()
        self.assertFalse(self.root.isFullScreen())

    def test_mouse_hold_release_and_history_snapshot(self):
        self.live()
        self.app.history = [{'role':'user','content':'Earlier'}]
        with patch('silas.ui.threading.Thread') as thread:
            QTest.mousePress(self.app.talk, Qt.MouseButton.LeftButton)
            self.assertTrue(self.app.recording)
            self.assertEqual(self.app.eye.state,'listening')
            QTest.mouseRelease(self.app.talk, Qt.MouseButton.LeftButton)
            self.assertTrue(self.app.busy)
            self.assertFalse(self.app.talk.isEnabled())
            self.assertEqual(thread.call_args.kwargs['args'], (b'wav',self.app.history))
            self.assertIsNot(thread.call_args.kwargs['args'][1],self.app.history)
            self.app.recorder.start.assert_called_once()
            self.app.recorder.stop.assert_called_once()

    def test_space_repeat_focus_loss_and_recording_deadline(self):
        self.live()
        with patch('silas.ui.threading.Thread'):
            self.app.talk.setFocus()
            QTest.keyPress(self.app.talk, Qt.Key.Key_Space)
            self.assertTrue(self.app.recording)
            repeat = QKeyEvent(QEvent.Type.KeyPress,Qt.Key.Key_Space,Qt.KeyboardModifier.NoModifier,' ',True)
            self.qt.sendEvent(self.app.talk, repeat)
            self.app.recorder.start.assert_called_once()
            self.qt.sendEvent(self.qt,QEvent(QEvent.Type.ApplicationDeactivate))
            self.assertFalse(self.app.recording)
            self.app.ready()
            self.app.start_recording()
            self.app.started = time.monotonic()-31
            self.app.poll()
            self.assertFalse(self.app.recording)

    def test_queue_commits_bounded_history_and_retains_error(self):
        self.live()
        self.app.history = [{'role':'user','content':'old'}]*20
        for event in [('user','<b>literal</b>'),('answer',('question','answer')),('speaking',None)]:
            self.app.events.put(event)
        self.app.poll()
        self.assertEqual(self.app.eye.state,'speaking')
        self.assertTrue(self.app.stop_button.isEnabled())
        self.app.stop_button.click()
        self.assertTrue(self.app.cancelled.is_set())
        self.assertEqual(len(self.app.history),20)
        self.assertIn('<b>literal</b>',self.app.transcript.toPlainText())
        self.app.events.put(('error','Voice unavailable'))
        self.app.events.put(('done',None))
        self.app.poll()
        self.assertEqual(self.app.eye.state,'error')
        self.assertTrue(self.app.talk.isEnabled())
        self.assertIn('answer',self.app.transcript.toPlainText())
        self.app.clear_button.click()
        self.assertEqual(self.app.history,[])
        self.assertEqual(self.app.transcript.toPlainText(),'')

    def test_microphone_failure_and_shutdown(self):
        self.live()
        self.app.recorder.start.side_effect = RuntimeError('private detail')
        self.app.start_recording()
        self.assertEqual(self.app.eye.state,'error')
        self.assertNotIn('private detail',self.app.status.text())
        self.root.close()
        self.assertTrue(self.app.cancelled.is_set())
        self.assertFalse(self.app.timer.isActive())
        self.app.recorder.close.assert_called_once()

    def test_preview_entry_point_never_loads_settings_or_opens_audio(self):
        with patch('silas.ui.Settings.load') as settings, \
             patch('silas.ui.Assistant') as backend, \
             patch('silas.ui.Recorder') as recorder, \
             patch.object(QApplication, 'exec', return_value=0):
            self.assertEqual(main(['--preview']), 0)
            for dependency in (settings, backend, recorder):
                dependency.assert_not_called()
        for widget in self.qt.topLevelWidgets():
            if widget is not self.root:
                widget.close()

    def test_space_release_and_success_return_to_idle(self):
        self.live()
        with patch('silas.ui.threading.Thread'):
            QTest.keyPress(self.app.talk,Qt.Key.Key_Space)
            QTest.keyRelease(self.app.talk,Qt.Key.Key_Space)
        self.assertFalse(self.app.recording)
        self.assertTrue(self.app.busy)
        self.app.history = [{'role':'user','content':'keep'}]
        self.app.clear()
        self.assertEqual(len(self.app.history),1)
        self.app.events.put(('done',None))
        self.app.poll()
        self.assertFalse(self.app.busy)
        self.assertEqual(self.app.eye.state,'idle')
