from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import httpx

from silas.backend import Assistant
from silas.config import Settings
from silas.personality import music_reply, roku_reply, tool_reply
from silas.providers import FishService, GroqService
from silas.roku import RokuControl, parse_roku_command


class Inputs(unittest.TestCase):
    def test_spoken_ports_and_ambiguous_messages(self):
        for utterance, number in (
            ("Please switch to HDMI 1", 1), ("Switch the TV input to HDMI too", 2),
            ("Set the TV to H.D.M.I. 2", 2), ("Use HDMI port three on the Roku", 3),
            ("Change the TV's input to HDMI-4", 4),
        ):
            self.assertEqual(parse_roku_command(utterance), (f"InputHDMI{number}", None))
        for utterance in ("HDMI 0", "switch to HDMI 8", "Can HDMI 2 carry audio?",
                          "Do not switch to HDMI 2", "I was using HDMI 2"):
            self.assertIsNone(parse_roku_command(utterance))

    def test_only_advertised_matching_input_is_launched_after_key_rejection(self):
        calls = []
        def transport(request):
            calls.append((request.method, request.url.path))
            if request.url.path == "/keypress/InputHDMI2":
                return httpx.Response(404)
            if request.url.path == "/query/apps":
                return httpx.Response(200, text='<apps><app id="tvinput.hdmi3">Other</app>'
                                      '<app id="tvinput.hdmi2">Console</app></apps>')
            return httpx.Response(204)
        factory = httpx.Client
        with patch("silas.roku.httpx.Client", side_effect=lambda **kwargs:
                   factory(transport=httpx.MockTransport(transport), **kwargs)):
            roku = RokuControl("192.168.1.2", "Ma'am")
            outcome = roku.execute("InputHDMI2")
            self.assertIn("accepted", outcome)
            self.assertEqual(roku_reply(outcome, "").spoken, "HDMI 2 requested.")
            self.assertEqual(calls, [("POST", "/keypress/InputHDMI2"), ("GET", "/query/apps"),
                                     ("POST", "/launch/tvinput.hdmi2")])
            calls.clear()
            roku.execute("InputHDMI1")
            self.assertEqual(calls, [("POST", "/keypress/InputHDMI1")])

    @patch("silas.providers.Groq")
    def test_ps5_default_configured_aliases_and_context_use_normal_transport(self, _):
        settings = Settings("example-groq", "example-fish", roku_ip="192.168.1.2",
                            roku_input_aliases='{"capture card":"HDMI 3","bad":"HDMI 9"}')
        backend = Assistant(settings)
        calls = []
        def transport(request):
            calls.append(request.url.path)
            return httpx.Response(204 if request.method == "POST" else 403)
        factory = httpx.Client
        with patch("silas.roku.httpx.Client", side_effect=lambda **kwargs:
                   factory(transport=httpx.MockTransport(transport), **kwargs)):
            self.assertIn("accepted", backend.reply([], "Switch to the PlayStation 5"))
            self.assertIn("accepted", backend.reply([], "Switch to capture card"))
            self.assertIn("Which input", backend.reply([], "Change the TV input"))
            self.assertIn("accepted", backend.reply([], "two"))
        self.assertEqual(calls, ["/keypress/InputHDMI2", "/keypress/InputHDMI3",
                                 "/query/apps", "/keypress/InputHDMI2"])
        self.assertIsNone(backend.groq.roku.parse("Switch to bad"))
        explicit = RokuControl("", "", input_aliases='{"ps5":"HDMI 4"}')
        self.assertEqual(explicit.parse("Switch to PS5"), ("InputHDMI4", None))
        legacy = RokuControl("", "", routines='{"playstation":["switch to HDMI 1"]}')
        self.assertEqual(legacy.parse("Switch to PS5"), ("InputHDMI2", None))
        self.assertEqual(legacy.parse("PlayStation input"), ("routine", "playstation"))
        backend.groq.client.chat.completions.create.assert_not_called()


class VoiceStyle(unittest.TestCase):
    @patch("silas.providers.Groq")
    def test_local_persona_override_reaches_chat_and_isolated_research(self, _):
        with TemporaryDirectory() as folder:
            (Path(folder) / "silas_persona.md").write_text("Custom understated voice.", encoding="utf-8")
            service = GroqService(Settings("example-groq", "example-fish", data_dir=Path(folder)))
            self.addCleanup(service.music.close)
            create = service.client.chat.completions.create
            create.return_value = NS(choices=[NS(message=NS(content="Operational.", tool_calls=[],
                                                              executed_tools=[]))])
            service.reply([], "How are you?")
            chat = create.call_args.kwargs
            service.reply([{"role": "user", "content": "Local private history"}], "Research current weather")
            web = create.call_args.kwargs
            for request in (chat, web):
                prompt = request["messages"][0]["content"]
                self.assertIn("Custom understated voice.", prompt)
                self.assertIn("one direct sentence", prompt)
                self.assertIn("asks for detail", prompt)
            self.assertNotIn("Local private history", str(web["messages"]))
            self.assertEqual(web["tools"], [{"type": "browser_search"}])

    def test_tool_acknowledgements_are_short_and_truthful_in_fish_payload(self):
        fish = FishService(Settings("example-groq", "example-fish"))
        success = tool_reply({"ok": True, "message": "I have launched chrome."})
        self.assertIn("cannot verify", success)
        output = fish._request(success, "pcm")["json"]["text"]
        self.assertIn("Chrome", output)
        self.assertLessEqual(len(output.split()), 8)
        failure = tool_reply({"ok": False, "message": "Chrome could not be opened."})
        self.assertEqual(fish._request(failure, "wav")["json"]["text"], failure)
        song = music_reply("YouTube Music is playing The Chain.")
        self.assertLessEqual(len(fish._request(song, "wav")["json"]["text"].split()), 8)
