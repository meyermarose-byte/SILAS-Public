from contextlib import contextmanager
import os
import queue
import threading
import unittest
from unittest.mock import Mock, patch

import httpx

from silas.config import Settings
from silas.personality import SYSTEM_PROMPT, system_prompt
from silas.providers import FishService, GroqService
from silas.roku import RokuControl, parse_roku_command
from silas.ui import SilasApp


class RokuTests(unittest.TestCase):
    def setUp(self):
        self.roku = RokuControl('192.168.0.20', "Ma'am", volume_steps=(1, 1, 5))
        self.requests = []
        self.responses = []
        client = httpx.Client

        def route(request):
            self.requests.append((request.method, str(request.url)))
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        factory = patch('silas.roku.httpx.Client', side_effect=lambda **kwargs: client(
            transport=httpx.MockTransport(route), **kwargs))
        self.client = factory.start()
        self.addCleanup(factory.stop)

    def test_key_commands_use_post_on_the_configured_device(self):
        commands = {
            'SILAS, turn on the TV.': 'PowerOn',
            'Turn the television on.': 'PowerOn',
            'SILAS, turn off the television.': 'PowerOff',
            'SILAS, go to the Roku Home screen.': 'Home',
            'SILAS, turn up the volume.': 'VolumeUp',
            'Would you lower the volume on the television, please?': 'VolumeDown',
            'Toggle mute.': 'VolumeMute',
            'SILAS, move right on the TV.': 'Right',
            'Move left on the television.': 'Left',
            'Press up on Roku.': 'Up',
            'Move down on the Roku.': 'Down',
            'Press OK on the TV.': 'Select',
            'Press select on the television.': 'Select',
            'Press the back button.': 'Back',
        }
        for transcript, key in commands.items():
            with self.subTest(transcript=transcript):
                self.responses.append(httpx.Response(200))
                command = parse_roku_command(transcript)
                self.assertEqual(command, (key, None))
                reply = self.roku.execute(*command)
                self.assertIn('Roku accepted', reply)
                self.assertIn('verify', reply)
                self.assertEqual("Ma'am" in reply, key in ('PowerOn', 'PowerOff'))
                self.assertEqual(self.requests.pop(), ('POST', f'http://192.168.0.20:8060/keypress/{key}'))
        self.assertEqual(self.client.call_args.kwargs['timeout'], 2.0)
        self.assertFalse(self.client.call_args.kwargs['trust_env'])
        self.assertFalse(self.client.call_args.kwargs['follow_redirects'])

    def test_app_discovery_and_launch(self):
        self.responses.extend([
            httpx.Response(200, text='<apps><app id="wrong">Netflix</app><app id="mapped_42">YouTube</app></apps>'),
            httpx.Response(204),
            httpx.Response(404),
        ])
        command = parse_roku_command('SILAS, open youtube on the television.')
        self.assertIn('Roku accepted', self.roku.execute(*command))
        self.assertEqual(self.requests, [
            ('GET', 'http://192.168.0.20:8060/query/apps'),
            ('POST', 'http://192.168.0.20:8060/launch/mapped_42'),
            ('GET', 'http://192.168.0.20:8060/query/active-app'),
        ])

    def test_unusable_catalogs_cannot_launch_an_app(self):
        for catalog in ('<apps><app id="../outside">YouTube</app></apps>',
                        '<apps><app id="123">Netflix</app></apps>', '<apps>'):
            with self.subTest(catalog=catalog):
                self.responses.append(httpx.Response(200, text=catalog))
                self.roku.catalog_at = 0
                self.assertNotIn('Roku accepted', self.roku.execute('launch', 'YouTube'))
        self.assertEqual(self.requests, [('GET', 'http://192.168.0.20:8060/query/apps')] * 3)

    def test_connection_timeout_and_http_failure(self):
        for failure, message in (
            (httpx.ConnectError('offline'), 'couldn’t reach'),
            (httpx.ReadTimeout('slow'), 'timed out'),
            (httpx.Response(403), 'HTTP 403'),
            (httpx.Response(302, headers={'location': 'http://192.168.0.21'}), 'HTTP 302'),
        ):
            with self.subTest(failure=failure):
                self.responses.append(failure)
                reply = self.roku.execute('Home')
                self.assertIn(message, reply)
                self.assertNotIn('Roku accepted', reply)
        self.assertEqual(len(self.requests), 4)

    def test_missing_invalid_configuration_and_unsupported_actions(self):
        self.assertIn('Set SILAS_ROKU_IP', RokuControl('', '').execute('Home'))
        for address in ('8.8.8.8', '127.0.0.1', '192.168.0.20:8060', 'roku.local'):
            self.assertIn('private IPv4', RokuControl(address, '').execute('Home'))
        self.assertIn('unavailable', self.roku.execute('Power'))
        self.client.assert_not_called()


