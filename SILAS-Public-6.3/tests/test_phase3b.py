from io import StringIO
import json
import os
import queue
import threading
import unittest
from unittest.mock import Mock, patch
import httpx
from silas.audio import play_pcm
from silas.config import Settings
from silas.diagnostics import TurnTiming
from silas.providers import FishService, ProviderError
from silas.ui import SilasApp


class StreamingTests(unittest.TestCase):
    def chunks(self, parts):
        yield from parts

    @patch('silas.audio.output_stream')
    def test_play_before_eof_preserves_split_samples_and_closes(self, output):
        stream = output.return_value.__enter__.return_value
        stream.write.return_value = False
        closed = []
        def chunks():
            try:
                yield b'\x00'  # HTTP chunks need not align to sample boundaries.
                yield b'\x40' * 8191
                self.assertTrue(stream.write.called, 'must play before HTTP EOF')
                yield b'\x00\x40'
            finally:
                closed.append(True)
        play_pcm(chunks(), threading.Event())
        self.assertEqual(sum(len(c.args[0]) for c in stream.write.call_args_list), 4097)
        self.assertEqual(stream.write.call_args_list[0].args[0][0, 0], 0.5)
        self.assertEqual(closed, [True])
        output.return_value.__exit__.assert_called_once()

    @patch('silas.audio.output_stream')
    def test_short_stream_and_truncated_sample(self, output):
        stream = output.return_value.__enter__.return_value
        play_pcm(self.chunks([b'\x00\x00']), threading.Event())
        stream.write.assert_called_once()
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            play_pcm(self.chunks([b'\x00']), threading.Event())

    @patch('silas.audio.output_stream')
    def test_cancel_aborts_closes_and_never_replays(self, output):
        cancelled = threading.Event()
        stream = output.return_value.__enter__.return_value
        stream.write.side_effect = lambda data: cancelled.set()
        closed = []
        def chunks():
            try:
                yield bytes(16384)
                self.fail('cancel must stop fetching')
            finally:
                closed.append(True)
        play_pcm(chunks(), cancelled)
        self.assertEqual(stream.write.call_count, 1)
        self.assertEqual(closed, [True])

    @patch('silas.audio.output_stream')
    def test_midstream_failure_closes_device(self, output):
        def chunks():
            yield bytes(8192)
            raise ProviderError('Voice unavailable')
        with self.assertRaises(ProviderError):
            play_pcm(chunks(), threading.Event())
        output.return_value.__exit__.assert_called_once()

    @patch('silas.providers.httpx.stream')
    def test_stream_voice_model_first_byte_and_eof(self, request):
        request.return_value.__enter__.return_value = httpx.Response(
            200, content=bytes(12000), request=httpx.Request('POST', 'https://api.fish.audio/v1/tts'))
        trace = TurnTiming(True)
        with trace.activate():
            chunks = list(FishService(Settings('secret', 'private')).chunks('private reply'))
        self.assertEqual(sum(map(len, chunks)), 12000)
        self.assertLessEqual(max(map(len, chunks)), 4096)
        self.assertIn('fish_first_audio_byte', trace.points)
        self.assertIn('fish_transfer_complete', trace.points)
        args = request.call_args.kwargs
        self.assertEqual(args['json']['format'], 'pcm')
        self.assertEqual(args['json'].get('reference_id', ''), Settings.reference_id)
        self.assertEqual(args['headers']['model'], Settings.fish_model)
        request.return_value.__exit__.assert_called_once()

    @patch('silas.providers.httpx.stream')
    def test_empty_timeout_and_http_errors_sanitised(self, request):
        for status, content in [(200, b''), (403, b'private provider body')]:
            request.return_value.__enter__.return_value = httpx.Response(
                status, content=content, request=httpx.Request('POST', 'https://api.fish.audio/v1/tts'))
            with self.assertRaises(ProviderError) as error:
                list(FishService(Settings('a', 'b')).chunks('private text'))
            self.assertNotIn('private', str(error.exception))
        request.side_effect = httpx.ReadTimeout('private text')
        with self.assertRaises(ProviderError) as error:
            list(FishService(Settings('a', 'b')).chunks('private text'))
        self.assertNotIn('private', str(error.exception))

    @patch('silas.audio.play_pcm')
    def test_stream_turn_failure_keeps_answer_no_billed_retry(self, playback):
        app = SilasApp.__new__(SilasApp)
        app.events, app.cancelled = queue.Queue(), threading.Event()
        app.streaming = True
        app.groq, app.fish = Mock(), Mock()
        app.groq.transcribe.return_value = 'Hello'
        app.groq.reply.return_value = 'Reply'
        playback.side_effect = ProviderError('Voice unavailable')
        app.run_turn(b'audio', [])
        events = list(app.events.queue)
        self.assertEqual([e[0] for e in events], ['user', 'answer', 'voice_pending', 'error', 'done'])
        self.assertEqual(events[1][1], ('Hello', 'Reply'))
        app.fish.synthesize.assert_not_called()


