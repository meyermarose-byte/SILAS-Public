from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.media import media_ref, matches, parse_media
from silas.research import ResearchedReply, Source


class MediaTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        groq = patch("silas.providers.Groq")
        groq.start()
        self.addCleanup(groq.stop)
        self.settings = Settings("mock-groq", "mock-fish", roku_ip="192.168.1.7", data_dir=Path(directory.name))
        self.assistant = Assistant(self.settings)
        self.addCleanup(self.assistant.close)
        self.roku = self.assistant.groq.roku
        actual = httpx.Client
        self.calls = []
        self.active = "431"
        self.playing_content = ""
        self.cancel = None
        factory = patch("silas.roku.httpx.Client", side_effect=lambda **options: actual(
            transport=httpx.MockTransport(self.route), **options))
        delays = [factory, patch("silas.roku.sleep"), patch("silas.roku_media.sleep")]
        for item in delays:
            item.start()
            self.addCleanup(item.stop)

    def route(self, request):
        path = request.url.path
        self.calls.append((request.method, request.url.raw_path))
        if path == "/query/device-info":
            return httpx.Response(200, text="<device-info><device-id>tv</device-id></device-info>")
        if path == "/query/apps":
            return httpx.Response(200, text='<apps><app id="431">YouTube</app><app id="12">Netflix</app></apps>')
        if path == "/query/active-app":
            return httpx.Response(200, text=f'<active-app><app id="{self.active}">Current</app></active-app>')
        if path == "/query/media-player":
            return httpx.Response(200, text=f'<player state="play"><plugin id="431" name="YouTube"/>'
                                  f'<contentId>{self.playing_content}</contentId>'
                                  '<position>65000 ms</position><duration>120000 ms</duration></player>')
        if path.startswith("/keypress/Lit_") and self.cancel:
            self.cancel.set()
        return httpx.Response(204)

    def reply(self, text):
        return self.assistant.reply([], text, cancelled=self.cancel)

    def posts(self):
        return [path for method, path in self.calls if method == "POST"]

    def test_direction_and_media_timing(self):
        self.reply("Scroll down three times")
        self.assertEqual(self.posts(), [b"/keypress/Down"] * 3)
        self.assertIn("position 1:05, duration 2:00", self.reply("What's playing right now?"))
        self.assertIn("accepted", self.reply("Pause the video"))

    def test_confirmed_keyboard_foreground_and_cancel(self):
        self.assertIsInstance(self.reply("Search YouTube for é a"), FollowupReply)
        self.assertEqual(self.posts(), [])
        self.assertIsInstance(self.reply("keyboard ready"), str)
        self.assertEqual(self.posts(), [b"/keypress/Lit_%C3%A9", b"/keypress/Lit_%20", b"/keypress/Lit_a"])
        self.reply("Search YouTube for test")
        self.active = "12"
        self.assertIn("foreground", self.reply("keyboard ready"))
        self.active = "431"
        self.reply("Search YouTube for test")
        self.cancel = Event()
        self.assertIn("cancelled", self.reply("keyboard ready"))
        self.assertEqual(self.posts()[-1], b"/keypress/Lit_t")
        self.assertEqual(len(self.posts()), 4)

    def test_video_launch_is_opt_in_and_content_requires_evidence(self):
        link = "https://youtu.be/abcDEF12345"
        self.assertIn("Cast", self.reply(f"Play {link} on the TV"))
        self.assertEqual(self.posts(), [])
        from dataclasses import replace
        self.assistant.groq.settings = replace(self.settings, roku_youtube_deep_link=True)
        self.roku.media_adapters["youtube"].deep_link = True
        self.assertIn("Check the TV", self.reply(f"Play {link} on the TV"))
        self.assertEqual(self.posts(), [b"/launch/431?contentID=abcDEF12345&mediaType=shortFormVideo"])
        self.playing_content = "abcDEF12345"
        self.assertIn("requested video playing", self.reply(f"Play {link} on the TV"))

    def test_persistent_favorites_and_destination_override(self):
        url = "https://www.youtube.com/playlist?list=PL0123456789ab"
        self.assertIn("Saved", self.reply(f"Save {url} as my cleaning playlist on tv"))
        reopened = Assistant(self.settings)
        self.addCleanup(reopened.close)
        self.assertIn("cleaning playlist", reopened.reply([], "Show me my saved playlists"))
        with patch.object(self.assistant.groq.actions, "execute", return_value={"ok": True, "message": "Opened."}) as desktop:
            self.assertIn("Cast", self.reply("Play my cleaning playlist on the TV"))
            desktop.assert_not_called()
            self.assertEqual(self.reply("Play my cleaning playlist on the laptop"), "Opened.")
            desktop.assert_called_once()
        self.assertIn("removed", self.reply("Forget my cleaning playlist"))
        self.assertIn("don’t have", self.reply("Play my cleaning playlist on the TV"))

    def test_resolution_uses_evidence_and_mobile_shares_controller(self):
        source = Source("Moon Song by Example – YouTube", "https://youtu.be/abcDEF12345")
        with patch.object(self.assistant.groq, "research", return_value=ResearchedReply("Result.", (source,))):
            phone = self.assistant.mobile_session(-123)
            self.assertIsInstance(phone.reply([], "Play Moon Song by Example on the TV"), FollowupReply)
            self.assertIn("Search keyboard", phone.reply([], "Search YouTube for Moon Song"))
            self.assertIn("accepted", phone.reply([], "keyboard ready"))
        self.assertTrue(self.posts())
        self.assertIsNone(media_ref("https://youtube.com.evil.example/watch?v=abcDEF12345"))
        self.assertEqual(matches("Different Song", [source], "video"), [])
        self.assertIsNone(parse_media("Play Fleetwood Mac on YouTube Music", "tv"))