class RoutingTests(unittest.TestCase):
    @patch('silas.providers.Groq')
    def test_only_explicit_current_commands_can_reach_roku(self, _):
        service = GroqService(Settings('key', 'key'))
        service.roku = Mock(aliases={})
        service.roku.parse.side_effect = parse_roku_command
        completion = service.client.chat.completions.create
        completion.return_value.choices = [Mock(message=Mock(tool_calls=None, content='Open YouTube on the TV'))]
        history = [{'role': 'user', 'content': 'Turn on the TV'}]
        for transcript in (
            'Do not turn on the TV.', 'I might open YouTube on the TV later.',
            'What happens if I press the back button?', '"Mute the TV"',
            'SILAS, explain how to turn off the television.',
            'Turn up the volume on Windows.', 'Open YouTube on Chrome.',
            'Do that again.',
        ):
            service.reply(history, transcript)
        service.roku.execute.assert_not_called()

        # A hallucinated Roku tool cannot execute through the desktop dispatcher.
        call = Mock(type='function', function=Mock(arguments='{}'))
        call.function.name = 'roku'
        completion.return_value.choices[0].message.tool_calls = [call]
        self.assertIn('rejected', service.reply(history, 'Hello'))
        service.roku.execute.assert_not_called()

        with patch.object(service.actions, 'execute', return_value={'ok': True, 'message': 'Desktop reply'}) as desktop:
            call.function.name = 'open_website'
            call.function.arguments = '{"url":"https://www.youtube.com"}'
            self.assertEqual(service.reply([], 'Open YouTube on Chrome.'), 'Desktop reply')
            desktop.assert_called_once_with('open_website', {'url': 'https://www.youtube.com'},
                                            explicit_navigation=True)
            completion.reset_mock()
            service.reply([], 'Open YouTube on the TV.')
            service.roku.execute.assert_called_once_with('launch', 'YouTube')
            completion.assert_not_called()


class IdentityTests(unittest.TestCase):
    @patch('silas.config.load_dotenv')
    def test_configuration_defaults_and_overrides(self, dotenv):
        keys = {'GROQ_API_KEY': 'test', 'FISH_AUDIO_API_KEY': 'test'}
        with patch.dict(os.environ, keys, clear=True):
            defaults = Settings.load()
        self.assertEqual((defaults.roku_ip, defaults.user_name, defaults.user_name_spoken, defaults.user_address),
                         ('', 'Alex', 'Alek', "Ma'am"))
        dotenv.assert_called_once()
        with patch.dict(os.environ, dict(keys, SILAS_ROKU_IP=' 10.1.2.3 ',
                                        SILAS_USER_NAME='Elena', SILAS_USER_NAME_SPOKEN='Ellena',
                                        SILAS_USER_ADDRESS='Captain'), clear=True):
            settings = Settings.load()
        self.assertEqual(settings.roku_ip, '10.1.2.3')
        prompt = system_prompt(settings)
        self.assertTrue(prompt.startswith(SYSTEM_PROMPT))
        self.assertIn('Elena', prompt)
        self.assertIn('Captain', prompt)
        self.assertIn('naturally and occasionally', prompt)
        self.assertNotIn('Ellena', prompt)
        self.assertIn("Ma'am", system_prompt(defaults))

    def test_turn_preserves_display_and_pronounces_name_in_both_fish_modes(self):
        answer = "Good evening, Alex. Alex's ready, Alexville and Malex."
        spoken = "Good evening, Alek. Alek's ready, Alexville and Malex."
        response = Mock(headers={'content-type': 'audio/pcm'})
        response.iter_bytes.side_effect = lambda: iter((b'first', b'second'))

        @contextmanager
        def stream(*args, **kwargs):
            yield response

        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                app = SilasApp.__new__(SilasApp)
                app.groq = Mock()
                app.groq.transcribe.return_value = 'Hello'
                app.groq.reply.return_value = answer
                app.fish = FishService(Settings('key', 'key'))
                app.cancelled = threading.Event()
                app.events = queue.Queue()
                app.streaming = streaming

                def play_pcm(chunks, cancelled, on_started):
                    on_started()
                    self.assertEqual(list(chunks), [b'first', b'second'])

                with patch('silas.providers.httpx.stream', side_effect=stream) as request, \
                     patch('silas.audio.play_pcm', side_effect=play_pcm) as pcm, \
                     patch('silas.ui.play') as wav:
                    app.run_turn(b'recording', [])
                payload = request.call_args.kwargs['json']
                self.assertEqual(payload['text'], spoken)
                self.assertEqual(payload['format'], 'pcm' if streaming else 'wav')
                self.assertEqual(app.events.get_nowait(), ('user', 'Hello'))
                self.assertEqual(app.events.get_nowait(), ('answer', ('Hello', answer)))
                if streaming:
                    pcm.assert_called_once()
                    wav.assert_not_called()
                else:
                    wav.assert_called_once_with(b'firstsecond', app.cancelled)
                    pcm.assert_not_called()
                remaining = []
                while not app.events.empty():
                    remaining.append(app.events.get_nowait()[0])
                self.assertEqual(remaining, ['voice_pending', 'speaking', 'done'] if streaming
                                 else ['speaking', 'done'])
