"""Register the active release without moving the user's SILAS data directory."""
from pathlib import Path
import sys

from .config import ROOT, application_data
from .migration import preserve_audio, snapshot
from .mobile_tls import atomic


LAUNCHER = r'''@echo off
setlocal DisableDelayedExpansion
chcp 65001 > nul
set "SILAS_DATA_HOME=%~dp0."
set "SILAS_ACTIVE="
set /p SILAS_ACTIVE=<"%~dp0active-release.txt"
if not defined SILAS_ACTIVE goto failed
pushd "%SILAS_ACTIVE%" || goto failed
cmd.exe /d /s /c ""Launch SILAS.cmd" --active %*"
set "SILAS_RESULT=%ERRORLEVEL%"
popd
exit /b %SILAS_RESULT%
:failed
echo The active SILAS release folder could not be found.
echo Open Launch SILAS.cmd from an extracted SILAS release to repair it.
pause
exit /b 1
'''

ROLLBACK = r'''@echo off
setlocal
cmd.exe /d /s /c ""%~dp0Launch SILAS.cmd" --rollback"
if errorlevel 1 pause
'''


def activate(data, release):
    active = data / "active-release.txt"
    previous = data / "previous-release.txt"
    current = active.read_text(encoding="utf-8").strip() if active.is_file() else ""
    atomic(data / "Launch SILAS.cmd", LAUNCHER.replace("\n", "\r\n").encode("ascii"))
    atomic(data / "Roll back SILAS.cmd", ROLLBACK.replace("\n", "\r\n").encode("ascii"))
    if current != str(release):
        snapshot(data)
        preserve_audio(data)
        if current:
            atomic(previous, (current + "\n").encode())
        atomic(active, (str(release) + "\n").encode())


def rollback(data):
    previous = data / "previous-release.txt"
    if not previous.is_file():
        raise ValueError("No earlier Phase 6 release is registered. Launch your retained Phase 5 folder to roll back.")
    target = Path(previous.read_text(encoding="utf-8").strip())
    if not (target / "Launch SILAS.cmd").is_file():
        raise ValueError("The previous SILAS release folder is unavailable.")
    activate(data, target)


def main():
    data = application_data().resolve()
    data.mkdir(parents=True, exist_ok=True)
    try:
        if sys.argv[1:] == ["--rollback"]:
            rollback(data)
        else:
            from .config import Settings
            Settings.load()
            activate(data, ROOT)
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
