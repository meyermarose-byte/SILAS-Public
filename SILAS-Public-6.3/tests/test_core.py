from io import BytesIO
import os
import unittest
from unittest.mock import Mock, patch
import numpy as np
import soundfile as sf
import httpx
from silas.config import Settings
from silas.providers import GroqService, FishService, ProviderError
from silas.audio import Recorder, play

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings('test-groq-secret', 'test-fish-secret', reference_id='test-voice-reference')

    def test_config_requires_keys_and_hides_them(self):
        with patch('silas.config.load_dotenv'), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'both API keys'):
                Settings.load()
        self.assertNotIn('test-groq-secret', repr(self.settings))
        with patch('silas.config.load_dotenv'), patch.dict(os.environ, {
                'GROQ_API_KEY': 'a', 'FISH_AUDIO_API_KEY': 'b', 'INPUT_DEVICE': 'bad'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'device number'):
                Settings.load()

    @patch('silas.providers.Groq')
    def test_groq_transcribes_and_keeps_personality_and_context(self, constructor):
        service = GroqService(self.settings)
        client = constructor.return_value
        client.audio.transcriptions.create.return_value.text = ' Hello '
        self.assertEqual(service.transcribe(b'wav'), 'Hello')
        self.assertEqual(client.audio.transcriptions.create.call_args.kwargs['file'][1], b'wav')
        client.chat.completions.create.return_value.choices = [Mock(message=Mock(content=' Certainly. '))]
        history = [{'role': 'user', 'content': 'Earlier'}, {'role': 'assistant', 'content': 'Earlier reply.'}]
        self.assertEqual(service.reply(history, 'Now'), 'Certainly.')
        messages = client.chat.completions.create.call_args.kwargs['messages']
        self.assertEqual(messages[0]['role'], 'system')
        self.assertIn('British', messages[0]['content'])
        self.assertEqual(messages[-3:], history + [{'role': 'user', 'content': 'Now'}])
        self.assertEqual(len(history), 2)
        client.chat.completions.create.return_value.choices = [Mock(message=Mock(content=''))]
        self.assertIn('rephrase', service.reply([], 'Now'))

    @patch('silas.providers.httpx.stream')
    def test_fish_voice_wav_and_sanitised_failure(self, post):
        post.return_value.__enter__.return_value = httpx.Response(200, content=b'RIFF', request=httpx.Request('POST', 'https://api.fish.audio/v1/tts'))
        self.assertEqual(FishService(self.settings).synthesize('Good evening'), b'RIFF')
        call = post.call_args.kwargs
        self.assertEqual(call['json']['reference_id'], 'test-voice-reference')
        self.assertEqual(call['json']['format'], 'wav')
        self.assertEqual(call['headers']['model'], 's2.1-pro')
        post.return_value.__enter__.return_value = httpx.Response(401, text='sensitive provider details', request=httpx.Request('POST', 'https://api.fish.audio/v1/tts'))
        with self.assertRaises(ProviderError) as caught:
            FishService(self.settings).synthesize('Hello')
        self.assertIn('API key', str(caught.exception))
        self.assertNotIn('sensitive', str(caught.exception))

    def test_recording_is_bounded_and_valid_wav(self):
        recorder = Recorder()
        recorder.rate = 1000
        recorder._capture(np.full((31000, 1), 500, dtype=np.int16), 31000, None, False)
        self.assertEqual(recorder.frames, 30000)
        wav = recorder.stop()
        samples, rate = sf.read(BytesIO(wav))
        self.assertEqual((len(samples), rate), (30000, 1000))
        self.assertEqual(recorder.chunks, [])

    def test_silence_and_overflow_are_rejected(self):
        for data, status, message in [(np.zeros((5000, 1), dtype=np.int16), False, 'No speech'),
                                      (np.full((5000, 1), 500, dtype=np.int16), True, 'overflow')]:
            recorder = Recorder()
            recorder._capture(data, len(data), None, status)
            with self.assertRaisesRegex(ValueError, message):
                recorder.stop()

    @patch('silas.audio.output_stream')
    def test_cancelled_playback_aborts_without_writing(self, output):
        import threading
        wav = BytesIO()
        sf.write(wav, np.zeros(2048), 16000, format='WAV')
        cancelled = threading.Event()
        cancelled.set()
        play(wav.getvalue(), cancelled)
        output.return_value.__enter__.return_value.abort.assert_called_once()
        output.return_value.__enter__.return_value.write.assert_not_called()

if __name__ == '__main__':
    unittest.main()
