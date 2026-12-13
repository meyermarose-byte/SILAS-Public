"""Install and launch the extracted Windows bundle using private dependencies."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".silas-launcher"
ENV = DATA / "venv"
PYTHON = ENV / "Scripts" / "python.exe"
REQUIREMENTS = ROOT / "requirements.txt"
WHEELS = ROOT / "wheels"


@contextmanager
def setup_lock(folder=DATA):
    import msvcrt

    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "setup.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("SILAS is already open. Close the running window before switching releases.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def install_dependencies():
    stamp = ENV / "requirements.sha256"
    bundle = "\n".join(sorted(wheel.name for wheel in WHEELS.glob("*.whl"))).encode()
    digest = hashlib.sha256(REQUIREMENTS.read_bytes() + b"\0" + bundle).hexdigest()
    if PYTHON.is_file() and stamp.is_file() and stamp.read_text() == digest:
        return
    print("Preparing SILAS dependencies. The first launch can take a few minutes.", flush=True)
    if not PYTHON.is_file():
        subprocess.run([sys.executable, "-E", "-s", "-m", "venv", str(ENV)], check=True, cwd=ROOT)
    source = ["--no-index", "--find-links", str(WHEELS)] if WHEELS.is_dir() else []
    subprocess.run(
        [str(PYTHON), "-E", "-s", "-m", "pip", "--isolated", "install",
         "--disable-pip-version-check", "--only-binary=:all:", *source, "-r", str(REQUIREMENTS)],
        check=True, cwd=ROOT,
    )
    stamp.write_text(digest)


def main():
    if sys.platform != "win32":
        print("This launcher runs on Windows.", file=sys.stderr)
        return 1
    try:
        with setup_lock():
            install_dependencies()
        python = [str(PYTHON), "-E", "-s", "-m"]
        arguments = sys.argv[1:]
        if arguments == ["--check"]:
            return subprocess.call([*python, "unittest", "discover", "-s", "tests", "-q"], cwd=ROOT)
        data = Path(os.environ.get("SILAS_DATA_HOME") or Path(os.environ["LOCALAPPDATA"]) / "SILAS").resolve()
        with setup_lock(data):
            if arguments == ["--active", "--rollback"]:
                return subprocess.call([*python, "silas.windows_release", "--rollback"], cwd=ROOT)
            if arguments != ["--active"]:
                result = subprocess.call([*python, "silas.windows_setup"], cwd=ROOT)
                if result == 2:
                    return 0
                if result:
                    return result
                result = subprocess.call([*python, "silas.windows_release"], cwd=ROOT)
                if result:
                    return result
            return subprocess.call([*python, "silas"], cwd=ROOT)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"SILAS setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
