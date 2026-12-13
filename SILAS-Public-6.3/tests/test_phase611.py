import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from silas.backend import Assistant
from silas.config import Settings
from silas.research import ResearchedReply, Source
from silas.roku import RokuAccepted, parse_roku_command


class Phase611(unittest.TestCase):
    def setUp(self):
        patcher = patch("silas.providers.Groq")
        patcher.start()
        self.addCleanup(patcher.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = Assistant(Settings("sample-groq", "sample-fish", data_dir=Path(temp.name)))
        self.addCleanup(self.backend.close)
        self.service = self.backend.groq
        self.create = self.service.client.chat.completions.create

    def test_home_phrasing_and_transcribed_input_agree(self):
        phrases = ("Go home.", "Put the Roku on the home screen.", "Take me back to the Roku menu.",
                   "Return to the television home screen.", "Get me out of this app.",
                   "Switch back to Roku.", "Get me off the PlayStation input.")
        with patch.object(self.service.roku, "execute", return_value=RokuAccepted("Accepted.", "Home")) as execute:
            for phrase in phrases:
                self.assertEqual(parse_roku_command(phrase), ("Home", None))
                self.backend.reply([], phrase)
                self.service.client.audio.transcriptions.create.return_value.text = "Hey, SILAS, " + phrase
                self.backend.reply([], self.service.transcribe(b"sample"))
            self.assertEqual(execute.call_count, 2 * len(phrases))
            self.assertTrue(all(call.args == ("Home", None) for call in execute.call_args_list))
        self.create.assert_not_called()

    def test_netflix_and_relative_volume_use_existing_sequence(self):
        paths = []
        def route(request):
            path = request.url.path
            paths.append(path)
            replies = {
                "/query/device-info": "<device-info/>",
                "/query/apps": '<apps><app id="4123">Netflix</app></apps>',
                "/query/active-app": '<active-app><app id="4123">Netflix</app></active-app>',
            }
            return httpx.Response(200, text=replies.get(path, ""))
        actual = httpx.Client
        self.service.roku.ip = "192.168.1.22"
        with patch("silas.roku.httpx.Client", side_effect=lambda **kw: actual(transport=httpx.MockTransport(route), **kw)), patch("silas.roku.sleep"):
            reply = self.backend.reply([], "Put on Netflix and turn down the volume.")
            self.assertIn("accepted all 2", reply)
            self.backend.reply([], "Another two")
        self.assertEqual([path for path in paths if not path.startswith("/query/")],
                         ["/launch/4123"] + ["/keypress/VolumeDown"] * 5)
        self.create.assert_not_called()

    def test_failed_netflix_launch_prevents_volume_action(self):
        paths = []
        def route(request):
            path = request.url.path
            paths.append(path)
            if path == "/query/device-info":
                return httpx.Response(200, text="<device-info/>")
            if path == "/query/apps":
                return httpx.Response(200, text='<apps><app id="4123">Netflix</app></apps>')
            return httpx.Response(403)
        actual = httpx.Client
        self.service.roku.ip = "192.168.1.22"
        with patch("silas.roku.httpx.Client", side_effect=lambda **kw: actual(transport=httpx.MockTransport(route), **kw)):
            answer = self.backend.reply([], "Put on Netflix and turn down the volume.")
        self.assertIn("Stopped at step 1", answer)
        self.assertIn("HTTP 403", answer)
        self.assertEqual([path for path in paths if not path.startswith("/query/")], ["/launch/4123"])

    def test_research_paraphrase_preserves_sources_across_a_plan(self):
        source = Source("Field guide", "https://example.com/guide")
        with patch.object(self.service, "research", return_value=ResearchedReply("A sourced answer.", [source])) as research, patch.object(
                self.service.actions, "execute", return_value={"ok": True, "message": "Opened."}) as desktop:
            answer = self.backend.reply([], "Check the web for fern care, then fire up Notepad.")
        self.assertEqual(answer.sources, (source,))
        research.assert_called_once_with("Search the web for fern care")
        desktop.assert_called_once_with("open_application", {"application": "notepad"}, explicit_navigation=False)

    def test_validated_semantic_fallback_and_out_of_scope_response(self):
        def result(value):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=value, tool_calls=None))])
        self.create.return_value = result('{"intent":"home"}')
        with patch.object(self.service.roku, "execute", return_value=RokuAccepted("Accepted.", "Home")) as execute:
            self.backend.reply([], "Send the Roku to its launcher, would you.")
            execute.assert_called_once_with("Home", None)
            execute.reset_mock()
            self.create.side_effect = [result('{"intent":"PowerOff"}'), result("Which screen?")]
            self.backend.reply([], "Send the Roku to its launcher, would you.")
            execute.assert_not_called()

    def test_mixed_plan_validates_before_acting_and_stops_on_failure(self):
        with patch.object(self.service.actions, "execute", return_value={"ok": False, "message": "Windows refused."}) as desktop, patch.object(self.service.roku, "execute") as roku:
            result = self.backend.reply([], "Fire up Notepad and then go home")
            self.assertIn("Windows refused.", result)
            self.assertIn("stopped", result)
            roku.assert_not_called()
            desktop.reset_mock()
            result = self.backend.reply([], "Fire up Notepad and then open an unknown application")
            self.assertIn("every step", result)
            desktop.assert_not_called()

    def test_mixed_order_and_memory_paraphrases(self):
        calls = []
        with patch.object(self.service.roku, "execute", side_effect=lambda *args: calls.append(args) or RokuAccepted("Accepted.", "Home")), patch.object(self.service.actions, "execute", side_effect=lambda *args, **kwargs: calls.append(args) or {"ok": True, "message": "Opened."}):
            answer = self.backend.reply([], "Go home and then fire up Notepad and then make a note that fern needs mist")
        self.assertIn("3.", answer)
        self.assertEqual(calls, [("Home", None), ("open_application", {"application": "notepad"})])
        self.assertIn("fern needs mist", self.backend.reply([], "What do you remember about fern?"))
        self.backend.reply([], "Remember that my twins sing and play guitar.")
        self.assertIn("sing and play guitar", self.backend.reply([], "Recall twins"))
        self.create.assert_not_called()
