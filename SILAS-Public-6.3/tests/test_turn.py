import queue
import threading
import unittest
from unittest.mock import Mock, patch
from silas.ui import SilasApp
from silas.providers import ProviderError

class TurnTests(unittest.TestCase):
    def make_app(self):
        app = SilasApp.__new__(SilasApp)
        app.groq, app.fish = Mock(), Mock()
        app.groq.transcribe.return_value = 'Hello'
        app.groq.reply.return_value = 'Good evening.'
        app.fish.synthesize.return_value = b'wav'
        app.cancelled = threading.Event()
        app.events = queue.Queue()
        return app

    def drain(self, app):
        events = []
        while not app.events.empty():
            events.append(app.events.get_nowait())
        return events

    @patch('silas.ui.play')
    def test_success_orders_transcript_before_speech(self, playback):
        app = self.make_app()
        app.run_turn(b'recording', [])
        self.assertEqual([kind for kind, _ in self.drain(app)], ['user', 'answer', 'speaking', 'done'])
        playback.assert_called_once_with(b'wav', app.cancelled)

    @patch('silas.ui.play')
    def test_synthesis_failure_preserves_answer_and_releases_busy_state(self, playback):
        app = self.make_app()
        app.fish.synthesize.side_effect = ProviderError('Voice unavailable')
        app.run_turn(b'recording', [])
        events = self.drain(app)
        self.assertEqual([kind for kind, _ in events], ['user', 'answer', 'error', 'done'])
        self.assertEqual(events[1][1], ('Hello', 'Good evening.'))
        playback.assert_not_called()

    def test_empty_transcription_never_calls_chat(self):
        app = self.make_app()
        app.groq.transcribe.return_value = ''
        app.run_turn(b'recording', [])
        self.assertEqual([kind for kind, _ in self.drain(app)], ['error', 'done'])
        app.groq.reply.assert_not_called()
        app.fish.synthesize.assert_not_called()

class DesktopTurnTests(unittest.TestCase):
    make_app = TurnTests.make_app
    drain = TurnTests.drain

    """Real tool routing through the iris UI's unchanged voice worker."""
    @patch('silas.ui.play')
    @patch('silas.providers.Groq')
    def test_tool_results_reach_transcript_and_original_voice_pipeline(self, constructor, playback):
        from silas.config import Settings
        from silas.providers import GroqService
        service = GroqService(Settings('test', 'test'))
        service.client.audio.transcriptions.create.return_value.text = 'Open Notepad'
        call = Mock(type='function', function=Mock(arguments='{"application":"notepad"}'))
        call.function.name = 'open_application'
        service.client.chat.completions.create.return_value.choices = [
            Mock(message=Mock(content='Invented success', tool_calls=[call]))]
        for failure in (False, True):
            with self.subTest(failure=failure):
                app = self.make_app()
                app.groq = service
                with patch.object(service.actions, '_open_application',
                                  side_effect=OSError('private details') if failure else None):
                    app.run_turn(b'recording', [])
                events = self.drain(app)
                self.assertEqual([kind for kind, _ in events], ['user', 'answer', 'speaking', 'done'])
                answer = events[1][1][1]
                self.assertIn('could not' if failure else 'launched notepad', answer)
                self.assertNotIn('Invented success', answer)
                self.assertNotIn('private details', answer)
                app.fish.synthesize.assert_called_once_with(answer)
                playback.assert_called_with(b'wav', app.cancelled)