class DiagnosticTests(unittest.TestCase):
    def test_monotonic_stage_and_no_content(self):
        ticks = iter([1, 1.1, 1.2, 1.5])
        trace = TurnTiming(True, clock=lambda: next(ticks))
        trace.mark('recording_finalized')
        with trace.stage('whisper_transcription'):
            pass
        with patch('sys.stdout', new_callable=StringIO) as output:
            trace.report()
        report = json.loads(output.getvalue().split('] ', 1)[1])
        self.assertEqual(report, {'elapsed_ms': {'recording_finalized': 100.0},
                                  'duration_ms': {'whisper_transcription': 300.0}})

    def test_disabled_mode_is_silent_and_context_restored(self):
        from silas.diagnostics import timing
        with patch('sys.stdout', new_callable=StringIO) as output:
            with TurnTiming().activate() as trace:
                trace.mark('turn_complete')
                trace.report()
        self.assertEqual(output.getvalue(), '')
        self.assertFalse(timing().enabled)

    def test_settings_flags_and_validation(self):
        with patch('silas.config.load_dotenv'), patch.dict(os.environ, {
            'GROQ_API_KEY': 'a', 'FISH_AUDIO_API_KEY': 'b',
            'SILAS_DIAGNOSTICS': 'true', 'SILAS_FISH_STREAMING': '1'}, clear=True):
            settings = Settings.load()
            self.assertTrue(settings.diagnostics)
            self.assertTrue(settings.fish_streaming)
            os.environ['SILAS_FISH_STREAMING'] = 'maybe'
            with self.assertRaisesRegex(ValueError, 'SILAS_FISH_STREAMING'):
                Settings.load()

class LifecycleTests(unittest.TestCase):
    @patch('silas.audio.output_stream')
    def test_device_failure_closes_partially_read_http_generator(self, output):
        closed = []
        def chunks():
            try:
                yield bytes(8192)
                yield bytes(8192)
            finally:
                closed.append(True)
        output.return_value.__enter__.side_effect = OSError('device unavailable')
        with self.assertRaises(OSError):
            play_pcm(chunks(), threading.Event())
        self.assertEqual(closed, [True])

    @patch('silas.audio.output_stream')
    def test_started_callback_after_prebuffer_and_not_after_cancel(self, output):
        output.return_value.__enter__.return_value.write.return_value = False
        started = Mock()
        def chunks():
            started.assert_not_called()
            yield bytes(8192)
        play_pcm(chunks(), threading.Event(), on_started=started)
        started.assert_called_once()
        started.reset_mock()
        cancelled = threading.Event()
        cancelled.set()
        play_pcm(chunks(), cancelled, on_started=started)
        started.assert_not_called()

    @patch('silas.providers.httpx.stream')
    def test_pre_cancel_never_makes_request(self, request):
        cancelled = threading.Event()
        cancelled.set()
        self.assertEqual(list(FishService(Settings('a', 'b')).chunks('text', cancelled=cancelled)), [])
        request.assert_not_called()

    def test_failed_stage_still_records_time(self):
        trace = TurnTiming(True)
        with self.assertRaises(ValueError):
            with trace.stage('whisper_transcription'):
                raise ValueError('private content')
        self.assertGreaterEqual(trace.durations['whisper_transcription'], 0)
        with patch('sys.stdout', new_callable=StringIO) as output:
            trace.report()
        self.assertNotIn('private', output.getvalue())
