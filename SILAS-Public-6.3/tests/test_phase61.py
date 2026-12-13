from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.roku import RokuAccepted, RokuControl, parse_roku_command


INFO = ('<device-info><serial-number>our-tv</serial-number><model-name>TCL Roku TV</model-name>'
        '<software-version>15.3.0</software-version><power-mode>PowerOn</power-mode>'
        '<is-tv>true</is-tv></device-info>')


class RokuFirmware(unittest.TestCase):
    def setUp(self):
        actual = httpx.Client
        self.requests = []
        self.volume = 23
        self.muted = False
        self.audio_supported = True
        self.playback = "play"
        self.active = "home"
        self.statuses = {}
        self.dead_address = None
        self.standby = False
        self.roku = RokuControl("192.168.1.15", "", input_aliases='{"capture card": "HDMI 3"}')
        transport = httpx.MockTransport(self.route)
        options = [
            patch("silas.roku.httpx.Client", side_effect=lambda **kw: actual(transport=transport, **kw)),
            patch("silas.roku.sleep"),
        ]
        for item in options:
            item.start()
            self.addCleanup(item.stop)

    def route(self, request):
        key = request.url.path
        self.requests.append((request.method, request.url.host, request.url.raw_path))
        if request.url.host == self.dead_address:
            raise httpx.ConnectError("offline", request=request)
        fault = self.statuses.get(key)
        if isinstance(fault, Exception):
            raise fault
        if fault:
            return httpx.Response(fault)
        if key == "/query/device-info":
            info = INFO.replace("PowerOn", "Standby") if self.standby else INFO
            if request.url.host == "192.168.1.99":
                info = info.replace("our-tv", "different-tv")
            return httpx.Response(200, text=info)
        if key == "/query/audio-device":
            if not self.audio_supported:
                return httpx.Response(404)
            return httpx.Response(200, text=f"<audio-device><global><volume>{self.volume}</volume>"
                                  f"<muted>{str(self.muted).lower()}</muted></global></audio-device>")
        if key == "/query/media-player":
            return httpx.Response(200, text=f'<player state="{self.playback}"><plugin name="Example"/></player>')
        if key == "/query/apps":
            return httpx.Response(200, text='<apps><app id="custom_19">Netflix</app>'
                                  '<app id="42">Disney+</app><app id="77">HBO Max</app>'
                                  '<app id="90">Film House One</app><app id="91">Film House Two</app>'
                                  '<app id="tvinput.hdmi2">Game</app></apps>')
        if key == "/query/active-app":
            return httpx.Response(200, text=f'<active-app><app id="{self.active}">Current</app></active-app>')
        if key == "/query/tv-channels":
            return httpx.Response(200, text="<tv-channels><channel><number>4.1</number>"
                                  "<name>Local News</name></channel></tv-channels>")
        if key == "/keypress/VolumeUp":
            self.volume += 1
        if key == "/keypress/VolumeDown":
            self.volume -= 1
        if key == "/keypress/VolumeMute":
            self.muted = not self.muted
        if key == "/keypress/PowerOn":
            self.standby = False
        if key == "/keypress/PowerOff":
            self.standby = True
        if key.startswith("/launch/"):
            self.active = key.split("/")[-1]
        return httpx.Response(204)

    def command(self, text):
        result = self.roku.parse(text)
        self.assertIsNotNone(result, text)
        return self.roku.execute(*result)

    def posts(self):
        return [path.decode() for method, _, path in self.requests if method == "POST"]

    def test_remote_keys(self):
        phrases = {
            "Turn on the TV": "PowerOn", "Shut the television down": "PowerOff",
            "Go home": "Home", "Go back twice": "Back", "Move up": "Up", "Move down three times": "Down",
            "Move left": "Left", "Move right": "Right", "Press OK": "Select", "Open options": "Info",
            "Press enter": "Enter", "Delete the last character": "Backspace",
            "Fast-forward": "Fwd", "Rewind": "Rev", "Replay that": "InstantReplay",
            "Next channel": "ChannelUp", "Previous channel": "ChannelDown", "Find my Roku remote": "FindRemote",
            "Turn the volume up": "VolumeUp", "Turn the volume down": "VolumeDown", "Toggle mute": "VolumeMute",
            "Switch to live TV": "InputTuner", "Switch to AV 1": "InputAV1",
            **{f"Switch to HDMI {index}": f"InputHDMI{index}" for index in range(1, 5)},
            "Put the PlayStation on": "InputHDMI2", "Switch to capture card": "InputHDMI3",
            "Go back to the television": "Home", "Switch back to Roku": "Home",
        }
        for phrase, key in phrases.items():
            with self.subTest(phrase=phrase):
                self.assertIsInstance(self.command(phrase), RokuAccepted)
                self.assertEqual(self.posts()[-1], "/keypress/" + key)

    def test_stateful_volume_and_old_firmware(self):
        self.assertIn("volume 25", self.command("Set the television volume to twenty-five"))
        self.assertEqual(self.posts(), ["/keypress/VolumeUp"] * 2)
        self.assertIn("unmuted", self.command("Unmute the TV"))
        self.assertEqual(len(self.posts()), 2)
        self.assertIn("audio muted", self.command("Mute the television"))
        self.assertIn("audio unmuted", self.command("Unmute the television"))
        self.audio_supported = False
        count = len(self.posts())
        self.assertIn("relative", self.command("Set the TV volume to 45"))
        self.assertIn("toggle mute", self.command("Unmute the TV"))
        self.assertEqual(len(self.posts()), count)
        self.command("Increase the volume by ten")
        self.assertEqual(self.posts()[count:], ["/keypress/VolumeUp"] * 10)
        self.assertIn("between 1 and 20", self.command("Turn the TV up thirty"))

    def test_catalog_alias_fuzzy_ambiguity_and_active_verification(self):
        self.assertIn("open on Roku", self.command("Open Neflix on the TV"))
        self.assertIn("Disney+", self.command("Open Disney Plus"))
        self.assertIn("HBO Max", self.command("Switch to HBO"))
        self.assertIsInstance(self.command("Open Film House on the TV"), FollowupReply)
        self.assertIn("find an installed", self.command("Open Unknown Service on TV"))
        self.assertEqual(self.posts(), ["/launch/custom_19", "/launch/42", "/launch/77"])
        self.assertIn("Local News", self.command("List TV channels"))
        self.active = "tvinput.hdmi2"
        self.assertIn("HDMI 2", self.command("Is the PlayStation input selected?"))

    def test_playback_keyboard_and_no_unknown_toggle(self):
        self.assertIn("accepted", self.command("Pause the movie"))
        self.playback = "pause"
        self.assertIn("already", self.command("Pause the movie"))
        self.assertIn("accepted", self.command("Keep playing"))
        self.playback = "close"
        self.assertIn("isn’t reporting", self.command("Keep playing"))
        self.command('Type "A é/?" into the TV')
        self.assertEqual(self.posts(), ["/keypress/Play"] * 2 + [
            "/keypress/Lit_A", "/keypress/Lit_%20", "/keypress/Lit_%C3%A9", "/keypress/Lit_%2F", "/keypress/Lit_%3F"])

    def test_power_sequence_ambiguous_timeout_and_no_replay(self):
        self.standby = True
        self.assertIn("Standby", self.command("Is the television on?"))
        self.assertIn("accepted all", self.command("Turn on the TV and switch to PlayStation"))
        self.assertEqual(self.posts(), ["/keypress/PowerOn", "/keypress/InputHDMI2"])
        self.statuses["/keypress/VolumeDown"] = httpx.ReadTimeout("lost response")
        self.assertIn("Stopped at step 1", self.command("Turn the volume down three and pause the movie"))
        self.assertEqual(self.posts()[-1:], ["/keypress/VolumeDown"])
        self.assertEqual(self.posts().count("/keypress/VolumeDown"), 1)
        self.dead_address = self.roku.ip
        self.assertIn("Fast TV Start", self.command("Wake up the television"))

    def test_identity_checked_dhcp_recovery_persists(self):
        with TemporaryDirectory() as temp:
            data = Path(temp)
            self.roku = RokuControl("192.168.1.15", "", data_dir=data)
            self.assertIn("reachable", self.command("Is the television on?"))
            self.dead_address = self.roku.ip
            with patch("silas.roku.discover_addresses", return_value=["192.168.1.99", "192.168.1.28"]):
                self.assertIn("reachable", self.command("Is the television on?"))
            restarted = RokuControl("192.168.1.15", "", data_dir=data)
            self.assertEqual(restarted.ip, "192.168.1.28")
            self.assertEqual(restarted.identity, "our-tv")
            self.assertEqual(RokuControl("192.168.1.44", "", data_dir=data).ip, "192.168.1.44")

    @patch("silas.providers.Groq")
    def test_shared_controller_with_independent_followups(self, _):
        desktop = Assistant(Settings("mock-groq", "mock-fish", roku_ip="192.168.1.15"))
        phone = desktop.mobile_session(None)
        self.assertIs(desktop.groq.roku, phone.groq.roku)
        desktop.reply([], "Make it quieter")
        phone.reply([], "Turn it up a little")
        desktop.reply([], "Another two")
        self.assertEqual(self.posts(), ["/keypress/VolumeDown"] * 3 + ["/keypress/VolumeUp"] +
                         ["/keypress/VolumeDown"] * 2)
        self.assertIsInstance(phone.reply([], "Open Film House on the TV"), FollowupReply)
        self.assertIn("Film House Two is open", phone.reply([], "Second"))
        desktop.groq.client.chat.completions.create.assert_not_called()


class Parsing(unittest.TestCase):
    def test_queries_aliases_and_desktop_separation(self):
        cases = {
            "Switch to HDMI two": ("InputHDMI2", None),
            "Actually, open YouTube instead": ("launch", "YouTube"),
            "Go home and open Netflix": ("sequence", (("Home", None), ("launch", "Netflix"))),
            "What apps are installed on my television?": ("query", "apps"),
            "What app is currently open?": ("query", "active-app"),
            "What's playing right now?": ("query", "media-player"),
            "What is the television volume?": ("query", "audio-device"),
            "Turn it down a bit": ("VolumeDown", "small"),
            "Turn the TV up five": ("VolumeUp", 5),
            "Switch the TV off": ("PowerOff", None),
            "Go back a few seconds": ("InstantReplay", None),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_roku_command(text), expected)
        for text in ("Open Notepad", "Open YouTube on Chrome", "Do not turn off the TV",
                     "Can HDMI 2 carry audio?", "Turn the volume up on Windows"):
            self.assertIsNone(parse_roku_command(text), text)
