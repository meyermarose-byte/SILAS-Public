from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import httpx
from PySide6.QtWidgets import QApplication, QMainWindow

from silas.actions import DesktopActions
from silas.config import Settings
from silas.music_bridge import MusicBridge
from silas.providers import GroqService
from silas.research import ResearchedReply, Source, research
from silas.ui import SilasApp


class Stabilization(unittest.TestCase):
    def test_citation_scope_stays_inside_research_entry(self):
        qt = QApplication.instance() or QApplication([])
        app = SilasApp(QMainWindow(), preview=True)
        try:
            url = "https://example.com/wolf"
            app.append("SILAS", ResearchedReply("Wolf. [Evidence](" + url + ")", [Source("Film source", url)]))
            entries = [("You", "Good job."), ("SILAS", "A competent afternoon."),
                       ("You", "Whisper transcription"), ("SILAS", "Operational.")]
            for role, text in entries:
                app.append(role, text)
            document = app.transcript.document()
            anchors = []
            block = document.begin()
            while block.isValid():
                fragments = block.begin()
                while not fragments.atEnd():
                    fragment = fragments.fragment()
                    if fragment.isValid() and fragment.charFormat().isAnchor():
                        anchors.append((fragment.text(), fragment.charFormat().anchorHref()))
                    fragments += 1
                block = block.next()
            self.assertEqual(anchors, [("Evidence", url), ("Film source", url)])
            for _, message in entries:
                self.assertIn(message, document.toPlainText())
        finally:
            app.close()

    @patch("silas.providers.Groq")
    def test_praise_disables_search_but_explicit_followup_is_grounded(self, _):
        service = GroqService(Settings("sample-groq", "sample-fish"))
        create = service.client.chat.completions.create
        create.return_value = NS(choices=[NS(message=NS(content="Competence strikes again.", tool_calls=[]))])
        history = [{"role": "user", "content": "Research Wolf (1994)."},
                   {"role": "assistant", "content": ResearchedReply("A film.", [])}]
        with patch.object(service, "research", return_value="Further research.") as lookup:
            self.assertEqual(service.reply(history, "Good job."), "Competence strikes again.")
            self.assertNotIn("tools", create.call_args.kwargs)
            lookup.assert_not_called()
            self.assertEqual(service.reply(history, "Tell me more."), "Further research.")
            self.assertIn("Wolf (1994)", lookup.call_args.args[0])

    def test_transient_failure_retries_once_and_permanent_failure_does_not(self):
        source = Source("Film", "https://example.com/wolf")
        report = Mock()
        with patch("silas.research.groq_search", side_effect=[httpx.ReadTimeout("slow"), ("Film facts.", [source])]) as query:
            answer = research(Mock(), "model", "Research Wolf", True, on_attempt=report)
            self.assertEqual(query.call_count, 2)
            self.assertEqual(answer.sources, (source,))
            self.assertIn("retrying once", str(report.call_args_list))
        with patch("silas.research.groq_search", side_effect=httpx.ReadTimeout("slow")) as query:
            answer = research(Mock(), "model", "Research Wolf", True)
            self.assertEqual(query.call_count, 2)
            self.assertNotIsInstance(answer, ResearchedReply)
        response = httpx.Response(403, request=httpx.Request("GET", "https://example.com"))
        with patch("silas.research.groq_search", side_effect=httpx.HTTPStatusError("denied", request=response.request, response=response)) as query:
            self.assertNotIsInstance(research(Mock(), "model", "Research Wolf", True), ResearchedReply)
            query.assert_called_once()

    @patch("silas.actions.os.startfile", create=True)
    @patch.object(DesktopActions, "_require_windows")
    @patch.object(DesktopActions, "_confirm_website", return_value=False)
    def test_navigation_confirmation_is_scoped(self, confirm, require_windows, open_url):
        actions = DesktopActions()
        self.assertTrue(actions.execute("open_website", {"url": "http://example.com/news"}, explicit_navigation=True)["ok"])
        confirm.assert_not_called()
        for link in ("https://example.com/checkout", "https://example.com/?transaction=1"):
            self.assertFalse(actions.execute("open_website", {"url": link}, explicit_navigation=True)["ok"])
        self.assertFalse(actions.execute("open_website", {"url": "https://example.com"})["ok"])
        self.assertFalse(DesktopActions(confirm_navigation=True).execute(
            "open_website", {"url": "https://example.com"}, explicit_navigation=True)["ok"])
        self.assertFalse(actions.execute("open_website", {"url": "https://example.com/file%2Eexe"},
                                         explicit_navigation=True)["ok"])
        self.assertFalse(actions.execute("open_website", {"url": "http://127.0.0.1"},
                                         explicit_navigation=True)["ok"])
        self.assertEqual(confirm.call_count, 4)
        open_url.assert_called_once_with("http://example.com/news")

    @patch("silas.providers.Groq")
    def test_literal_website_uses_explicit_permission_and_music_open_uses_music_backend(self, _):
        service = GroqService(Settings("sample-groq", "sample-fish"))
        service.actions = Mock()
        service.actions.execute.return_value = {"ok": True, "message": "Sent."}
        service.reply([], "Could you visit https://example.com please?")
        service.actions.execute.assert_called_once_with("open_website", {"url": "https://example.com"},
                                                        explicit_navigation=True)
        service.music = Mock()
        service.music.execute.return_value = "Music opened."
        service.reply([], "Open https://music.youtube.com")
        service.music.execute.assert_called_once_with("open", None)
        service.client.chat.completions.create.assert_not_called()

    def test_music_bridge_requires_pairing_and_confirmed_result(self):
        with TemporaryDirectory() as directory, patch("silas.music_bridge.PORT", 0):
            actions = Mock()
            bridge = MusicBridge(Path(directory), actions)
            bridge.start()
            try:
                url = f"http://127.0.0.1:{bridge.server.server_port}"
                key = bridge.path.read_text()
                headers = {"Authorization": "Bearer " + key}
                client = httpx.Client(trust_env=False)
                self.addCleanup(client.close)
                self.assertEqual(client.post(url + "/poll").status_code, 403)
                results = []
                worker = Thread(target=lambda: results.append(bridge.execute("play", "The Chain")), daemon=True)
                worker.start()
                command = None
                for _ in range(30):
                    command = client.post(url + "/poll", headers=headers).json()
                    if command:
                        break
                self.assertEqual(command["value"], "The Chain")
                self.assertIsNone(client.post(url + "/poll", headers=headers).json())
                client.post(url + "/result", headers=headers, json={"id": "wrong", "state": "playing", "title": "Wrong"})
                self.assertEqual(results, [])
                client.post(url + "/result", headers=headers, json={"id": command["id"], "state": "playing", "title": "The Chain"})
                worker.join(2)
                self.assertEqual(results, ["YouTube Music is playing The Chain."])
            finally:
                bridge.close()
