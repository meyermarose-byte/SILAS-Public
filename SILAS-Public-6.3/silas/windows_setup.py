"""Find a previous SILAS configuration and import it with explicit approval."""
from pathlib import Path
import os
import subprocess
import sqlite3

from .config import ROOT, application_data

TITLE = "SILAS setup"


def find_configurations(roots, destination):
    """Search common folders to limited depth without opening any .env files."""
    pending = [(root, 0) for root in roots]
    visited = set()
    found = set()
    while pending:
        folder, depth = pending.pop()
        try:
            if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
                continue
            folder = folder.resolve()
            if folder in visited or folder == destination.parent:
                continue
            visited.add(folder)
            if (folder / ".env").is_file() and (folder / "silas" / "__main__.py").is_file():
                found.add(folder)
                continue
            if depth < 3:
                pending.extend((child, depth + 1) for child in folder.iterdir()
                               if not child.name.startswith(".") and child.is_dir())
        except OSError:
            continue
    return sorted(found, key=lambda path: str(path).casefold())


def configuration_roots():
    home = Path.home()
    roots = [home / name for name in ("Desktop", "Documents", "Downloads", "SILAS")]
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.getenv(variable):
            roots.extend(Path(os.environ[variable]) / name for name in ("Desktop", "Documents"))
    return roots


def copy_configuration(source, destination):
    """Copy byte for byte using exclusive creation."""
    content = source.read_bytes()
    target = destination.open("xb")
    try:
        with target:
            target.write(content)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main():
    data = application_data()
    destination = data / ".env"
    if destination.is_file():
        return 0
    data.mkdir(parents=True, exist_ok=True)

    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

    app = QApplication([])
    found = find_configurations(configuration_roots(), destination)
    choices = {str(folder): folder for folder in sorted(
        found, key=lambda item: (item / ".env").stat().st_mtime, reverse=True)}
    if (ROOT / ".env").is_file():
        choices[str(ROOT)] = ROOT
    browse = "Browse for another SILAS folder…"
    fresh = "Create settings for a new installation…"
    while True:
        selected, ok = QInputDialog.getItem(
            None, TITLE, "Choose your existing SILAS installation or create settings.",
            [*choices, browse, fresh], 0, False,
        )
        if not ok:
            return 2
        if selected == fresh:
            try:
                copy_configuration(ROOT / ".env.example", destination)
                subprocess.run(["notepad.exe", str(destination)], check=False)
            except OSError:
                QMessageBox.critical(None, TITLE, "Could not open the settings file. Check folder access.")
                return 1
            return 0
        if selected == browse:
            selected = QFileDialog.getExistingDirectory(
                None, "Select the folder containing your working SILAS configuration", str(Path.home()),
            )
            if not selected:
                return 2
        folder = Path(selected).resolve()
        source = folder / ".env"
        if source == destination or not source.is_file():
            QMessageBox.warning(None, TITLE, "Choose your working SILAS folder containing a .env file.")
            continue

        approved = QMessageBox.question(
            None, "Approve copying SILAS configuration",
            f"Copy the configuration and API credentials from:\n{source}\n\n"
            f"To the shared SILAS data folder:\n{destination}\n\n"
            "Your original configuration will stay in place. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if approved != QMessageBox.StandardButton.Yes:
            return 2
        try:
            from .migration import import_legacy
            import_legacy(folder, data)
            copy_configuration(source, destination)
        except (OSError, sqlite3.Error):
            QMessageBox.critical(None, TITLE, "The configuration could not be copied. Check folder access and try again.")
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
