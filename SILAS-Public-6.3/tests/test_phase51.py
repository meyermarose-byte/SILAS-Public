from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
import os
import unittest
from unittest.mock import Mock, patch

import httpx
import numpy as np
from PySide6.QtWidgets import QApplication, QMainWindow

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.music import Music
from silas.providers import FishService
from silas.research import ResearchedReply, Source
from silas.roku import parse_roku_command
from silas.ui import SilasApp
from silas.wake import BLOCK, WakeCapture


class FieldTesting(unittest.TestCase):
    def test_wolf_display_and_every_fish_format(self):
        url = "https://example.com/wolf"
        text = (
            "## Wolf (1994)\n\n"
            "**Wolf** is a 1994 film starring Jack Nicholson &amp; Michelle Pfeiffer. 〖2†L6-L10〗\n\n"
            "1. Directed by [Mike Nichols](https://example.com/wolf) [1].\n"
            "2. Jack plays a book editor. \\*Really\\*\n\n"
            "<script>bad()</script>\n"
            '<em>It mixes horror and romance.</em> {"tool": {"data": ["discard"]}}\n\n'
            "See https://example.com/reviews.\n\n"
            '{"tool": "web_search", "results": ["raw snippet"]}\n'
            "Sources: https://example.com/metadata"
        )
        answer = ResearchedReply(text, [Source("Film source", url)])
        fish = FishService(Settings("sample-groq", "sample-fish"))
        expected = ("Wolf is a nineteen ninety-four film starring Jack Nicholson & Michelle Pfeiffer. "
                    "Directed by Mike Nichols. Jack plays a book editor. Really. "
                    "It mixes horror and romance.")
        for audio_format in ("wav", "pcm"):
            result = fish._request(answer, audio_format)
            self.assertEqual(result["json"]["text"], expected)
            self.assertEqual(result["json"]["format"], audio_format)
        self.assertIn("**Wolf**", answer)
        self.assertEqual(answer.sources[0].url, url)

    def test_visual_research_keeps_formatting_and_clickable_links(self):
        qt = QApplication.instance() or QApplication([])
        root = QMainWindow()
        app = SilasApp(root, preview=True)
        try:
            url = "https://example.com/wolf"
            app.append("SILAS", ResearchedReply(
                f"## Wolf\n\n**Jack Nicholson** [film]({url})", [Source("Film source", url)]))
            html = app.transcript.toHtml()
            self.assertIn('font-size:x-large; font-weight:700;', html)
            self.assertEqual(html.count(f'href="{url}"'), 2)
        finally:
            app.close()

    @patch("silas.providers.Groq")
    def test_delegated_music_choice_and_affirmative_desktop_followup(self, _):
        with TemporaryDirectory() as directory:
            backend = Assistant(Settings("sample-groq", "sample-fish", data_dir=Path(directory)))
            self.addCleanup(backend.close)
            with patch.object(backend.groq.music, "execute", side_effect=[
                    FollowupReply("What music?", ("music", ())), "YouTube Music is playing The Chain."]) as execute:
                backend.reply([], "Play something on YouTube Music.")
                self.assertIn("The Chain", backend.reply([], "Anything you like"))
                self.assertEqual([call.args[0] for call in execute.call_args_list], ["default", "default"])
            with patch.object(backend.groq, "reply", side_effect=[FollowupReply("Would you like me to open it?", ("desktop", "Could you bring up Notepad?")), "Opened."]) as reply:
                backend.reply([], "Could you bring up Notepad?")
                self.assertEqual(backend.reply([], "Yes."), "Opened.")
                self.assertEqual(reply.call_args.args[1], "Could you bring up Notepad?")

    @patch("silas.providers.Groq")
    @patch("silas.ui.play")
    def test_full_voice_exchange_opens_mic_after_first_playback(self, play, _):
        with TemporaryDirectory() as tmp:
            backend = Assistant(Settings("sample-groq", "sample-fish", data_dir=Path(tmp)))
            self.addCleanup(backend.close)
            music = backend.groq.music
            app = SilasApp.__new__(SilasApp)
            app.backend = backend
            app.groq = backend.groq
            app.fish = Mock()
            app.events = Queue()
            app.cancelled = Event()
            app.cue_cancelled = Event()
            app.wake = Mock()
            app.closed = app.preview = app.recording = app.followup = False
            app.wake_active = app.wake_available = app.busy = True
            app.history = []
            app.eye = Mock()
            app.ready = app.standby = app.append = app.set_status = Mock()
            app.clear_button = app.stop_button = Mock()
            app.groq.client.audio.transcriptions.create.side_effect = [
                Mock(text="Play something on YouTube Music."), Mock(text="Fleetwood Mac")]
            play.side_effect = lambda *_, **__: app.wake.start.assert_not_called()
            with patch.object(music, "execute", side_effect=[
                    FollowupReply("What artist or song would you like?", ("music", ())),
                    "YouTube Music is playing Fleetwood Mac.",
            ]) as execute:
                app.run_turn(b"first", [])
                app.poll()
                app.wake.start.assert_called_once_with(followup=True)
                app.wake.start.reset_mock()
                app.wake.pause()
                app.run_turn(b"followup", app.history)
                app.poll()
                self.assertEqual([call.args for call in execute.call_args_list],
                                 [("default", None), ("play", "Fleetwood Mac")])
                self.assertIsNone(backend.pending)
                self.assertFalse(app.wake_active)

    @patch("silas.providers.Groq")
    def test_change_input_then_select_second_discovered_port(self, _):
        requests = []
        def route(request):
            requests.append((request.method, request.url.path))
            if request.url.path == "/query/device-info":
                return httpx.Response(200, text="<device-info><serial-number>test-tv</serial-number></device-info>")
            if request.method == "GET":
                return httpx.Response(200, text=(
                    '<apps><app id="tvinput.hdmi1">Cable</app>'
                    '<app id="tvinput.hdmi2">PlayStation</app></apps>'
                ))
            return httpx.Response(200)

        factory = httpx.Client
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "SILAS_DATA_HOME": directory, "GROQ_API_KEY": "sample-groq",
            "FISH_AUDIO_API_KEY": "sample-fish", "SILAS_ROKU_IP": "192.168.1.27"
        }, clear=True), patch("silas.roku.httpx.Client", side_effect=lambda **kwargs:
                               factory(transport=httpx.MockTransport(route), **kwargs)):
            backend = Assistant(Settings.load())
            self.addCleanup(backend.close)
            response = backend.reply([], "Change the TV input")
            self.assertIn("PlayStation", response)
            self.assertIn("accepted", backend.reply([], "the second one"))
            self.assertIn("accepted", backend.reply([], "Can you switch to the PlayStation?"))
            self.assertIn("accepted", backend.reply([], "Switch to HDMI one"))
        self.assertEqual([path for method, path in requests if method == "POST"],
                         ["/keypress/InputHDMI2", "/keypress/InputHDMI2", "/keypress/InputHDMI1"])
        self.assertIn(("GET", "/query/apps"), requests)
        self.assertEqual(parse_roku_command("Set the TV input to HDMI-3"), ("InputHDMI3", None))

    @patch("silas.providers.Groq")
    def test_upgrade_reads_existing_settings_and_keeps_memory(self, _):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"SILAS_DATA_HOME": folder}, clear=True):
            config = Path(folder) / ".env"
            saved = b"GROQ_API_KEY=sample-groq\nFISH_AUDIO_API_KEY=sample-fish\nSILAS_ROKU_IP=192.168.1.27\n"
            config.write_bytes(saved)
            with patch("silas.windows_setup.application_data", return_value=Path(folder)):
                from silas.windows_setup import main
                self.assertEqual(main(), 0)
            first = Assistant(Settings.load())
            first.memory.command("Remember preference: tea")
            first.close()
            second = Assistant(Settings.load())
            self.addCleanup(second.close)
            self.assertEqual(second.groq.roku.ip, "192.168.1.27")
            self.assertIn("tea", second.memory.command("Review memory"))
            self.assertEqual(config.read_bytes(), saved)

    @patch("silas.providers.Groq")
    def test_natural_desktop_intent_and_unsolicited_tool_calls(self, _):
        backend = Assistant(Settings("sample-groq", "sample-fish"))
        create = backend.groq.client.chat.completions.create
        call = Mock(type="function")
        call.function.name = "open_application"
        call.function.arguments = '{"application":"notepad"}'
        tool_request = Mock(choices=[Mock(message=Mock(tool_calls=[call]))])
        ordinary = Mock(choices=[Mock(message=Mock(content="Notepad is a plain-text editor."))])
        create.side_effect = [tool_request, ordinary]
        with patch.object(backend.groq.actions, "execute", return_value={"ok": True, "message": "Opened."}) as action:
            self.assertEqual(backend.reply([], "Would you mind bringing up Notepad?"), "Opened.")
            self.assertIn("plain-text", backend.reply([], "Why would I use Notepad?"))
            action.assert_called_once()
            self.assertNotIn("tools", create.call_args.kwargs)

    def test_default_music_prefers_verified_liked_playback_and_can_try_mix(self):
        player = Music(Path("profile"), "msedge")
        self.addCleanup(player.close)
        with patch.object(player, "_browser"), patch.object(player, "control", side_effect=[
                OSError, "YouTube Music is playing The Chain.",
        ]) as control:
            self.assertIn("The Chain", player.execute("default", None))
            self.assertEqual([call.args[1:] for call in control.call_args_list],
                             [("liked", None), ("mix", None)])

    def test_followup_timeout_is_independent_of_wake_phrase_detection(self):
        capture = WakeCapture(Settings("sample-groq", "sample-fish", wake_wait=1, followup_wait=2), followup=True)
        capture.activate()
        quiet = np.zeros(BLOCK, dtype=np.int16)
        for _ in range(24):
            self.assertFalse(capture.capture(quiet))
        self.assertTrue(capture.capture(quiet))
        self.assertFalse(capture.heard_speech)
