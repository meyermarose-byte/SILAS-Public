import io
import socket
import ssl
import tempfile
import time
import unittest
import wave
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4
from unittest.mock import Mock, patch

import httpx

from silas.backend import Assistant
from silas.command import FollowupReply
from silas.config import Settings
from silas.mobile import API, Mobile, static_files
from silas.mobile_tls import private_ip, suggested_ip


def wav_sample():
    result = io.BytesIO()
    with wave.open(result, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 800)
    return result.getvalue()


def network_address():
    try:
        address = str(private_ip(suggested_ip()))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((address, 0))
        return address
    except (OSError, ValueError):
        raise unittest.SkipTest("A private IPv4 interface is required for HTTPS integration tests")


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.address = network_address()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.audio = wav_sample()
        self.settings = Settings("mock-groq-key", "mock-fish-key", data_dir=self.data, roku_ip="192.168.1.8")
        self.chat = Mock(return_value="Reply on your phone.")
        self.transcription = Mock(return_value="Hello from the microphone")
        self.tts = Mock(side_effect=lambda *_args, **_kwargs: iter([self.audio]))
        self.start()

    def start(self, port=0):
        from types import SimpleNamespace
        client = Mock()
        client.chat.completions.create.side_effect = lambda **options: self.chat(**options)
        client.audio.transcriptions.create.side_effect = lambda **options: SimpleNamespace(
            text=self.transcription(**options))
        with patch("silas.providers.Groq", return_value=client):
            self.assistant = Assistant(self.settings)
        self.assistant.fish.chunks = self.tts
        self.service = Mobile(self.assistant, self.data / "mobile", self.address, port)
        self.origin = self.service.origin
        self.addCleanup(self.assistant.close)
        service = self.service
        self.addCleanup(lambda: service.close() if service.thread.is_alive() else None)

    def client(self):
        root = self.data / "mobile" / "SILAS Home Network CA.cer"
        tls = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(root.read_bytes()))
        client = httpx.Client(base_url=self.origin, verify=tls, trust_env=False,
                              headers={"Origin": self.origin})
        self.addCleanup(client.close)
        return client

    def post(self, client, action, **data):
        return client.post(API + action, json=data)

    def pair(self, client):
        code = self.service.invite().partition("#pair=")[2]
        response = self.post(client, "pair", code=code)
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("Secure", response.headers["Set-Cookie"])
        return code

    def wait_turn(self, client):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            result = client.get(API + "turn").json()
            if not result.get("busy"):
                return result
            time.sleep(.025)
        self.fail("Turn did not complete")

    def text_turn(self, client, text, mute=False):
        response = self.post(client, "text-turn", text=text, mute=mute, id=str(uuid4()))
        self.assertEqual(response.status_code, 200, response.text)
        return self.wait_turn(client)

    def test_pairing_origin_and_revocation(self):
        client = self.client()
        self.assertEqual(client.get(API + "status").status_code, 401)
        self.assertEqual(self.post(client, "text-turn", text="Open Notepad").status_code, 401)
        self.assertEqual(client.get("/.env").status_code, 404)
        code = self.pair(client)
        self.assertEqual(self.post(client, "pair", code=code).status_code, 403)
        self.assertEqual(client.post(API + "new", headers={"Origin": "https://other.example"},
                                     json={}).status_code, 403)
        self.assertEqual(client.get(API + "status", headers={"Host": "other.example"}).status_code, 421)
        self.assertEqual(client.get(API + "status").status_code, 200)
        self.assertTrue(self.service.devices()[0][2])
        self.service.revoke(self.service.devices()[0][0])
        self.assertEqual(client.get(API + "status").status_code, 401)

    def test_audio_transcription_text_and_phone_audio(self):
        client = self.client()
        self.pair(client)
        self.assistant.groq.reply = Mock(side_effect=["Voice response", "Text response"])
        response = client.post(API + "audio-turn", content=self.audio,
                               headers={"Content-Type": "audio/wav", "X-Silas-Turn": str(uuid4())})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.wait_turn(client)["text"], "Hello from the microphone")
        self.assertEqual(self.transcription.call_args.kwargs["file"],
                         ("speech.wav", self.audio, "audio/wav"))
        self.assertEqual(client.get(API + "speech").content, self.audio)
        result = self.text_turn(client, "Quiet please", mute=True)
        self.assertEqual(result["answer"], "Text response")
        self.assertFalse(result["audio"])
        self.assertEqual(self.tts.call_count, 1)
        self.assertEqual(client.get(API + "speech").status_code, 404)

    def test_real_routing_shared_memory_and_isolated_context(self):
        client = self.client()
        self.pair(client)
        self.assistant.groq.roku.execute = Mock(return_value="Roku accepted the HDMI 2 input.")
        self.assistant.groq.actions.execute = Mock(return_value={"ok": True, "message": "Notepad opened."})
        from types import SimpleNamespace
        self.chat.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="", tool_calls=[SimpleNamespace(type="function", function=SimpleNamespace(
                name="open_application", arguments='{"application":"notepad"}'))]))])
        self.text_turn(client, "Switch to HDMI 2", mute=True)
        self.assistant.groq.roku.execute.assert_called_once_with("InputHDMI2", None)
        self.text_turn(client, "Open Notepad", mute=True)
        self.assistant.groq.actions.execute.assert_called_once()
        self.assistant.reply([], "Remember that my aquarium is freshwater")
        notes = self.text_turn(client, "Recall aquarium", mute=True)
        self.assertIn("freshwater", notes["answer"])
        self.assistant.pending = ("desktop", None)
        self.assistant.activate_followup()
        self.post(client, "new")
        self.assertEqual(self.assistant.pending, ("desktop", None))
        self.assertEqual(client.get(API + "history").json()["history"], [])

    def test_desktop_and_phone_keep_separate_turns_during_concurrent_use(self):
        client = self.client()
        self.pair(client)
        entered, release = Event(), Event()

        def reply(_history, text, **_options):
            if text == "Desktop turn":
                entered.set()
                release.wait(3)
                return FollowupReply("Choose a desktop application.", ("desktop", None))
            return "Separate mobile reply."

        self.assistant.groq.reply = reply
        desktop = Thread(target=self.assistant.reply, args=([], "Desktop turn"))
        desktop.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.post(client, "text-turn", text="Phone turn",
                                       mute=True, id=str(uuid4())).status_code, 200)
            self.assertTrue(client.get(API + "turn").json()["busy"])
        finally:
            release.set()
            desktop.join(3)
        self.assertEqual(self.wait_turn(client)["answer"], "Separate mobile reply.")
        self.assertEqual(self.assistant.pending, ("desktop", None))
        self.assertEqual(self.assistant.recent()[-1][0], "Desktop turn")
        self.assertEqual(client.get(API + "history").json()["history"][0]["content"], "Phone turn")

    def test_followup_cancellation_and_private_output(self):
        client = self.client()
        self.pair(client)
        self.assistant.groq.reply = Mock(return_value=FollowupReply(
            "Choose an input. mock-groq-key", ("roku_input", ())))
        result = self.text_turn(client, "Change TV input")
        self.assertGreater(result["followup"], 0)
        self.assertNotIn("mock-groq-key", result["answer"])
        self.assertNotIn("mock-groq-key", self.tts.call_args.args[0])
        self.assertEqual(self.post(client, "played", id=result["id"]).status_code, 200)
        self.assertEqual(self.post(client, "cancel").status_code, 200)
        self.assertEqual(self.wait_turn(client)["state"], "cancelled")
        self.assertEqual(client.get(API + "speech").status_code, 404)

    def test_authenticated_phone_runs_youtube_keyboard_flow(self):
        from silas.command import FollowupReply
        from silas.roku import RokuAccepted
        client = self.client()
        self.pair(client)
        with patch.object(self.assistant.groq.roku, "execute", side_effect=[
                    FollowupReply("Open the keyboard.", ("youtube_keyboard", "fern care")),
                    RokuAccepted("Search text sent.", "youtube"),
                ]) as execute:
            start = self.text_turn(client, "Search YouTube for fern care", mute=True)
            self.assertIn("keyboard", start["answer"])
            result = self.text_turn(client, "keyboard ready", mute=True)
            self.assertEqual(result["answer"], "Search text sent.")
            self.assertEqual([call.args for call in execute.call_args_list],
                             [("app_media", ("youtube", "prepare", "fern care")),
                              ("app_media", ("youtube", "search", "fern care"))])

    def test_replayed_old_turn_cannot_repeat_a_roku_action(self):
        from silas.roku import RokuAccepted
        client = self.client()
        self.pair(client)
        first = str(uuid4())
        with patch.object(self.assistant.groq.roku, "execute",
                          return_value=RokuAccepted("Accepted.", "VolumeUp")) as execute:
            request = {"text": "Turn the volume up three notches", "mute": True, "id": first}
            self.assertEqual(self.post(client, "text-turn", **request).status_code, 200)
            self.wait_turn(client)
            self.text_turn(client, "Remember that the fern needs watering", mute=True)
            self.assertEqual(self.post(client, "text-turn", **request).status_code, 409)
            execute.assert_called_once_with("VolumeUp", 3)

    def test_restart_upgrade_uses_same_cookie_address_ca_and_memory(self):
        from silas.roku import RokuAccepted
        client = self.client()
        self.pair(client)
        with patch("silas.mobile.BUILD", "6.1.0"):
            self.assertEqual(client.get(API + "status").json()["build"], "6.1.0")
        self.assistant.groq.reply = Mock(return_value="Before the upgrade.")
        self.text_turn(client, "A saved mobile turn", mute=True)
        self.assistant.reply([], "Remember that the observatory has a dome")
        port = self.service.server.server_port
        self.service.close()
        with self.assertRaises(httpx.TransportError):
            client.get(API + "status")
        with patch("silas.mobile.BUILD", "6.1.1"):
            self.start(port)
            self.assertEqual(client.get(API + "status").json()["build"], "6.1.1")
            self.assertEqual(client.get(API + "history").json()["history"][-1]["content"], "Before the upgrade.")
            result = self.text_turn(client, "Recall observatory", mute=True)
            self.assertIn("dome", result["answer"])
            with patch.object(self.assistant.groq.roku, "execute",
                              return_value=RokuAccepted("Roku accepted Home.", "Home")) as execute:
                result = self.text_turn(client, "Put the Roku on the home screen", mute=True)
                self.assertIn("Roku accepted Home", result["answer"])
                execute.assert_called_once_with("Home", None)
        self.assertEqual(len(self.service.devices()), 1)
        self.assertNotIn(b"__SHELL_VERSION__", static_files()["/sw.js"][0])
