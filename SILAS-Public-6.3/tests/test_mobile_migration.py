from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from silas.config import Settings

from silas.migration import import_legacy, snapshot
from silas.windows_release import activate, rollback


class MigrationTests(unittest.TestCase):
    def test_import_and_release_rollback_preserve_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous = root / "Prior SILAS"
            previous.mkdir()
            (previous / ".env").write_text("SILAS_WAKE_MODEL=custom.onnx\n", encoding="utf-8")
            (previous / "custom.onnx").write_bytes(b"user model")
            (previous / "silas_persona.md").write_text("Custom persona", encoding="utf-8")
            (previous / "music-profile").mkdir()
            (previous / "music-profile" / "Preferences").write_text("profile")
            database = previous / "memory.sqlite3"
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE notes (value TEXT)")
                db.execute("INSERT INTO notes VALUES ('remembered')")
            db.close()

            data = root / "stable"
            data.mkdir()
            import_legacy(previous, data)
            (data / ".env").write_bytes((previous / ".env").read_bytes())
            self.assertEqual((data / "silas_persona.md").read_text(), "Custom persona")
            self.assertEqual((data / "music-profile" / "Preferences").read_text(), "profile")
            self.assertTrue(database.exists())
            mobile = data / "mobile"
            mobile.mkdir()
            (mobile / "authority.json").write_text("CA placeholder")
            (mobile / "network-address.txt").write_text("192.168.1.17")
            (data / "roku-device.json").write_text('{"ip":"192.168.1.42"}')
            with sqlite3.connect(mobile / "devices.sqlite3") as db:
                db.execute("CREATE TABLE devices (value TEXT)")
                db.execute("INSERT INTO devices VALUES ('paired')")
            db.close()

            releases = [root / "Phase 6 release A", root / "Phase 6 release B"]
            for release in releases:
                release.mkdir()
                (release / "Launch SILAS.cmd").touch()
                activate(data, release)
            self.assertEqual((data / "active-release.txt").read_text().strip(), str(releases[1]))
            rollback(data)
            self.assertEqual((data / "active-release.txt").read_text().strip(), str(releases[0]))
            self.assertEqual((mobile / "authority.json").read_text(), "CA placeholder")
            self.assertEqual((mobile / "network-address.txt").read_text(), "192.168.1.17")
            self.assertEqual((data / ".env").read_bytes(), (previous / ".env").read_bytes())
            self.assertEqual((data / "silas_persona.md").read_text(), "Custom persona")
            saved = snapshot(data)
            self.assertEqual((saved / "roku-device.json").read_bytes(), (data / "roku-device.json").read_bytes())
            self.assertEqual((saved / "mobile" / "network-address.txt").read_bytes(),
                             (mobile / "network-address.txt").read_bytes())
            self.assertEqual((saved / "custom-audio" / "silas_wake_model.onnx").read_bytes(), b"user model")
            (previous / "custom.onnx").unlink()
            with patch.dict(os.environ, {"SILAS_DATA_HOME": str(data), "GROQ_API_KEY": "mock-groq",
                                         "FISH_AUDIO_API_KEY": "mock-fish", "SILAS_WAKE_ENABLED": "1",
                                         "SILAS_WAKE_MODEL": "custom.onnx"}, clear=True):
                self.assertEqual(Path(Settings.load().wake_model).read_bytes(), b"user model")
            for path, query, value in [(saved / "memory.sqlite3", "SELECT * FROM notes", "remembered"),
                                       (saved / "mobile" / "devices.sqlite3", "SELECT * FROM devices", "paired")]:
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute(query).fetchone(), (value,))
                db.close()
