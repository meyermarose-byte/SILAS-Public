"""Private HTTPS transport for the shared SILAS assistant."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
from collections import deque
import os
import secrets
import socket
import sqlite3
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic
from uuid import UUID

from .command import command_text
from .mobile_tls import private_ip, tls_context
from .providers import ProviderError

API = "/api/v1/"
BUILD = "6.3.0"
PORT = 8443
COOKIE = "__Host-silas"
WEB = Path(__file__).with_name("mobile_web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/sw.js": ("sw.js", "text/javascript"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon.png": ("icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
}
def static_files():
    files = {path: ((WEB / filename).read_bytes(), kind) for path, (filename, kind) in STATIC.items()}
    script, kind = files["/sw.js"]
    version = sha256(b"".join(body for body, _ in files.values())).hexdigest()[:16]
    files["/sw.js"] = script.replace(b"__SHELL_VERSION__", version.encode()), kind
    return files


AUDIO_TYPES = {"audio/wav", "audio/mp4", "audio/webm"}
MAX_AUDIO = 8 * 1024 * 1024


def digest(token):
    return sha256(token.encode()).hexdigest()


def redact(text, protected):
    for value in protected:
        if value and value in text:
            text = text.replace(value, "[redacted]")
    return text


def conversation_id():
    # Negative IDs leave the existing positive desktop conversation counter alone.
    return -(secrets.randbits(62) + 1)


def audio_matches(kind, body):
    if kind == "audio/mp4":
        return body[4:8] == b"ftyp"
    if kind == "audio/webm":
        return body.startswith(b"\x1a\x45\xdf\xa3")
    return body.startswith(b"RIFF") and body[8:12] == b"WAVE"


@dataclass
class Turn:
    identifier: str
    cancel: Event = field(default_factory=Event)
    result: dict = field(default_factory=lambda: {"state": "processing"})
    audio: bytes = b""
    finished: bool = False
    finished_at: float = 0
    playback_acknowledged: bool = False


@dataclass
class Device:
    accepted_turns: deque = field(default_factory=lambda: deque(maxlen=128), init=False)
    assistant: object
    history: list = field(default_factory=list)
    turn: Turn | None = None


class Mobile:
    def __init__(self, assistant, folder, address, port=PORT):
        self.assistant = assistant
        settings = assistant.groq.settings
        self.protected = (settings.groq_key, settings.fish_key, settings.tavily_key, settings.reference_id)
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = folder / "devices.sqlite3"
        self.lock = Lock()
        self.pairing = None
        self.sessions = {}
        self.online = {}
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS devices (
                token TEXT PRIMARY KEY, label TEXT NOT NULL, conversation INTEGER NOT NULL)""")
        self.assets = static_files()
        self.address = address
        self.tls = tls_context(folder, address)
        self.certificate_renewal = monotonic() + 30 * 86400
        self.server = Server((address, port), self)
        self.origin = f"https://{address}:{self.server.server_port}"
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="silas-phone")
        self.thread = Thread(target=self.server.serve_forever, daemon=True, name="silas-https")
        self.thread.start()

    def connection(self):
        # Transactions are committed explicitly before the connection closes.
        return closing(sqlite3.connect(self.db))

    def renew_certificate(self):
        if monotonic() >= self.certificate_renewal:
            self.tls = tls_context(self.folder, self.address)
            self.certificate_renewal = monotonic() + 30 * 86400

    def invite(self):
        with self.lock:
            token = secrets.token_urlsafe(24)
            self.pairing = (digest(token), monotonic() + 300)
        return f"{self.origin}/#pair={token}"

    def pair(self, code, label):
        with self.lock, self.connection() as db:
            if not self.pairing or monotonic() >= self.pairing[1] or not secrets.compare_digest(
                    digest(code), self.pairing[0]):
                return None
            if db.execute("SELECT COUNT(*) FROM devices").fetchone()[0] >= 8:
                raise Problem(409, "Revoke an existing device in SILAS before pairing another.")
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO devices VALUES (?, ?, ?)", (digest(token), label, conversation_id()))
            db.commit()
            self.pairing = None
            return token

    def device(self, token):
        identifier = digest(token)
        with self.lock, self.connection() as db:
            row = db.execute("SELECT conversation FROM devices WHERE token=?", (identifier,)).fetchone()
            if row is None:
                raise Problem(401, "Pair this device in SILAS on Windows.")
            self.online[identifier] = monotonic()
            if identifier not in self.sessions:
                assistant = self.assistant.mobile_session(row[0])
                session = Device(assistant)
                for user, answer in assistant.recent_dialogue():
                    session.history += [{"role": "user", "content": user}, {"role": "assistant", "content": answer}]
                self.sessions[identifier] = session
            return identifier, self.sessions[identifier]

    def devices(self):
        with self.lock, self.connection() as db:
            return [(identifier, label, monotonic() - self.online.get(identifier, float("-inf")) < 35)
                    for identifier, label in db.execute("SELECT token, label FROM devices ORDER BY rowid")]

    def revoke(self, identifier):
        with self.lock, self.connection() as db:
            db.execute("DELETE FROM devices WHERE token=?", (identifier,))
            db.commit()
            session = self.sessions.pop(identifier, None)
            self.online.pop(identifier, None)
            if session and session.turn:
                session.turn.cancel.set()
                session.turn.audio = b""

    def reset(self, identifier, session):
        if session.turn and not session.turn.finished:
            raise Problem(409, "Wait for the current request to finish.")
        session.assistant.end_followup()
        with self.connection() as db:
            identifier_new = conversation_id()
            db.execute("UPDATE devices SET conversation=? WHERE token=?", (identifier_new, identifier))
            db.commit()
        session.assistant.conversation = identifier_new
        session.assistant.roku_action = None
        session.assistant.media.current = None
        session.history.clear()
        session.turn = None

    def submit(self, session, identifier, text, audio, kind, mute):
        if identifier in session.accepted_turns:
            if session.turn and session.turn.identifier == identifier:
                return
            raise Problem(409, "This request has already been submitted.")
        if session.turn and not session.turn.finished:
            raise Problem(409, "A request is already in progress.")
        turn = session.turn = Turn(identifier)
        session.accepted_turns.append(identifier)
        continue_pending = bool(session.assistant.pending and monotonic() < session.assistant.deadline)
        self.executor.submit(self.run, session, turn, text, audio, kind, mute, continue_pending)

    def run(self, session, turn, text, audio, kind, mute, continue_pending):
        assistant = session.assistant
        try:
            if turn.cancel.is_set():
                return
            if audio:
                text = assistant.groq.transcribe(audio, media_type=kind)
            if not text:
                raise ProviderError("No words recognised. Please try again.")
            with assistant.turn_lock:
                if turn.cancel.is_set():
                    return
                if continue_pending:
                    assistant.activate_followup()
                answer = assistant.reply(list(session.history), text, cancelled=turn.cancel)
            visible_text = redact(text, self.protected)
            visible_answer = redact(str(answer), self.protected)
            with self.lock:
                if turn.cancel.is_set():
                    return
                clean = command_text(text).casefold()
                memory = assistant.memory
                if not clean.startswith(("remember ", "recall", "review memory", "review history",
                                         "forget ", "delete ")) and not (
                        memory and (memory.private(text) or memory.private(answer))) and (
                        visible_text == text and visible_answer == str(answer)):
                    session.history = (session.history + [{"role": "user", "content": text},
                                                          {"role": "assistant", "content": answer}])[-20:]
                turn.result.update(text=visible_text, answer=visible_answer, followup=assistant.pending_seconds(),
                                   sources=[{"title": redact(item.title, self.protected), "url": item.url}
                                            for item in getattr(answer, "sources", ())
                                            if item.url == redact(item.url, self.protected)])
            if not mute:
                audio_reply = bytearray()
                speech = answer if visible_answer == str(answer) else visible_answer
                for chunk in assistant.fish.chunks(speech, "wav", cancelled=turn.cancel):
                    audio_reply.extend(chunk)
                    if len(audio_reply) > 16 * 1024 * 1024:
                        raise ProviderError("The voice reply is too long. Your answer is in the transcript.")
                with self.lock:
                    if not turn.cancel.is_set():
                        turn.audio = bytes(audio_reply)
        except ProviderError as exc:
            with self.lock:
                turn.result["error"] = str(exc)
        except Exception:
            with self.lock:
                turn.result["error"] = "SILAS could not finish this request."
        finally:
            with self.lock:
                if turn.cancel.is_set():
                    assistant.end_followup()
                    turn.result.update(state="cancelled", followup=False)
                else:
                    turn.result["state"] = "done"
                    assistant.activate_followup()
                turn.finished = True
                turn.finished_at = monotonic()

    def close(self):
        self.server.shutdown()
        with self.lock:
            for session in self.sessions.values():
                if session.turn:
                    session.turn.cancel.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.server.server_close()


