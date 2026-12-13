from importlib.util import find_spec
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from silas.config import BUNDLED_WAKE_MODEL, Settings
from silas.wake import detector_frame, command_text, load_model
from silas.windows_setup import copy_configuration, find_configurations


class BundledWakeTests(unittest.TestCase):
    @patch("silas.config.load_dotenv")
    def test_bundled_default_and_push_to_talk_opt_out(self, dotenv):
        keys = dict(GROQ_API_KEY="sample", FISH_AUDIO_API_KEY="sample")
        with patch.dict(os.environ, keys, clear=True):
            settings = Settings.load()
            self.assertEqual(Path(settings.wake_model), BUNDLED_WAKE_MODEL)
            self.assertEqual(settings.wake_phrase, "Hey Silas")
            os.environ["SILAS_WAKE_ENABLED"] = "0"
            self.assertEqual(Settings.load().wake_model, "")

    def test_command_text_strips_bundled_wake_phrase(self):
        self.assertEqual(command_text("Hey, Silas!"), "")
        self.assertEqual(command_text("Hey Silas, turn down the volume."), "turn down the volume.")

    @unittest.skipUnless(find_spec("openwakeword") is not None and all((BUNDLED_WAKE_MODEL.parent / name).is_file() for name in ("hey_silas.onnx", "melspectrogram.onnx", "embedding_model.onnx")), "openWakeWord optional outside Windows")
    def test_real_onnx_model_and_frontends_score_silence_at_supported_rates(self):
        from scipy.signal import resample_poly

        model = load_model(BUNDLED_WAKE_MODEL)
        for rate in (16000, 44100, 48000):
            with self.subTest(rate=rate):
                model.reset()
                silence = np.zeros(round(rate * .08), dtype=np.int16)
                frame = detector_frame(silence, rate, resample_poly)
                scores = [model.predict(frame)["hey_silas"] for _ in range(25)]
                self.assertTrue(np.isfinite(scores).all())
                self.assertLess(max(scores), Settings.wake_threshold)


class ConfigurationImportTests(unittest.TestCase):
    def test_search_finds_old_install_and_skips_new_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / "archive" / "old"
            new = root / "new"
            for folder in (old, new):
                (folder / "silas").mkdir(parents=True)
                (folder / "silas" / "__main__.py").touch()
                (folder / ".env").touch()
            (root / ".env").touch()
            self.assertEqual(find_configurations([root], new / ".env"), [old])

    def test_import_preserves_bytes_and_never_replaces_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / "old.env", root / ".env"
            original = b'FISH_AUDIO_REFERENCE_ID="old voice"\r\nSILAS_USER_NAME=Alex\r\n'
            source.write_bytes(original)
            copy_configuration(source, destination)
            self.assertEqual(destination.read_bytes(), original)
            with self.assertRaises(FileExistsError):
                copy_configuration(source, destination)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(destination.read_bytes(), original)

    def test_setup_requires_approval_before_copying(self):
        from PySide6.QtWidgets import QMessageBox
        from silas import windows_setup

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old, new = root / "working", root / "bundle"
            old.mkdir()
            (new / ".silas-launcher").mkdir(parents=True)
            original = b"SILAS_USER_NAME=Alex\n"
            (old / ".env").write_bytes(original)

            with (
                patch.object(windows_setup, "ROOT", root),
                patch.object(windows_setup, "application_data", return_value=new),
                patch.object(windows_setup, "find_configurations", return_value=[old]),
                patch("PySide6.QtWidgets.QApplication"),
                patch("PySide6.QtWidgets.QInputDialog.getItem", return_value=(str(old), True)),
                patch("PySide6.QtWidgets.QMessageBox.question") as approval,
            ):
                approval.return_value = QMessageBox.StandardButton.No
                self.assertEqual(windows_setup.main(), 2)
                self.assertFalse((new / ".env").exists())
                approval.return_value = QMessageBox.StandardButton.Yes
                self.assertEqual(windows_setup.main(), 0)
                self.assertEqual((new / ".env").read_bytes(), original)
                self.assertEqual((old / ".env").read_bytes(), original)
                self.assertEqual(
                    (new / "config-origin.txt").read_text(encoding="utf-8"),
                    str(old),
                )
