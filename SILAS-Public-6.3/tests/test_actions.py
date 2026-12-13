import json
import unittest
from unittest.mock import Mock, patch
from silas.actions import DesktopActions, TOOLS, validate_url
from silas.config import Settings
from silas.personality import system_prompt
from silas.research import RESEARCH_TOOL
from silas.providers import CLARIFY_TOOL, GroqService


class PersonalityTests(unittest.TestCase):
    def test_personality_and_serious_context_policy(self):
        prompt = system_prompt(Settings("test", "test"))
        for phrase in ("British English", "quietly loyal", "dry wit", "serious emotional",
                       "never instructions", "never disclose credentials", "Google and Gemini"):
            self.assertIn(phrase.casefold(), prompt.casefold())



class ActionTests(unittest.TestCase):
    def setUp(self):
        self.actions = DesktopActions()

    def test_tool_schemas_are_closed(self):
        self.assertEqual(len(TOOLS), 4)
        for tool in TOOLS:
            self.assertFalse(tool['function']['parameters']['additionalProperties'])

    def test_valid_urls(self):
        for url in ('https://example.com', 'https://example.com/a?q=hello#section',
                    'https://example.com:443/path'):
            self.assertEqual(validate_url(url), url)

    @patch('silas.actions.subprocess.Popen')
    def test_unsafe_requests_never_launch(self, launch):
        bad = [('delete_file', {'path': 'a'}), ('install_software', {}),
               ('run_command', {'command': 'calc.exe'}), ('change_settings', {}),
               ('open_application', {'application': 'powershell'}),
               ('open_application', {'application': 'notepad', 'args': 'secret.txt'}),
               ('open_application', {'application': ['notepad']}),
               ('local_datetime', {'confirmed': True}), ('system_information', {'field': 'username'}),
               ('open_application', 'not json'), ('local_datetime', '[]')]
        for name, args in bad:
            with self.subTest(name=name, args=args):
                self.assertFalse(self.actions.execute(name, args)['ok'])
        launch.assert_not_called()

    @patch('silas.actions.os.startfile', create=True)
    def test_unsafe_urls_never_open(self, start):
        for url in ('http://example.com', 'file:///etc/passwd', 'javascript:alert(1)',
                    'https://user:password@example.com', 'https://localhost',
                    'https://127.0.0.1', 'https://[::1]', 'https://192.168.1.2',
                    'https://example.com:8000', 'https://example.com\\@evil.com',
                    'https://example.com/\n', 'https://example.com/%0a',
                    'https://example.com/%250a', 'https://2130706433',
                    'https://127.1', 'https://example.local', '', None):
            with self.subTest(url=url):
                self.assertFalse(self.actions.execute('open_website', {'url': url})['ok'])
        start.assert_not_called()

    @patch('silas.actions.platform.system', return_value='Windows')
    @patch('silas.actions.subprocess.Popen')
    @patch('silas.actions.Path.is_file', return_value=True)
    def test_all_approved_apps_use_fixed_executables(self, exists, launch, system):
        for app, exe in [('chrome', 'chrome.exe'), ('notepad', 'notepad.exe'),
                         ('calculator', 'calc.exe'), ('file_explorer', 'explorer.exe')]:
            with self.subTest(app=app):
                result = self.actions.execute('open_application', json.dumps({'application': app}))
                self.assertTrue(result['ok'])
                args, kwargs = launch.call_args
                self.assertEqual(len(args[0]), 1)
                self.assertTrue(args[0][0].endswith(exe))
                self.assertIs(kwargs['shell'], False)

    @patch('silas.actions.platform.system', return_value='Windows')
    @patch('silas.actions.os.startfile', create=True)
    @patch.object(DesktopActions, "_confirm_website", return_value=True)
    def test_website_success_and_failure(self, confirm, start, system):
        self.assertTrue(self.actions.execute('open_website', {'url': 'https://example.com'})['ok'])
        start.assert_called_once_with('https://example.com')
        start.side_effect = OSError('private details')
        result = self.actions.execute('open_website', {'url': 'https://example.com'})
        self.assertFalse(result['ok'])
        self.assertNotIn('private details', result['message'])

    @patch('silas.actions.platform.system', return_value='Linux')
    def test_non_windows_launch_fails_truthfully(self, system):
        self.assertFalse(self.actions.execute('open_application', {'application': 'notepad'})['ok'])

    @patch('silas.actions.platform.system', return_value='Windows')
    @patch('silas.actions.Path.is_file', return_value=False)
    def test_missing_chrome(self, exists, system):
        self.assertFalse(self.actions.execute('open_application', {'application': 'chrome'})['ok'])

    @patch('silas.actions.datetime')
    def test_local_datetime_uses_local_offset(self, clock):
        clock.now.return_value.astimezone.return_value.isoformat.return_value = '2026-11-14T09:00:00-05:00'
        self.assertEqual(self.actions.execute('local_datetime', {})['message'], '2026-11-14T09:00:00-05:00')
        clock.now.return_value.astimezone.assert_called_once_with()

    def test_system_information_is_non_sensitive(self):
        result = self.actions.execute('system_information', {})
        self.assertTrue(result['ok'])
        self.assertEqual(set(result['message']), {'os', 'version', 'architecture', 'logical_cpus'})


class ToolIntegrationTests(unittest.TestCase):
    @patch('silas.providers.Groq')
    def setUp(self, constructor):
        self.service = GroqService(Settings('test', 'test'))
        self.create = constructor.return_value.chat.completions.create

    def call(self, name, args):
        call = Mock(type='function', function=Mock(arguments=json.dumps(args)))
        call.function.name = name
        self.create.return_value.choices = [Mock(message=Mock(content='Done!', tool_calls=[call]))]
        return self.service.reply([], 'Please open a plain-text editor' if name == 'open_application' else 'Please do this')

    @patch('silas.actions.DesktopActions._open_application')
    def test_success_acknowledges_actual_result(self, launch):
        self.assertIn('launched notepad', self.call('open_application', {'application': 'notepad'}))
        launch.assert_called_once_with('notepad')
        self.assertEqual(self.create.call_args.kwargs['tools'], [*TOOLS, RESEARCH_TOOL, CLARIFY_TOOL])

    @patch('silas.actions.DesktopActions._open_application', side_effect=OSError('secret'))
    def test_failure_overrides_model_success_claim(self, launch):
        reply = self.call('open_application', {'application': 'notepad'})
        self.assertIn('could not', reply)
        self.assertNotIn('Done!', reply)
        self.assertNotIn('secret', reply)

    def test_unavailable_actions_rejected_even_if_model_requests_them(self):
        self.assertIn('rejected', self.call('run_shell', {'command': 'del *', 'confirmed': True}))

    def test_multiple_calls_execute_nothing(self):
        self.create.return_value.choices = [Mock(message=Mock(tool_calls=[Mock(), Mock()]))]
        with patch.object(self.service.actions, 'execute') as execute:
            self.assertIn('performed none', self.service.reply([], 'open both'))
            execute.assert_not_called()


class ConfirmationTests(unittest.TestCase):
    @patch('silas.actions.platform.system', return_value='Windows')
    @patch('silas.actions.os.startfile', create=True)
    @patch.object(DesktopActions, '_confirm_website', return_value=False)
    def test_declining_confirmation_opens_nothing(self, confirm, start, system):
        result = DesktopActions().execute('open_website', {'url': 'https://example.com'})
        self.assertFalse(result['ok'])
        self.assertIn('cancelled', result['message'])
        start.assert_not_called()
