"""Mocked protocol integration and persistent-state regression tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.roku import RokuAccepted, RokuControl, parse_roku_command


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.roku = RokuControl("192.168.1.25", "", data_dir=Path(temp.name))
        self.saver = False
        self.standby = False
        self.awake_on_request = True
        self.dismissible = True
        self.app = "11"
        self.fail_after = None
        self.requests = []
        original = httpx.Client
        for patcher in (patch("silas.roku.sleep"), patch("silas.roku.httpx.Client",
                side_effect=lambda **kw: original(transport=httpx.MockTransport(self.handle), **kw))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def handle(self, request):
        path = request.url.path
        self.requests.append((request.method, path))
        if path == "/query/device-info":
            power = "Standby" if self.standby else "PowerOn"
            return httpx.Response(200, text=f"<device-info><device-id>test</device-id>"
                                  f"<power-mode>{power}</power-mode><is-tv>true</is-tv></device-info>")
        if path == "/query/active-app":
            app = "" if self.standby else f'<app id="{self.app}">YouTube</app>'
            saver = '<screensaver id="22">Clock</screensaver>' if self.saver else ""
            return httpx.Response(200, text=f"<active-app>{app}{saver}</active-app>")
        if request.method == "GET":
            return httpx.Response(404)
        if path == "/keypress/Back" and self.saver and self.dismissible:
            self.saver = False
        if path == "/keypress/PowerOn" and self.awake_on_request:
            self.standby = False
        if self.fail_after is not None and len(self.posts()) == self.fail_after:
            raise httpx.ReadTimeout("No reply")
        return httpx.Response(204)

    def posts(self):
        return [path for method, path in self.requests if method == "POST"]

    def test_exact_volume_and_timeout_no_replay(self):
        for phrase, key in (("Turn the volume up three notches", "VolumeUp"),
                            ("Turn up the volume by three notches", "VolumeUp"),
                            ("Turn down the volume three notches", "VolumeDown")):
            self.requests.clear()
            self.assertEqual(parse_roku_command(phrase), (key, 3))
            self.roku.execute(*parse_roku_command(phrase))
            self.assertEqual(self.posts(), ["/keypress/" + key] * 3)
        self.requests.clear()
        self.assertIn("1 and 20", self.roku.execute("VolumeUp", 21))
        self.assertEqual(self.posts(), [])
        self.fail_after = 2
        self.assertIn("timed out", self.roku.execute("VolumeUp", 3))
        self.assertEqual(self.posts(), ["/keypress/VolumeUp"] * 2)

    def test_screensaver_then_original_unchanged_count(self):
        self.saver = True
        self.roku.execute("VolumeUp", 3)
        self.assertEqual(self.posts(), ["/keypress/Back"] + ["/keypress/VolumeUp"] * 3)
        self.requests.clear()
        self.saver, self.dismissible = True, False
        self.assertIn("original command wasn’t sent", self.roku.execute("VolumeUp", 3))
        self.assertEqual(self.posts(), ["/keypress/Back"])

    def test_standby_requires_verified_power_before_original(self):
        self.standby = True
        self.roku.execute("InputHDMI2")
        self.assertEqual(self.posts(), ["/keypress/PowerOn", "/keypress/InputHDMI2"])
        self.requests.clear()
        self.standby, self.awake_on_request = True, False
        self.assertIn("original command wasn’t sent", self.roku.execute("VolumeMute"))
        self.assertEqual(self.posts(), ["/keypress/PowerOn"])

    def test_raw_navigation_includes_before_after_and_status(self):
        self.saver = True
        report = self.roku.probe_key("Up")
        self.assertIn("Before:", report)
        self.assertIn("After:", report)
        self.assertEqual(self.posts(), ["/keypress/Up"])
        self.assertIn("POST attempts: 1", self.roku.exchange_report())
        self.assertIn("POST http://192.168.1.25:8060/keypress/Up · 204", self.roku.exchange_report())



class KeyboardTests(unittest.TestCase):
    @patch("silas.providers.Groq")
    def test_manual_keyboard_confirmation_survives_normal_followup_timeout(self, _):
        assistant = Assistant(Settings("fake-groq", "fake-fish", followup_wait=3))
        with patch("silas.backend.monotonic", side_effect=[10, 10, 75]), patch.object(
                assistant.groq.roku, "execute", side_effect=[
                    FollowupReply("Open Search.", ("youtube_keyboard", "garden tour")),
                    RokuAccepted("Search text sent.", "youtube"),
                ]) as execute:
            assistant.reply([], "Search YouTube for garden tour")
            self.assertEqual(assistant.pending_seconds(), 120)
            self.assertIn("Search text sent", assistant.reply([], "The search keyboard is open"))
            execute.assert_called_with("app_media", ("youtube", "search", "garden tour"))
        assistant.close()

class FavoritesTests(unittest.TestCase):
    @patch("silas.providers.Groq")
    def test_offline_crud_persists_even_when_conversation_memory_disabled(self, _):
        with TemporaryDirectory() as directory:
            settings = Settings("fake-groq", "fake-fish", data_dir=Path(directory), memory_enabled=False)
            first = Assistant(settings)
            try:
                self.assertIn("Saved", first.reply([], "Save https://youtube.com/playlist?list=PL0123456789 as my cleaning playlist"))
                first.media.library.save("Weekend", first.media.library.list()[0][1], "tv", old_name="cleaning playlist")
            finally:
                first.close()
            second = Assistant(settings)
            try:
                self.assertIn("Weekend", second.reply([], "Show me my saved playlists"))
                self.assertEqual(second.reply([], "Show my Weekend link").sources[0].url,
                                 "https://www.youtube.com/playlist?list=PL0123456789")
                self.assertIn("removed", second.reply([], "Forget my Weekend"))
                self.assertEqual(second.media.library.list(), [])
            finally:
                second.close()
