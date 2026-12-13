import io
import queue
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

from silas.audio import output_stream
from silas.config import Settings
from silas.personality import local_about_reply
from silas.roku import parse_roku_command
from silas.ui import SilasApp
from silas.wake import BLOCK, RATE, WakeCapture, command_text


class PhaseFourTests(unittest.TestCase):
    def test_capture_keeps_command_lead_in_and_stops_after_trailing_silence(self):
        settings = Settings('key', 'key', wake_silence=.4, wake_wait=3)
        capture = WakeCapture(settings)
        voice = np.full(BLOCK, 2000, dtype=np.int16)
        quiet = np.zeros(BLOCK, dtype=np.int16)
        for _ in range(20):
            capture.add(voice)
        capture.activate()
        # A pause and a second utterance must not replace the original buffer.
        for _ in range(12):
            self.assertFalse(capture.capture(quiet))
        for _ in range(6):
            self.assertFalse(capture.capture(voice))
        for _ in range(50):
            if capture.capture(quiet):
                break
        else:
            self.fail('Capture did not stop')
        samples, rate = sf.read(io.BytesIO(capture.wav()), dtype='int16')
        self.assertEqual(rate, RATE)
        np.testing.assert_array_equal(samples[:16 * BLOCK], np.tile(voice, 16))
        self.assertGreaterEqual(capture.quiet, RATE * settings.wake_silence)

    def test_capture_has_a_follow_up_deadline_without_speech(self):
        capture = WakeCapture(Settings('key', 'key', wake_wait=1))
        quiet = np.zeros(BLOCK, dtype=np.int16)
        capture.add(quiet)
        capture.activate()
        for _ in range(12):
            self.assertFalse(capture.capture(quiet))
        self.assertTrue(capture.capture(quiet))

    def test_wake_transcript_uses_existing_roku_command_path(self):
        self.assertEqual(parse_roku_command(command_text('Silas, open Hulu on the television.')),
                         ('launch', 'Hulu'))
        self.assertEqual(parse_roku_command(command_text('Turn the television down.')),
                         ('VolumeDown', None))

    @patch('silas.ui.play')
    def test_wake_only_acknowledges_and_requests_followup_without_chat(self, play):
        app = SilasApp.__new__(SilasApp)
        app.groq, app.fish = Mock(), Mock()
        app.groq.transcribe.return_value = 'Hey Silas.'
        app.fish.synthesize.return_value = b'acknowledgement'
        app.cancelled = threading.Event()
        app.events = queue.Queue()
        app.wake_active = True
        app.run_turn(b'wav', [])
        app.groq.reply.assert_not_called()
        app.fish.synthesize.assert_called_once()
        play.assert_called_once_with(b'acknowledgement', app.cancelled)
        self.assertEqual([app.events.get_nowait()[0] for _ in range(4)],
                         ['voice_pending', 'speaking', 'listen_followup', 'done'])
        self.assertTrue(app.events.empty())

    def test_creator_identity_and_configured_capabilities(self):
        settings = Settings('key', 'key', user_name='Elena')
        self.assertIn('SILAS developer', local_about_reply(settings, 'Who created you?'))
        self.assertIn('requires', local_about_reply(settings, 'What can you do?'))
        configured = Settings('key', 'key', roku_ip='192.168.1.2')
        self.assertIn('send power', local_about_reply(configured, 'What can you do?'))

    def test_windows_wasapi_selects_device_and_enables_conversion(self):
        with patch('silas.audio.sys.platform', 'win32'), patch('silas.audio.sd') as audio:
            audio.query_devices.return_value = {'hostapi': 2}
            audio.query_hostapis.return_value = {'name': 'Windows WASAPI'}
            output_stream(4, samplerate=44100, channels=1)
            audio.query_devices.assert_called_once_with(4, 'output')
            audio.WasapiSettings.assert_called_once_with(auto_convert=True)
            audio.OutputStream.assert_called_once_with(
                device=4, samplerate=44100, channels=1,
                extra_settings=audio.WasapiSettings.return_value)

    def test_wake_stream_pauses_from_capture_through_playback(self):
        app = SilasApp.__new__(SilasApp)
        app.settings = Settings('key', 'key')
        app.wake = Mock()
        token = object()
        app.wake.session = token
        app.wake_available = True
        app.wake_active = app.recording = app.busy = app.closed = app.preview = False
        app.diagnostics = False
        app.cue_cancelled = threading.Event()
        app.cancelled = threading.Event()
        app.events = queue.Queue()
        app.eye, app.talk, app.clear_button, app.stop_button = Mock(), Mock(), Mock(), Mock()
        app.set_status = Mock()
        app.run_turn = Mock()
        app.history = []
        with patch('silas.ui.QTimer.singleShot'), patch('silas.ui.threading.Thread') as worker:
            app.handle_wake('wake_detected', token)
            app.set_status.assert_called_once_with('Wake detected.', 'wake')
            app.eye.state = 'wake'
            app.show_wake_listening()
            app.set_status.assert_called_with('Listening…', 'listening')
            app.handle_wake('wake_audio', (token, b'wav'))
            app.wake.pause.assert_called_once()
            worker.assert_called_once_with(target=app.run_turn, args=(b'wav', []), daemon=True)
            app.events.put(('speaking', None))
            app.poll()
            self.assertTrue(app.busy)
            app.wake.start.assert_not_called()
            app.events.put(('done', None))
            app.poll()
            self.assertFalse(app.busy)
            app.wake.start.assert_called_once()
