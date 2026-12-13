"""Authenticated loopback mailbox for the optional Chrome extension."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from threading import Condition, Thread
from time import monotonic, time

from .command import FollowupReply
from .music import HOME, SIGN_IN

PORT = 47753
SETUP = "Pair the SILAS Music extension in your regular Chrome profile, then try again."
ACTIONS = frozenset(("open", "explore", "default", "liked", "playlists", "playlist", "play",
                     "search", "first", "status", "pause", "resume", "next", "previous",
                     "volume", "shuffle", "repeat", "result"))


class MusicBridge:
    def __init__(self, data_dir, actions):
        self.path = data_dir / "music-extension-key.txt"
        self.actions = actions
        self.server = None
        self.condition = Condition()
        self.command = self.result = None
        self.claimed = False
        self.last_poll = 0

    def start(self):
        if self.server:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            try:
                descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "w", encoding="ascii") as file:
                    file.write(secrets.token_hex(32))
        token = self.path.read_text(encoding="ascii").strip()
        if len(token) != 64 or any(character not in "0123456789abcdef" for character in token):
            raise OSError("Invalid local pairing key")
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def setup(self):
                self.request.settimeout(2)
                super().setup()

            def do_POST(self):
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + token
                ):
                    self.send_error(403)
                    return
                if self.path == "/poll":
                    response = bridge.poll()
                elif self.path == "/result":
                    try:
                        size = int(self.headers.get("Content-Length", "0"))
                        if not 0 < size <= 8192:
                            raise ValueError
                        result = json.loads(self.rfile.read(size))
                        if not isinstance(result, dict):
                            raise ValueError
                    except (ValueError, UnicodeError, OSError):
                        self.send_error(400)
                        return
                    bridge.complete(result)
                    response = None
                else:
                    self.send_error(404)
                    return
                payload = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        Thread(target=self.server.serve_forever, daemon=True, name="silas-music-bridge").start()

    def poll(self):
        with self.condition:
            self.last_poll = monotonic()
            if self.command and not self.claimed:
                self.claimed = True
                return self.command

    def complete(self, result):
        with self.condition:
            if self.command and self.claimed and result.get("id") == self.command["id"]:
                self.result = result
                self.condition.notify_all()

    def execute(self, action, value):
        if action not in ACTIONS:
            return "That music action is unavailable."
        try:
            self.start()
            if action == "open" or monotonic() - self.last_poll > 4:
                self.actions.open_music_chrome(HOME)
                if action == "open":
                    return "YouTube Music sent to Chrome." if self.last_poll else SETUP
        except (OSError, ValueError, RuntimeError):
            return "I couldn’t open Chrome or start the local music connection."
        with self.condition:
            self.command = {"id": secrets.token_hex(16), "action": action, "value": value,
                            "expires": int((time() + 16) * 1000)}
            self.claimed = False
            self.result = None
            self.condition.wait_for(lambda: self.result is not None or self.command is None, timeout=16)
            result = self.result
            claimed = self.claimed
            self.command = self.result = None
        if not result:
            return SETUP if not claimed and monotonic() - self.last_poll > 4 else "Chrome didn’t confirm that music action."
        state = result.get("state")
        title = result.get("title")
        if state == "playing" and isinstance(title, str) and title.strip():
            return "YouTube Music is playing " + " ".join(title.split())[:150] + "."
        if state == "signin":
            return SIGN_IN.replace("in the SILAS browser window", "in Chrome")
        if state == "choose":
            return FollowupReply("Which artist, song, or playlist would you like?", ("music", ()))
        if state == "results":
            if result.get("count") == 1:
                return FollowupReply("Would you like the first search result?", ("music_result", (0,)))
            if result.get("count") == 2:
                return FollowupReply("Would you like the first or second result?", ("music_result", (0, 1)))
        message = {"search": "Search results are open in Chrome.", "playlists": "Your playlists are open in Chrome.",
                   "explore": "YouTube Music Explore is open.", "paused": "Paused.",
                   "volume": "Volume adjusted.", "shuffle": "Shuffle updated.", "repeat": "Repeat updated.",
                   "empty": "There’s no active track.", "unavailable": "I couldn’t find that item in YouTube Music."}
        return message.get(state, "Chrome didn’t confirm that music action.")

    def close(self):
        with self.condition:
            self.command = None
            self.condition.notify_all()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