class Problem(Exception):
    pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, mobile):
        self.mobile = mobile
        self.slots = BoundedSemaphore(16)
        super().__init__(address, Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            return False
        try:
            private_ip(address[0])
            return True
        except ValueError:
            # Permit loopback for local diagnostics in tests.
            if self.server_address[0] == address[0] == "127.0.0.1":
                return True
            self.slots.release()
            return False

    def process_request_thread(self, request, address):
        try:
            request.settimeout(8)
            with self.mobile.tls.wrap_socket(request, server_side=True) as secured:
                super().process_request_thread(secured, address)
        except OSError:
            pass
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, kind, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "microphone=(self)")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=315360000")
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, body, cookie=None):
        self.send(status, json.dumps(body).encode(), "application/json", cookie)

    def read(self, maximum):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise Problem(400, "Invalid request length.")
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            raise Problem(400, "Invalid request length.") from None
        if not 0 <= length <= maximum:
            raise Problem(413, "Request is too large.")
        data = self.rfile.read(length)
        if len(data) != length:
            raise Problem(400, "Incomplete request.")
        return data

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "Expected JSON.")
        data = json.loads(self.read(8192))
        if not isinstance(data, dict):
            raise Problem(400, "Expected a JSON object.")
        return data

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        try:
            self.route()
        except Problem as exc:
            self.json(exc.args[0], {"error": exc.args[1]})
        except (ValueError, TypeError, AttributeError):
            self.json(400, {"error": "Invalid request."})
        except (OSError, TimeoutError):
            pass
        except sqlite3.Error:
            self.json(503, {"error": "SILAS data is temporarily unavailable."})

    def route(self):
        mobile = self.server.mobile
        if self.headers.get_all("Host") != [mobile.origin.removeprefix("https://")]:
            raise Problem(421, "Use the SILAS address shown on Windows.")
        origins = self.headers.get_all("Origin", [])
        if origins != [mobile.origin] and (origins or self.command == "POST"):
            raise Problem(403, "Request origin rejected.")
        if self.command == "GET" and self.path in STATIC:
            body, kind = mobile.assets[self.path]
            return self.send(200, body, kind)
        if not self.path.startswith(API):
            raise Problem(404, "Unknown endpoint.")
        action = self.path[len(API):]
        if self.command == "POST" and action == "pair":
            data = self.read_json()
            code, label = data.get("code"), data.get("label", "iPhone")
            if not isinstance(code, str) or not isinstance(label, str) or len(code) != 32:
                raise Problem(400, "Invalid pairing link.")
            token = mobile.pair(code, label.strip()[:40] or "iPhone")
            if token is None:
                raise Problem(403, "Pairing link expired or already used. Generate a new link on Windows.")
            return self.json(200, {"paired": True}, token)
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        identifier, session = mobile.device(cookie[COOKIE].value if COOKIE in cookie else "")
        if self.command == "POST":
            # Read uploads outside the shared state lock.
            kind = self.headers.get_content_type()
            if action in ("audio-turn", "muted-audio-turn"):
                if kind not in AUDIO_TYPES:
                    raise Problem(415, "Unsupported recording format.")
                data = self.read(MAX_AUDIO)
                if not audio_matches(kind, data):
                    raise Problem(400, "Invalid or empty recording.")
            else:
                data = self.read_json()
            with mobile.lock:
                if mobile.sessions.get(identifier) is not session:
                    raise Problem(401, "This device was revoked.")
                if action == "text-turn":
                    text = data.get("text")
                    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                        raise Problem(400, "Enter a message up to 4,000 characters.")
                    turn_id = str(UUID(data.get("id", "")))
                    mobile.submit(session, turn_id, text.strip(), None, None, data.get("mute") is True)
                elif action in ("audio-turn", "muted-audio-turn"):
                    turn_id = str(UUID(self.headers.get("X-Silas-Turn", "")))
                    mobile.submit(session, turn_id, "", data, kind, action == "muted-audio-turn")
                elif action == "cancel":
                    if session.turn:
                        session.turn.cancel.set()
                        session.turn.audio = b""
                        session.turn.result.update(state="cancelled", followup=False)
                    if session.turn is None or session.turn.finished:
                        session.assistant.end_followup()
                elif action == "played":
                    turn = session.turn
                    if (turn and turn.identifier == data.get("id") and turn.finished and turn.audio
                            and not turn.playback_acknowledged and monotonic() - turn.finished_at < 300):
                        turn.playback_acknowledged = True
                        session.assistant.activate_followup()
                elif action == "new":
                    mobile.reset(identifier, session)
                else:
                    raise Problem(404, "Unknown endpoint.")
            return self.json(200, {"ok": True})
        with mobile.lock:
            if mobile.sessions.get(identifier) is not session:
                raise Problem(401, "This device was revoked.")
            if action == "status":
                payload = {"api": 1, "build": BUILD}
            elif action == "history":
                payload = {"history": [
                    {"role": message["role"], "content": redact(message["content"], mobile.protected),
                     "sources": [{"title": redact(source.title, mobile.protected), "url": source.url}
                                 for source in getattr(message["content"], "sources", ())
                                 if source.url == redact(source.url, mobile.protected)]}
                    for message in session.history]}
            elif action == "turn":
                payload = dict(session.turn.result, id=session.turn.identifier, audio=bool(session.turn.audio),
                               busy=not session.turn.finished) if session.turn else {"state": "idle"}
            elif action == "speech":
                body = session.turn.audio if session.turn else b""
                if not body:
                    raise Problem(404, "No speech is available.")
            else:
                raise Problem(404, "Unknown endpoint.")
        if action == "speech":
            return self.send(200, body, "audio/wav")
        return self.json(200, payload)
