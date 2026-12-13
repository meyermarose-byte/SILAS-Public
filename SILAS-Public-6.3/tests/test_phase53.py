from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import httpx
from groq import BadRequestError

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.music import Music, SIGN_IN
from silas.providers import FishService, ProviderError
from silas.research import ResearchedReply


def completion(text=None, tool=None, arguments="{}"):
    calls = [] if tool is None else [NS(type="function", function=NS(name=tool, arguments=arguments))]
    return NS(choices=[NS(message=NS(content=text, tool_calls=calls))])


class SequentialTurns(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        provider = patch("silas.providers.Groq")
        provider.start()
        self.addCleanup(provider.stop)
        self.backend = Assistant(Settings("sample-groq", "sample-fish", data_dir=Path(folder.name)))
        self.addCleanup(self.backend.close)
        self.create = self.backend.groq.client.chat.completions.create
        self.history = []

    def turn(self, text):
        answer = self.backend.reply(self.history, text)
        self.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": answer}])
        return answer

    def assert_current(self, text, absent):
        messages = self.create.call_args.kwargs["messages"]
        self.assertEqual(messages[-1], {"role": "user", "content": text})
        self.assertNotIn(absent, [m["content"] for m in messages[1:]])

    def test_chrome_then_social_question_does_not_repeat_chrome(self):
        self.create.side_effect = [
            completion(tool="open_application", arguments='{"application":"chrome"}'),
            completion("The silence was suspiciously productive."),
        ]
        with patch.object(self.backend.groq.actions, "execute",
                          return_value={"ok": True, "message": "I have launched chrome."}) as execute:
            self.turn("Open Google Chrome.")
            self.assertEqual(self.turn("Did you miss me?"), "The silence was suspiciously productive.")
        execute.assert_called_once()
        self.assert_current("Did you miss me?", "Open Google Chrome.")
        self.assertIsNone(self.backend.pending)

    def test_music_clarification_yields_to_movie_recommendation(self):
        with patch.object(self.backend.groq.music, "execute", return_value=FollowupReply(
                "Which artist?", ("music", ()))) as play:
            self.turn("Play something on YouTube Music.")
            self.create.return_value = completion("Try Local Hero.")
            self.assertEqual(self.turn("Recommend a movie for me."), "Try Local Hero.")
        play.assert_called_once()
        self.assert_current("Recommend a movie for me.", "Play something on YouTube Music.")
        self.assertIsNone(self.backend.pending)

    def test_research_then_praise_omits_entire_research_exchange(self):
        with patch.object(self.backend.groq, "research", return_value=ResearchedReply("A film synopsis.", [])):
            self.turn("Research Wolf (1994).")
        self.create.return_value = completion("A rare outbreak of competence.")
        self.assertEqual(self.turn("Good job."), "A rare outbreak of competence.")
        self.assert_current("Good job.", "Research Wolf (1994).")
        self.assertIsNone(self.backend.pending)

    def test_explicit_clarification_cancellation_and_novel_persona_prompt(self):
        self.create.side_effect = [
            completion("Delighted. In the technical sense. Anything else?"),
            completion(tool="ask_for_clarification", arguments='{"question":"Which app should I open?"}'),
        ]
        self.assertEqual(self.turn("Any comment on my regrettable taste in wallpaper?"), "Delighted. In the technical sense.")
        prompt = self.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("affectionate", prompt)
        self.assertIn("newest user message", prompt)
        self.assertIsNone(self.backend.pending)
        self.turn("Open an app.")
        self.assertIsNotNone(self.backend.pending)
        self.assertEqual(self.turn("That’s all."), "Very well.")
        self.assertIsNone(self.backend.pending)

    def test_volume_aliases_use_relative_keys_and_keep_mute(self):
        received = []
        def transport(request):
            received.append(request.url.path)
            if request.url.path == "/query/device-info":
                return httpx.Response(200, text="<device-info><serial-number>test-tv</serial-number></device-info>")
            return httpx.Response(200)
        factory = httpx.Client
        self.backend.groq.roku.ip = "192.168.1.47"
        with patch("silas.roku.httpx.Client", side_effect=lambda **kwargs:
                   factory(transport=httpx.MockTransport(transport), **kwargs)):
            for text in ("Make the TV louder", "Could you turn the TV volume down, please?",
                         "Toggle mute", "Switch to HDMI two"):
                self.assertIn("accepted", self.turn(text))
        self.assertEqual([path for path in received if path.startswith("/keypress/")], ["/keypress/VolumeUp"] * 3 + ["/keypress/VolumeDown"] * 3 +
                         ["/keypress/VolumeMute", "/keypress/InputHDMI2"])
        self.create.assert_not_called()

    def test_http_400_logs_redacted_provider_detail_and_next_turn_recovers(self):
        self.backend.groq.settings = Settings("sample-groq", "sample-fish", field_log=True)
        request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        error = BadRequestError("Bad Request", response=httpx.Response(400, request=request), body={
            "error": {"code": "invalid_request_error", "param": "messages",
                      "message": "Malformed role sequence, gsk_hidden, sample-groq, Old utterance."}})
        self.create.side_effect = [error, completion("Operational.")]
        with patch("builtins.print") as log:
            with self.assertRaises(ProviderError):
                self.turn("Old utterance.")
        data = str([entry for entry in log.call_args_list if "groq_error" in str(entry)])
        self.assertIn("Malformed role sequence", data)
        self.assertNotIn("gsk_hidden", data)
        self.assertNotIn("sample-groq", data)
        self.assertNotIn("Old utterance.", data)
        with patch("builtins.print"):
            self.assertEqual(self.turn("Fresh utterance."), "Operational.")
        self.assertEqual(self.create.call_count, 2)


class SpeechAndMusic(unittest.TestCase):
    def test_numbers_reach_fish_as_words(self):
        fish = FishService(Settings("sample-groq", "sample-fish"))
        cases = {
            "96.": "ninety-six.",
            "**96**": "ninety-six.",
            "−3.05": "minus three point zero five.",
            "72°F": "seventy-two degrees Fahrenheit.",
            "12°C": "twelve degrees Celsius.",
            "HDMI 2": "H D M I two.",
            "1994": "nineteen ninety-four.",
            "2026-11-24": "the twenty-fourth of November, two thousand and twenty-six.",
            "Meet at 7:05 PM.": "Meet at seven oh five P M.",
            "£2.50": "two pounds and fifty pence.",
            "$1.01": "one dollar and one cent.",
            "12.5%": "twelve point five percent.",
            "3.5 km": "three point five kilometres.",
            "96 [1] https://example.com/result": "ninety-six.",
        }
        for display, expected in cases.items():
            for fmt in ("wav", "pcm"):
                with self.subTest(display=display, fmt=fmt):
                    self.assertEqual(fish._request(display, fmt)["json"]["text"], expected)

    def test_account_page_is_brought_forward_before_playback(self):
        music = Music(Path("profile"), "msedge")
        self.addCleanup(music.close)
        with patch.object(music, "_browser") as browser, patch.object(music, "control") as control:
            browser.return_value.url = "https://accounts.google.com/signin"
            self.assertEqual(music.execute("play", "The Chain"), SIGN_IN)
            browser.return_value.bring_to_front.assert_called_once()
            control.assert_not_called()
