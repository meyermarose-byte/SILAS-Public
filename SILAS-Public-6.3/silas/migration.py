"""Copy legacy state without replacing active data, and snapshot before activation."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile

from dotenv import dotenv_values

FILES = (".env", "config-origin.txt", "silas_persona.md", "memory.sqlite3", "music-extension-key.txt",
         "music-profile", "roku-device.json")
AUDIO_KEYS = ("SILAS_WAKE_MODEL", "SILAS_WAKE_SOUND")
PROFILE_TEMP = ("Singleton*", "lockfile", "DevToolsActivePort")


def copy_state(source, destination, names=FILES):
    for name in names:
        original, copied = source / name, destination / name
        if not original.exists() or copied.exists():
            continue
        if original.is_dir():
            # Stage directory copies so an interrupted migration can be retried.
            with tempfile.TemporaryDirectory(dir=copied.parent) as staging:
                temporary = Path(staging) / "profile"
                shutil.copytree(original, temporary, ignore=shutil.ignore_patterns(*PROFILE_TEMP))
                if name == "mobile" and (original / "devices.sqlite3").is_file():
                    for suffix in ("", "-wal", "-shm", "-journal"):
                        (temporary / ("devices.sqlite3" + suffix)).unlink(missing_ok=True)
                    copy_state(original, temporary, ("devices.sqlite3",))
                temporary.rename(copied)
        elif original.suffix == ".sqlite3":
            with tempfile.TemporaryDirectory(dir=copied.parent) as staging:
                temporary = Path(staging) / name
                with closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as existing:
                    with closing(sqlite3.connect(temporary)) as backup:
                        existing.backup(backup)
                temporary.rename(copied)
        else:
            from .mobile_tls import atomic
            atomic(copied, original.read_bytes())


def configured_audio(data):
    settings = data / ".env"
    origin = data / "config-origin.txt"
    configured = origin.read_text(encoding="utf-8").strip() if origin.is_file() else ""
    base = Path(os.environ.get("SILAS_CONFIG_HOME") or configured or data)
    values = dotenv_values(settings, encoding="utf-8-sig") if settings.is_file() else {}
    for key in AUDIO_KEYS:
        value = os.getenv(key) or values.get(key)
        if value:
            yield key, (base / Path(value).expanduser()).resolve()


def preserve_audio(data):
    from .mobile_tls import atomic
    folder = data / "custom-audio"
    index = folder / "paths.json"
    recorded = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
    for key, path in configured_audio(data):
        if path.is_file():
            contents = path.read_bytes()
            name = key.lower() + "-" + hashlib.sha256(contents).hexdigest()[:16] + path.suffix
            folder.mkdir(exist_ok=True)
            atomic(folder / name, contents)
            recorded[str(path)] = name
    if recorded:
        atomic(index, json.dumps(recorded).encode())


def snapshot(data):
    parent = data / "backups"
    parent.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory(dir=parent) as staging:
        tree = Path(staging) / "data"
        tree.mkdir()
        copy_state(data, tree, (*FILES, "mobile", "custom-audio"))
        for key, path in configured_audio(data):
            if path.is_file():
                assets = tree / "custom-audio"
                assets.mkdir(exist_ok=True)
                shutil.copy2(path, assets / (key.lower() + path.suffix))
        destination = parent / (stamp + "-" + Path(staging).name)
        tree.rename(destination)
    return destination


def import_legacy(folder, data):
    # The selected release and its original settings stay intact. A local data
    # directory, if present, is copied before its configuration becomes active.
    values = dotenv_values(folder / ".env", encoding="utf-8-sig")
    configured = values.get("SILAS_DATA_HOME")
    candidates = [folder / ".silas-data", folder / "data", folder]
    if configured:
        candidates.insert(0, folder / Path(configured).expanduser())
    for source in candidates:
        if source.is_dir() and source.resolve() != data.resolve():
            copy_state(source, data, tuple(name for name in FILES if name not in (".env", "config-origin.txt")))
    from .mobile_tls import atomic
    if not (data / "config-origin.txt").exists():
        atomic(data / "config-origin.txt", str(folder).encode())
