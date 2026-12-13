"""Explicit transcript commands for one configured Roku ECP endpoint."""
from ipaddress import IPv4Address, IPv4Network
from datetime import datetime, timezone
from difflib import SequenceMatcher
from contextvars import ContextVar
import json
import socket
from threading import RLock
from time import monotonic, sleep
import unicodedata
from urllib.parse import quote, urlsplit
import re
from xml.etree import ElementTree

import httpx

from .command import FollowupReply
from .diagnostics import event


TURN_CANCEL = ContextVar("roku_turn_cancel", default=None)

TV = r'(?:(?:the|my) )?(?:tcl )?(?:roku(?: tv| television)?|tv|television)'
ON_TV = rf'(?:on {TV})'
DIRECTIONS = {'up': 'Up', 'down': 'Down', 'left': 'Left', 'right': 'Right'}
KEY_COMMANDS = {
    'PowerOn': rf'(?:turn (?:on {TV}|{TV} on)|power on {TV})',
    'PowerOff': rf'(?:turn (?:off {TV}|{TV} off)|power off {TV})',
    'Home': rf'(?:go to (?:the )?roku home(?: screen)?|(?:go to (?:the )?home(?: screen)?|press (?:the )?home(?: button)?) {ON_TV})',
    'VolumeUp': rf'(?:turn up|raise|increase) (?:the )?volume(?: {ON_TV})?|turn (?:the )?volume up(?: {ON_TV})?|turn {TV} up',
    'VolumeDown': rf'(?:turn down|lower|decrease) (?:the )?volume(?: {ON_TV})?|turn (?:the )?volume down(?: {ON_TV})?|turn {TV} down',
    'VolumeMute': rf'mute (?:{TV}|(?:the )?volume {ON_TV})',
    'Back': rf'(?:press (?:the )?back button(?: {ON_TV})?|(?:go|press) back {ON_TV})',
    'Select': rf'(?:press (?:the )?(?:ok|select)(?: button)?|select) {ON_TV}',
    **{key: rf'(?:go|move|press) {direction} {ON_TV}'
       for direction, key in DIRECTIONS.items()},
}
# These are relative keypresses, available on the same ECP route as mute.
VOLUME_TARGET = rf"(?:the )?(?:volume(?: {ON_TV})?|{TV}(?:'s)? volume)"
KEY_COMMANDS["VolumeUp"] += rf"|(?:turn|put) {VOLUME_TARGET} (?:up|higher)|(?:turn up|raise|increase|boost) {VOLUME_TARGET}|(?:make|set) {TV} (?:a little |a bit )?louder|volume up(?: {ON_TV})?"
KEY_COMMANDS["VolumeDown"] += rf"|(?:turn|put) {VOLUME_TARGET} (?:down|lower)|(?:turn down|lower|decrease|reduce) {VOLUME_TARGET}|(?:make|set) {TV} (?:a little |a bit )?quieter|volume down(?: {ON_TV})?"
KEY_COMMANDS.update({
    "Play": rf"(?:play|pause|resume|play or pause) {ON_TV}",
    "Fwd": rf"(?:fast forward|skip forward) {ON_TV}",
    "Rev": rf"(?:rewind|skip back) {ON_TV}",
    "InstantReplay": rf"(?:instant replay|replay) {ON_TV}",
})
INPUTS = {f"hdmi {n}": f"InputHDMI{n}" for n in range(1, 5)}
INPUTS.update({"antenna": "InputTuner", "av 1": "InputAV1"})
HDMI_KEYS = tuple(key for key in INPUTS.values() if key.startswith("InputHDMI"))
INPUT_NAMES = {key: name.upper() if name.startswith("hdmi") else name for name, key in INPUTS.items()}
PORT_WORDS = {"one": "1", "two": "2", "to": "2", "too": "2", "three": "3", "four": "4"}
INPUT_TARGET = re.compile(
    rf"(?:(?:switch|change|set|put) (?:{TV}(?:'s)? )?(?:the )?(?:input )?to |"
    rf"(?:select|use) )?(?:the )?(.+?)(?: input)?(?: {ON_TV})?", re.I)
REJECTED_KEYS = (400, 404, 405, 501)
PS5 = re.compile(r"(?:play *station|ps) *(?:5|five)", re.I)
PLAYSTATION = re.compile(r"play *station", re.I)

NUMBERS = {word: index for index, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {word: index * 10 for index, word in enumerate(
    "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()) if index >= 2}
UNITS = "|".join(word for word, value in NUMBERS.items() if 0 < value < 10)
NUMBER = (rf"(?:[0-9]{{1,3}}|(?:{'|'.join(TENS)})(?:[- ](?:{UNITS}))?|"
          rf"one hundred|hundred|{'|'.join(NUMBERS)}|once|twice)")
KEYS = frozenset(KEY_COMMANDS) | frozenset(INPUTS.values()) | {
    "Info", "Backspace", "Enter", "FindRemote", "ChannelUp", "ChannelDown",
}
APP_ALIASES = (
    ("netflix",), ("youtube", "you tube"), ("prime video", "amazon prime", "amazon prime video"),
    ("disney plus", "disney"), ("hulu",), ("hbo", "hbo max", "max"), ("peacock", "peacock tv"),
    ("paramount plus",), ("apple tv", "apple tv plus"), ("spotify",), ("the roku channel", "roku channel"),
    ("plex",), ("tubi",), ("pluto tv", "pluto"),
)
QUERIES = frozenset(("device-info", "apps", "active-app", "audio-device", "media-player",
                     "tv-channels", "tv-active-channel"))


def number(text):
    if not text:
        return None
    if text.isascii() and text.isdecimal():
        return int(text)
    if text in NUMBERS:
        return NUMBERS[text]
    if text in ("once", "twice"):
        return 1 if text == "once" else 2
    first, _, second = text.replace("-", " ").partition(" ")
    if first in TENS and (not second or 0 < NUMBERS.get(second, 0) < 10):
        return TENS[first] + NUMBERS.get(second, 0)
    return 100 if text in ("hundred", "one hundred") else None


def app_name(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("+", " plus ")
    return " ".join(re.findall(r"[^\W_]+", value))


def app_candidates(value, catalog):
    wanted = app_name(value)
    exact = [item for item in catalog if app_name(item[1]) == wanted]
    if exact:
        return exact
    synonyms = next((group for group in APP_ALIASES if wanted in group), ())
    alias = [item for item in catalog if app_name(item[1]) in synonyms]
    if alias:
        return alias
    if len(wanted) < 4:
        return []
    ranked = sorted(((SequenceMatcher(None, wanted, app_name(label)).ratio(), identifier, label)
                     for identifier, label in catalog), key=lambda item: (-item[0], item[2].casefold()))
    if not ranked or ranked[0][0] < .78:
        return []
    return [(identifier, label) for score, identifier, label in ranked
            if score >= max(.78, ranked[0][0] - .08)][:5]


def expanded_command(text):
    clean = text.casefold().replace("’", "'")
    # Recognize a return destination separately from the user's choice of verb.
    home = re.fullmatch(
        rf"(?:put {TV} on|take me (?:back )?to|return (?:me )?to|go (?:back )?to|show me) "
        rf"(?:the )?(?:(?:roku|tv|television) )?(?:home(?:[ -]?screen)?|roku menu)", clean)
    exit_app = re.fullmatch(
        r"(?:get (?:me|us) (?:out of (?:this|the) app|off (?:the )?(?:playstation|ps ?5) input)|"
        r"take (?:me|us) (?:out of (?:this|the) app|off (?:the )?(?:playstation|ps ?5) input))", clean)
    if home or exit_app:
        return "Home", None
    if re.fullmatch(r"(?:go home|return to (?:the )?(?:roku )?home(?: screen)?|exit (?:this app|netflix)|switch back to (?:the )?roku|go back to (?:the )?(?:tv|television))", clean):
        return "Home", None
    if re.fullmatch(rf"(?:wake(?: up)? {TV}|switch {TV} on)", clean):
        return "PowerOn", None
    if re.fullmatch(rf"(?:switch {TV} off|shut {TV} down)", clean):
        return "PowerOff", None
    if re.fullmatch(r"(?:put (?:the )?(?:playstation|ps5) on|let me play playstation)", clean):
        return "playstation", None
    if re.fullmatch(r"(?:switch to |go to |watch )live tv", clean):
        return "InputTuner", None
    if clean in ("open options", "press the star button", "press star", "press info"):
        return "Info", None
    if clean in ("select that", "press ok", "press select", "select highlighted item"):
        return "Select", None
    if clean in ("delete the last character", "press backspace", "press enter"):
        return ("Enter" if clean == "press enter" else "Backspace"), None
    if clean in ("next channel", "previous channel", "channel up", "channel down"):
        return ("ChannelUp" if clean in ("next channel", "channel up") else "ChannelDown"), None
    if re.fullmatch(r"find (?:my |the )?(?:roku )?remote", clean):
        return "FindRemote", None
    match = re.fullmatch(rf"(?:go back|(?:move|scroll) (up|down|left|right)|press (up|down|left|right))(?: ({NUMBER})(?: times?)?)?", clean)
    if match:
        count = number(match[3])
        if not match[3] or count is not None:
            return DIRECTIONS.get(match[1] or match[2], "Back"), count
    if re.fullmatch(r"(?:fast[- ]forward|rewind|replay that|go back a few seconds|instant replay)", clean):
        return {"rewind": "Rev", "replay that": "InstantReplay",
                "instant replay": "InstantReplay", "go back a few seconds": "InstantReplay"}.get(clean, "Fwd"), None
    if re.fullmatch(rf"(?:press (?:the )?)?play[/ -]pause(?: button)?(?: {ON_TV})?", clean):
        return "Play", None
    if re.fullmatch(rf"pause(?: {ON_TV}| {TV}| (?:the )?(?:movie|show|video|playback))?", clean):
        return "playback", "pause"
    if re.fullmatch(rf"(?:keep playing|resume(?: {ON_TV}| (?:the )?(?:movie|show|video|playback))?)", clean):
        return "playback", "resume"
    if clean in ("toggle mute", "toggle tv mute"):
        return "VolumeMute", None
    if re.fullmatch(rf"(?:un)?mute(?: {TV}| (?:the )?volume(?: {ON_TV})?)?", clean):
        return "mute", not clean.startswith("un")
    match = re.fullmatch(rf"set {VOLUME_TARGET} to ({NUMBER})(?:%| percent)?", clean)
    if match and number(match[1]) is not None:
        return "volume", number(match[1])
    match = re.fullmatch(rf"(?:turn (?:{TV}|{VOLUME_TARGET}|it) (up|down)|"
                         rf"(increase|decrease|raise|lower) {VOLUME_TARGET}|"
                         r"(?:make (?:it |the tv )?)?(louder|quieter)|too (loud|quiet))"
                         rf"(?: (?:by )?(a little|a bit|a lot|{NUMBER})(?: (?:steps?|notches?|times?))?)?", clean)
    if match:
        direction = match[1] or match[2] or match[3] or match[4]
        size = match[5]
        count = {"a little": "small", "a bit": "small", "a lot": "large"}.get(size, number(size))
        if size is None or count is not None:
            return ("VolumeUp" if direction in ("up", "increase", "raise", "louder", "quiet") else "VolumeDown"), count
    match = re.fullmatch(rf"turn (up|down) {VOLUME_TARGET}(?: (?:by )?({NUMBER})(?: (?:steps?|notches?|times?))?)?", clean)
    if match:
        return ("VolumeUp" if match[1] == "up" else "VolumeDown"), number(match[2])
    if clean in ("a little louder", "a little quieter"):
        return ("VolumeUp" if clean.endswith("louder") else "VolumeDown"), "small"
    for pattern, endpoint in (
        (rf"is {TV} (?:on|off)|why can(?:not|’t|'t) you reach {TV}|(?:what is|show) (?:the )?(?:roku |tv )?(?:model|firmware|capabilities)", "device-info"),
        (rf"(?:what(?: is|'s) {TV}(?:'s)? volume|how loud is {TV}|is {TV} muted)", "audio-device"),
        (rf"what (?:apps|streaming apps) (?:do i have|are installed(?: on (?:my )?(?:tv|television)| {ON_TV})?)", "apps"),
        (rf"(?:what (?:app is (?:currently )?open|input is {TV} on)|is (?:the )?(?:playstation|ps5) input selected)", "active-app"),
        (r"what(?: is|'s) playing(?: right now)?|is (?:the )?(?:movie|show|video|playback) paused", "media-player"),
        (r"(?:list |what are the )(?:available |roku |tv )?channels", "tv-channels"),
        (r"what channel (?:is (?:the )?(?:tv|television) on|am i watching)", "tv-active-channel"),
    ):
        if re.fullmatch(pattern, clean):
            return "query", endpoint
    match = re.fullmatch(rf"(?:type|enter) (.+?)(?: into {TV}| {ON_TV})", text, re.I)
    if match:
        return "text", match[1].strip('"“”')
    match = re.fullmatch(rf"(?:open |launch |take me to |switch to |put (?:on )?)(.+?)(?: on| {ON_TV})?", text, re.I)
    if match:
        label = match[1]
        if re.search(rf" {ON_TV}$", text, re.I) or any(app_name(label) in group for group in APP_ALIASES):
            return "launch", label
    return None


class RokuObserved(str):
    """An answer backed by a successful Roku state read."""


class RokuAccepted(str):
    def __new__(cls, text, action, spoken=None):
        reply = super().__new__(cls, text)
        reply.action = action
        reply.spoken = spoken
        return reply


def input_name(text):
    return re.sub(r"[\s-]+", " ", text.casefold()).strip()


def input_key(text, *, contextual=False):
    text = input_name(text)
    text = re.sub(r"^h\.\s*d\.\s*m\.\s*i\.?\s*", "hdmi ", text)
    match = re.fullmatch(r"h *d *m *i *(?:port |input |number )?(\d+|one|two|to|too|three|four)", text)
    if match:
        return INPUTS.get("hdmi " + PORT_WORDS.get(match[1], match[1]))
    if contextual:
        match = re.fullmatch(r"(?:port |input |number )?([1-4]|one|two|three|four)", text)
        if match:
            return INPUTS.get("hdmi " + PORT_WORDS.get(match[1], match[1]))
    return {"av": "InputAV1", "av1": "InputAV1", "tuner": "InputTuner"}.get(text, INPUTS.get(text))
KEY_PATTERNS = {key: re.compile(pattern, re.IGNORECASE) for key, pattern in KEY_COMMANDS.items()}
LAUNCH_PATTERN = re.compile(rf"(?:open|launch|start) ([\w][\w '&+:.\-]{{0,79}}?) {ON_TV}", re.IGNORECASE)
LOCAL_NETWORKS = tuple(IPv4Network(block) for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
APP_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


def parse_roku_command(transcript, aliases=None):
    text = re.sub(r"^(?:actually[, ]+|now +)", "", transcript.strip(), flags=re.I)
    text = re.sub(r" +instead[.!?]?$", "", text, flags=re.I)
    whole = single_command(text, aliases)
    if whole and whole[0] in ("text", "launch"):
        # Explicit keyboard text is opaque. A launch name may contain "and".
        if whole[0] == "text" or not re.search(r"\b(?:and (?:then )?|then )(?:open|launch|switch|turn|go|pause|resume|move)\b", text, re.I):
            return whole
    pieces = re.split(r"\s*(?:,?\s+and(?: then)?\s+|,\s*then\s+|\s+then\s+)", text, flags=re.I)
    if 2 <= len(pieces) <= 5:
        parsed = tuple(single_command(piece, aliases) for piece in pieces)
        if all(parsed) and all(command[0] not in ("query", "routine", "choose_input", "text") for command in parsed):
            return "sequence", parsed
        if any(parsed):
            return "unresolved_sequence", None
    return whole


def single_command(transcript, aliases=None):
    """Accept a whole command, never a mention in history or model output."""
    text = ' '.join(transcript.split()).rstrip('.!?').rstrip()
    text = re.sub(r'^(?:(?:hey )?silas(?:,\s*|\s+))', '', text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:(?:could|can|would|will) you (?:please )?|please |i(?:['’]d| would) like you to |i want you to )", '', text,
                  flags=re.IGNORECASE)
    text = re.sub(r',? please$', '', text, flags=re.IGNORECASE)
    # Preserve explicit input and named routines before considering app names.
    expanded = expanded_command(text)
    if expanded and expanded[0] != "launch":
        return expanded
    for key, pattern in KEY_PATTERNS.items():
        if pattern.fullmatch(text):
            return key, None
    if re.fullmatch(rf"(?:switch|change|select) (?:{TV}(?:'s)? input|(?:the )?input(?: {ON_TV})?)", text, re.I):
        return "choose_input", None
    target = INPUT_TARGET.fullmatch(text)
    if target:
        label = input_name(target[1])
        key = input_key(label) or (aliases or {}).get(label)
        if key:
            return key, None
        if PS5.fullmatch(label):
            return INPUTS["hdmi 2"], None
        if PLAYSTATION.fullmatch(label) and text.casefold() != "playstation input":
            return "playstation", None
    match = re.fullmatch(r"(?:run |start |switch to )?([\w -]{1,40}) (?:mode|input|routine)", text, re.I)
    if match and (match[1].lower() in ("gaming", "playstation") or text.lower().endswith(" routine")):
        return "routine", match[1].lower()
    queries = {
        "tv status": "device-info", "roku status": "device-info", "is the tv on": "device-info",
        "what apps are installed on the tv": "apps", "list roku apps": "apps",
        "what is on the tv": "active-app", "active roku app": "active-app", "current tv input": "active-app",
    }
    if text.casefold() in queries:
        return "query", queries[text.casefold()]
    match = LAUNCH_PATTERN.fullmatch(text)
    if match:
        return 'launch', match[1]
    return expanded


class RokuControl:
    def __init__(self, ip, address, routines="", diagnostics=False, input_aliases="", *, data_dir=None, device_name="", device_aliases="", app_aliases="", volume_steps=(3, 1, 5)):
        self.ip = ip
        self.user_address = address
        self.routines = routines
        self.diagnostics = diagnostics
        self.aliases = {}
        self.lock = RLock()
        self.device_name = device_name
        self.device_aliases = tuple(alias.strip() for alias in device_aliases.split(",") if alias.strip())
        self.app_aliases = {}
        try:
            configured_apps = json.loads(app_aliases or "{}")
            self.app_aliases = {app_name(k): v for k, v in configured_apps.items()
                                if isinstance(v, str) and app_name(k) and app_name(v)}
        except (ValueError, AttributeError):
            pass
        self.configured_ip = ip
        self.config = data_dir / "roku-device.json" if data_dir else None
        self.identity = ""
        self.catalog = []
        self.catalog_at = 0.0
        self.media_adapters = {}
        self.last_success = ""
        self.last_command = ""
        self.last_http = ""
        self.last_exchange = []
        self.info = {}
        self.mutation_attempted = False
        self.identity_checked_at = 0.0
        self.deadline = 0.0
        self.capabilities = {}
        self.steps = dict(zip((None, "small", "large"), volume_steps))
        if self.config and self.config.is_file():
            try:
                saved = json.loads(self.config.read_text(encoding="utf-8"))
                if saved["configured_ip"] == ip and local_address(saved["ip"]):
                    self.ip, self.identity = saved["ip"], saved["identity"]
                    self.device_name = saved.get("name") or self.device_name
            except (OSError, ValueError, KeyError, TypeError):
                pass
        try:
            configured = json.loads(input_aliases or "{}")
            if not isinstance(configured, dict):
                raise ValueError
            for label, target in configured.items():
                key = input_key(str(target), contextual=True)
                name = input_name(label)
                if key and re.fullmatch(r"[\w ]{1,60}", name) and not input_key(name, contextual=True):
                    self.aliases[name] = key
                else:
                    event("roku_configuration", "Ignored an invalid input alias", diagnostics)
        except (ValueError, TypeError):
            event("roku_configuration", "SILAS_ROKU_INPUT_ALIASES must be a JSON object", diagnostics)

    def parse(self, transcript):
        for alias in sorted(self.device_aliases, key=len, reverse=True):
            transcript = re.sub(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", "TV", transcript, flags=re.I)
        command = parse_roku_command(transcript, self.aliases)
        if command is not None:
            return command
        target = re.fullmatch(r"(?:open|launch|switch to|take me to) (.+?)[.!?]*", transcript, re.I)
        if target and (app_name(target[1]) in self.app_aliases
                       or any(app_name(label) == app_name(target[1]) for _, label in self.catalog)):
            return "launch", target[1]
        return None

    @staticmethod
    def input_catalog(content):
        root = ElementTree.fromstring(content)
        for app in root.findall("app"):
            identifier = app.get("id", "")
            match = re.fullmatch(r"tvinput\.(hdmi[1-4]|tuner|dtv|av1)", identifier, re.I)
            if match:
                value = match[1].lower()
                key = "InputTuner" if value == "dtv" else input_key(value)
                yield key, identifier, (app.text or INPUT_NAMES[key]).strip()[:60]

    def trace(self, response):
        self.last_http = f"{response.request.method} HTTP {response.status_code}"
        if response.is_success:
            self.last_success = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        # A Roku body may contain serials, addresses or user-assigned names.
        if not self.diagnostics:
            return
        summary = f"{response.request.method} HTTP {response.status_code} {response.reason_phrase}, {len(response.content)} bytes"
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError:
            pass
        else:
            safe_fields = ("power-mode", "supports-ecp", "supports-tv-power-control", "supports-audio-volume-control")
            for tag in safe_fields:
                value = root.findtext(tag, "")
                if re.fullmatch(r"[A-Za-z01_-]{1,30}", value):
                    summary += f", {tag}={value}"
        event("roku_response", summary, True)

    def advertised_inputs(self):
        with self.lock:
            return self._advertised_inputs()

    def _advertised_inputs(self):
        try:
            address = IPv4Address(self.ip)
            if not any(address in network for network in LOCAL_NETWORKS):
                return []
            with httpx.Client(base_url=f"http://{address}:8060", timeout=2.0,
                              trust_env=False, follow_redirects=False) as client:
                response = client.get("/query/apps")
                self.trace(response)
                response.raise_for_status()
            return [(key, label) for key, _, label in self.input_catalog(response.content)]
        except (ValueError, httpx.HTTPError, ElementTree.ParseError):
            return []

    def input_question(self):
        choices = self.advertised_inputs()
        labels = tuple(label for _, label in choices)
        question = "Which input would you like"
        return FollowupReply(question + (" — " + ", ".join(labels) if labels else "") + "?",
                             ("roku_input", choices))

    def playstation(self):
        try:
            if "playstation" in json.loads(self.routines or "{}"):
                return self.routine("playstation")
        except (TypeError, ValueError):
            pass
        return self.execute(INPUTS["hdmi 2"])

    def routine(self, name):
        try:
            actions = json.loads(self.routines or "{}")[name]
            if not isinstance(actions, list) or not 1 <= len(actions) <= 8:
                raise ValueError
            parsed = [self.parse(step) for step in actions]
            if any(step is None or step[0] in ("routine", "query", "choose_input", "playstation") for step in parsed):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            return f"Configure the {name} routine with supported Roku commands in SILAS_ROKU_ROUTINES."
        for index, step in enumerate(parsed, 1):
            outcome = self.execute(*step)
            if not isinstance(outcome, RokuAccepted):
                return f"Routine stopped at step {index} of {len(parsed)}. {outcome}"
        return RokuAccepted(f"Roku accepted all {len(parsed)} routine requests. I can’t verify the television’s response.",
                            "routine")

    def client(self, address=None):
        address = local_address(address or self.ip)
        if not address:
            raise RokuFailure("SILAS_ROKU_IP must be a private IPv4 address.")
        return httpx.Client(base_url=f"http://{address}:8060", timeout=2.0,
                            trust_env=False, follow_redirects=False)

    @staticmethod
    def check_cancelled():
        cancel = TURN_CANCEL.get()
        if cancel is not None and cancel.is_set():
            raise RokuFailure("Roku operation cancelled.")

    def request(self, client, method, path):
        self.check_cancelled()
        if self.deadline and monotonic() >= self.deadline:
            raise RokuFailure("The Roku request ran out of time. Check the television before trying again.")
        if method == "POST":
            self.mutation_attempted = True
        endpoint = str(client.base_url).rstrip("/") + path.partition("?")[0]
        if "/keypress/Lit_" in endpoint:
            endpoint = endpoint.partition("/keypress/Lit_")[0] + "/keypress/Lit_[character]"
        started = monotonic()
        status = "no HTTP response"
        try:
            response = client.request(method, path)
            status = str(response.status_code)
        finally:
            self.last_exchange.append((method, endpoint, status, round((monotonic() - started) * 1000)))
        self.trace(response)
        response.raise_for_status()
        return response

    def xml(self, client, endpoint):
        response = self.request(client, "GET", "/query/" + endpoint)
        root = ElementTree.fromstring(response.content)
        roots = {"media-player": ("player",), "tv-active-channel": ("tv-active-channel", "tv-channel")}
        if root.tag not in roots.get(endpoint, (endpoint,)):
            raise RokuFailure("Roku returned an unreadable status response.")
        self.capabilities[endpoint] = "available"
        return root

    def optional_xml(self, client, endpoint):
        try:
            return self.xml(client, endpoint)
        except httpx.HTTPStatusError as exc:
            self.capabilities[endpoint] = f"HTTP {exc.response.status_code}"
        except (ElementTree.ParseError, httpx.RequestError, RokuFailure):
            self.capabilities[endpoint] = "unavailable"
        return None

    def device_info(self, client, *, remember=True):
        root = self.xml(client, "device-info")
        identity = root.findtext("serial-number") or root.findtext("device-id") or ""
        if remember:
            if self.identity and identity != self.identity:
                raise RokuFailure("This address answers as a different Roku. Use Roku settings to rediscover your television.")
            self.info = {field: root.findtext(field, "")[:100] for field in (
                "friendly-device-name", "model-name", "model-number", "software-version", "software-build",
                "power-mode", "is-tv", "supports-find-remote", "supports-ecp",
                "supports-tv-power-control", "supports-audio-volume-control")}
            self.identity_checked_at = monotonic()
            if identity and identity != self.identity:
                self.identity = identity
                self.save_device()
        return root, identity

    def save_device(self):
        if self.config:
            from .mobile_tls import atomic
            self.config.parent.mkdir(parents=True, exist_ok=True)
            atomic(self.config, json.dumps({"configured_ip": self.configured_ip, "ip": self.ip,
                                            "identity": self.identity, "name": self.device_name}).encode())

    def rediscover(self):
        with self.lock:
            self.deadline = monotonic() + 10
            try:
                return self._rediscover()
            finally:
                self.deadline = 0

    def _rediscover(self):
        # An address change may only be adopted after matching the enrolled TV.
        if not self.identity and not self.device_name:
            return False
        for address in discover_addresses():
            try:
                with self.client(address) as client:
                    root, identity = self.device_info(client, remember=False)
                    label = root.findtext("friendly-device-name", "")
                    if not identity or (identity != self.identity if self.identity else
                                        app_name(label) != app_name(self.device_name)):
                        continue
                    self.ip, self.identity = address, identity
                    self.device_info(client)
                    self.catalog_at = 0.0
                    self.save_device()
                    return True
            except (httpx.HTTPError, ElementTree.ParseError, RokuFailure):
                continue
        return False

    def refresh_apps(self, client):
        root = self.xml(client, "apps")
        self.catalog = [(item.get("id"), item.text.strip()[:100]) for item in root.findall("app")
                        if item.text and item.text.strip() and APP_ID.fullmatch(item.get("id", ""))]
        self.catalog_at = monotonic()
        return self.catalog

    def launch(self, client, name):
        fresh = not self.catalog_at or monotonic() - self.catalog_at > 180
        catalog = self.refresh_apps(client) if fresh else self.catalog
        wanted = self.app_aliases.get(app_name(name), name)
        matches = app_candidates(wanted, catalog)
        if not fresh and not matches:
            matches = app_candidates(wanted, self.refresh_apps(client))
        if not matches:
            raise RokuFailure(f"I couldn’t find an installed Roku app named {name}.")
        if len(matches) > 1:
            labels = tuple(label for _, label in matches)
            return FollowupReply("Which Roku app would you like? " + ", ".join(labels) + "?",
                                 ("roku_app", labels))
        identifier, label = matches[0]
        self.request(client, "POST", "/launch/" + identifier)
        for attempt in range(3):
            if attempt:
                sleep(.35)
            active = self.optional_xml(client, "active-app")
            if active is None:
                break
            app = active.find("app")
            if app is not None and app.get("id") == identifier:
                return RokuAccepted(f"{label} is open on Roku.", "launch", f"{label} is open.")
        return RokuAccepted(f"Roku accepted the request to open {label}. I couldn’t verify it opened.",
                            "launch", f"{label} requested.")

    def audio(self, client):
        root = self.optional_xml(client, "audio-device")
        if root is None:
            return None, None
        raw = root.findtext("global/volume", "")
        volume = int(raw) if re.fullmatch(r"[0-9]{1,3}", raw) and int(raw) <= 100 else None
        muted = truth(root.findtext("global/muted"))
        return volume, muted

    def playback_state(self, client, *, details=False):
        root = self.optional_xml(client, "media-player")
        if root is None:
            return ("", "", "") if details else ("", "")
        plug = root.find("plugin")
        label = plug.get("name", "") if plug is not None else ""
        state = root.get("state", "").casefold()
        if not details:
            return state, label[:100]
        timing = []
        for key in ("position", "duration"):
            reported = re.fullmatch(r"([0-9]{1,12}) ms", root.findtext(key, ""))
            if reported:
                seconds = int(reported[1]) // 1000
                timing.append(f"{key} {seconds // 60}:{seconds % 60:02}")
        return state, label[:100], ", ".join(timing)

    def query(self, client, endpoint):
        if endpoint == "device-info":
            root, _ = self.device_info(client)
            mode = root.findtext("power-mode", "unreported")
            model = root.findtext("model-name", "Roku")
            version = root.findtext("software-version", "unreported")
            capabilities = ", ".join(f"{key.removeprefix('supports-')} {value}" for key, value
                                     in self.info.items() if key.startswith("supports-") and truth(value) is not None)
            return RokuObserved(f"{model} is reachable. Power mode: {mode}. Roku OS: {version}." + (
                f" Device reports {capabilities}." if capabilities else ""))
        if endpoint == "audio-device":
            volume, muted = self.audio(client)
            parts = [f"Roku reports volume {volume}."] if volume is not None else []
            if muted is not None:
                parts.append("Roku reports audio muted." if muted else "Roku reports audio unmuted.")
            return RokuObserved(" ".join(parts)) if parts else "This Roku isn’t reporting volume or mute state. Relative volume keys may still work."
        if endpoint == "media-player":
            state, app, timing = self.playback_state(client, details=True)
            return RokuObserved(f"Roku reports {state}" + (f" in {app}" if app else "") + (f", {timing}." if timing else ".")) if state in (
                "play", "playing", "pause", "paused", "close", "buffer", "buffering") else (
                "The current app isn’t reporting playback state or content.")
        if endpoint == "apps":
            catalog = self.refresh_apps(client)
            return RokuObserved("Installed Roku apps: " + ", ".join(label for _, label in catalog)) if catalog else RokuObserved("No apps reported.")
        root = self.xml(client, endpoint)
        if endpoint == "active-app":
            app = root.find("app")
            active = root.findtext("app") or root.findtext("screensaver")
            if app is not None:
                mapping = {"tvinput." + key: name for key, name in (
                    ("hdmi1", "HDMI 1"), ("hdmi2", "HDMI 2"), ("hdmi3", "HDMI 3"), ("hdmi4", "HDMI 4"),
                    ("av1", "AV 1"), ("dtv", "Live TV"), ("tuner", "Live TV"))}
                selected = mapping.get(app.get("id", ""))
                if selected:
                    active = f"{selected} ({active})" if active and active != selected else selected
            return RokuObserved(f"Roku reports {active} as active.") if active else "Roku returned no active app or input."
        channels = root.findall(".//channel")
        if endpoint == "tv-active-channel" and not channels:
            channels = [root]
        labels = [" ".join(filter(None, (node.findtext("number"), node.findtext("name"))))
                  for node in channels[:25]]
        return RokuObserved("Roku reports: " + ", ".join(filter(None, labels))) if any(labels) else "Roku returned no channel information."

    def press(self, client, key, count=1):
        for index in range(count):
            if index:
                sleep(.22 if key in ("VolumeUp", "VolumeDown") else .12)
            self.request(client, "POST", "/keypress/" + key)

    def execute(self, action, app_name=None):
        with self.lock:
            outer = not self.deadline
            if outer:
                self.last_command = f"{action} × {app_name}" if action in ("VolumeUp", "VolumeDown") and type(app_name) is int else action
                self.last_exchange = []
                self.deadline = monotonic() + 14
            try:
                return self.dispatch(action, app_name)
            except RokuFailure as exc:
                return str(exc)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                self.last_http = "Connection timed out" if isinstance(exc, httpx.ConnectTimeout) else "Connection failed"
                standby = " If the TV is off, enable Fast TV Start and try again when it remains reachable." if action == "PowerOn" else ""
                return "I couldn’t reach the Roku. The connection may be refused, the address may have changed, or the TV may be asleep." + standby
            except httpx.TimeoutException:
                self.last_http = "Timed out"
                return "The Roku request timed out. I couldn’t confirm acceptance. Check the television before retrying."
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if action in INPUTS.values() and code in REJECTED_KEYS:
                    return f"Roku rejected the input key {action} (HTTP {code}). This input may be unavailable on the TV."
                tip = " Check that Control by mobile apps is Enabled." if code in (401, 403) else ""
                return f"Roku did not accept the request (HTTP {code}).{tip}"
            except httpx.RequestError:
                self.last_http = "Network request failed"
                return "The Roku network connection failed. I couldn’t confirm acceptance."
            except ElementTree.ParseError:
                return "Roku returned an unreadable XML response."
            except OSError:
                return "SILAS couldn’t save or read the Roku configuration."
            finally:
                if outer:
                    self.deadline = 0

    def dispatch(self, action, value):
        if action == "unresolved_sequence":
            raise RokuFailure("I couldn’t resolve every Roku step. Ask for each action separately.")
        if action == "sequence":
            if not isinstance(value, tuple) or not 2 <= len(value) <= 5:
                raise RokuFailure("That Roku sequence is unavailable.")
            for index, (key, argument) in enumerate(value, 1):
                if key in ("sequence", "query", "routine", "choose_input"):
                    raise RokuFailure("Use individual Roku remote actions in a sequence.")
                outcome = self.execute(key, argument)
                if not isinstance(outcome, RokuAccepted):
                    return f"Stopped at step {index}. {outcome}"
                if key == "PowerOn" and index < len(value):
                    if not self.wait_for_power():
                        return "Roku accepted PowerOn, but I couldn’t verify it was awake. I stopped the sequence."
                if index < len(value):
                    sleep(.25)
            reply = RokuAccepted(f"Roku accepted all {len(value)} requests.", "sequence", "Roku accepted the sequence.")
            reply.context_action = outcome.action
            return reply
        if action == "choose_input":
            return self.input_question()
        if action == "playstation":
            return self.playstation()
        if action == "routine" and isinstance(value, str):
            return self.playstation() if value == "playstation" else self.routine(value)
        if action not in KEYS and action not in ("query", "launch", "volume", "mute", "playback", "text", "app_media"):
            raise RokuFailure("That Roku action is unavailable.")
        self.check_cancelled()
        if not self.ip and not self._rediscover():
            raise RokuFailure("Set SILAS_ROKU_IP to your television’s local IP address to enable Roku control.")
        self.mutation_attempted = False
        try:
            with self.client() as client:
                # Existing installations enroll identity on the first successful status check.
                if self.config and action != "query" and (
                        not self.identity_checked_at or monotonic() - self.identity_checked_at > 45):
                    self.device_info(client)
                return self.prepared_action(client, action, value)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            attempted = self.mutation_attempted
            if not self._rediscover():
                raise
            if attempted:
                raise RokuFailure("The Roku address changed. I found it again. Check the TV before repeating the command.")
            with self.client() as client:
                return self.prepared_action(client, action, value)

    def prepared_action(self, client, action, value):
        if self.config and action not in ("query", "PowerOn", "PowerOff", "text", "app_media"):
            self.prepare_display(client)
        return self.perform(client, action, value)

    def prepare_display(self, client):
        # Probe before sending any part of the requested action. A missing
        # active-app response on older firmware cannot justify a second press.
        active = self.optional_xml(client, "active-app")
        if active is not None and active.find("screensaver") is not None:
            self.dismiss_screensaver(client, active)
            return
        if (active is not None and active.find("app") is not None
                and self.info.get("power-mode", "").casefold() not in ("standby", "ready", "displayoff")):
            return
        info = self.optional_xml(client, "device-info")
        mode = info.findtext("power-mode", "").casefold() if info is not None else ""
        if mode in ("standby", "ready", "displayoff") and truth(info.findtext("is-tv")) is True:
            self.press(client, "PowerOn")
            if not self.verify_power(client):
                raise RokuFailure("Roku has not reported that the TV woke up. The original command wasn’t sent.")
            active = self.optional_xml(client, "active-app")
            if active is not None and active.find("screensaver") is not None:
                self.dismiss_screensaver(client, active)

    def dismiss_screensaver(self, client, before):
        app = before.find("app")
        previous = app.get("id") if app is not None else None
        self.press(client, "Back")
        for delay in (.2, .35, .5):
            sleep(delay)
            state = self.optional_xml(client, "active-app")
            if state is not None and state.find("screensaver") is None:
                active = state.find("app")
                if active is not None and (not previous or active.get("id") == previous):
                    return
        raise RokuFailure("I couldn’t verify the screen after dismissing the screensaver. The original command wasn’t sent.")

    def diagnostic_state(self, client):
        try:
            result = self.optional_xml(client, "device-info")
            power = result.findtext("power-mode", "unknown") if result is not None else "unknown"
            result = self.optional_xml(client, "active-app")
            app = result.findtext("app") if result is not None else None
            saver = result.find("screensaver") is not None if result is not None else "unknown"
            playback, _ = self.playback_state(client)
            volume, muted = self.audio(client)
            return f"power={power}, app={app or 'unknown'}, screensaver={saver}, playback={playback or 'unknown'}, volume={volume}, muted={muted}"
        except RokuFailure:
            return "Unavailable"

    def probe_key(self, key, count=1, *, character=None):
        # One explicit remote experiment, with no assistant, preparation, or retries.
        if (key not in KEYS and key != "Literal" or type(count) is not int or not 1 <= count <= 20
                or (count != 1 and key not in (*DIRECTIONS.values(), "VolumeUp", "VolumeDown", "Back"))
                or (key == "Literal" and (not isinstance(character, str) or len(character) != 1 or not character.isprintable()))):
            return "Choose a supported key and count, or enter one printable test character."
        with self.lock:
            self.last_exchange = []
            self.last_command = f"Direct {key} × {count}"
            self.deadline = monotonic() + 24
            before = after = "Unavailable"
            outcome = "HTTP accepted. Check what visibly changed on the TV."
            try:
                with self.client() as client:
                    # A mismatched enrolled identity prevents a diagnostic write too.
                    if self.identity:
                        self.device_info(client)
                    before = self.diagnostic_state(client)
                    try:
                        self.press(client, "Lit_" + quote(character, safe="") if key == "Literal" else key, count)
                    except (httpx.HTTPError, RokuFailure) as exc:
                        outcome = (f"HTTP {exc.response.status_code}; stopped." if isinstance(exc, httpx.HTTPStatusError)
                                   else "Request failed or timed out; stopped without replay.")
                    after = self.diagnostic_state(client)
            except (httpx.HTTPError, RokuFailure, ElementTree.ParseError, OSError, ValueError):
                outcome = "Couldn’t confirm the configured Roku connection. No key was sent."
            finally:
                self.deadline = 0
            return f"{self.last_command}\nBefore: {before}\nAfter: {after}\n{outcome}"

    def exchange_report(self):
        rows = tuple(self.last_exchange)
        if not rows:
            return ""
        count = sum(method == "POST" for method, *_ in rows)
        return "POST attempts: " + str(count) + "\n" + "\n".join(
            f"{method} {endpoint} · {status} · {elapsed} ms" for method, endpoint, status, elapsed in rows)

    def wait_for_power(self):
        with self.client() as client:
            return self.verify_power(client)

    def verify_power(self, client):
        for delay in (.25, .5, .8):
            sleep(delay)
            root = self.optional_xml(client, "device-info")
            if root is not None and root.findtext("power-mode", "").casefold() in ("poweron", "on"):
                return True
        return False

    def perform(self, client, action, value):
        if action == "app_media" and isinstance(value, tuple) and len(value) == 3 and value[0] in self.media_adapters:
            return self.media_adapters[value[0]].perform(client, value[1:])
        if action == "query" and value in QUERIES:
            return self.query(client, value)
        if action == "launch" and isinstance(value, str) and 1 <= len(value) <= 100:
            return self.launch(client, value)
        if action in ("volume", "mute"):
            return self.adjust_audio(client, action, value)
        if action == "playback" and value in ("pause", "resume"):
            state, _ = self.playback_state(client)
            if state not in ("play", "playing", "pause", "paused"):
                raise RokuFailure("This app isn’t reporting whether it’s playing or paused. You can ask for the play/pause button.")
            already = (state in ("pause", "paused")) == (value == "pause")
            if already:
                return RokuAccepted(f"Roku already reports playback {'paused' if value == 'pause' else 'playing'}.", "state")
            self.press(client, "Play")
            sleep(.22)
            updated, _ = self.playback_state(client)
            expected = ("pause", "paused") if value == "pause" else ("play", "playing")
            if updated in expected:
                return RokuAccepted(f"Roku reports playback {'paused' if value == 'pause' else 'playing'}.", action)
            return RokuAccepted(f"Roku accepted the {value} request. Playback change is unverified.", action)
        if action == "text" and isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable():
            self.press_text(client, value)
            return RokuAccepted("Roku accepted the keyboard entry.", action)
        if action not in KEYS:
            raise RokuFailure("That Roku action is unavailable.")
        if action == "FindRemote" and not self.info:
            try:
                self.device_info(client)
            except (httpx.HTTPError, ElementTree.ParseError, RokuFailure):
                pass
        if truth(self.info.get("is-tv")) is False:
            capabilities = {"PowerOn": "supports-tv-power-control", "PowerOff": "supports-tv-power-control",
                            "VolumeUp": "supports-audio-volume-control", "VolumeDown": "supports-audio-volume-control",
                            "VolumeMute": "supports-audio-volume-control"}
            if action in INPUTS.values() or action in ("ChannelUp", "ChannelDown") or (
                    action in capabilities and truth(self.info.get(capabilities[action])) is False):
                raise RokuFailure("This Roku reports that the requested television control is unavailable.")
        if action == "FindRemote" and truth(self.info.get("supports-find-remote")) is False:
            raise RokuFailure("This Roku reports that it does not support Find Remote.")
        if value is not None and type(value) not in (str, int):
            raise RokuFailure("That remote step count is unavailable.")
        count = self.steps.get(value, value) if action in ("VolumeUp", "VolumeDown") else (1 if value is None else value)
        if type(count) is not int or not 1 <= count <= 20:
            raise RokuFailure("Choose between 1 and 20 remote steps.")
        if count > 1 and action not in ("VolumeUp", "VolumeDown", "Back", *DIRECTIONS.values()):
            raise RokuFailure("That remote key can only be sent once per action.")
        try:
            self.press(client, action, count)
        except httpx.HTTPStatusError as exc:
            if action not in INPUTS.values() or exc.response.status_code not in REJECTED_KEYS:
                raise
            response = client.get("/query/apps")
            self.trace(response)
            identifier = next((item for key, item, _ in self.input_catalog(response.content)
                               if key == action), None) if response.is_success else None
            if not identifier:
                raise
            self.request(client, "POST", "/launch/" + identifier)
        detail = f" Requested {INPUT_NAMES[action]}." if action in INPUT_NAMES else ""
        if count > 1:
            detail += f" Sent {count} keypresses."
        if action == "Play":
            detail += " The play key toggles playback."
        prefix = f"Certainly, {self.user_address}. " if self.user_address and action in ("PowerOn", "PowerOff") else ""
        return RokuAccepted(prefix + "Roku accepted the request." + detail +
                            " I can’t verify the television’s response.", action)

    def adjust_audio(self, client, action, value):
        if (action == "volume" and (type(value) is not int or not 0 <= value <= 100)
                or action == "mute" and type(value) is not bool):
            raise RokuFailure("Choose a volume from zero to 100 or request mute or unmute.")
        volume, muted = self.audio(client)
        if action == "mute":
            if muted is None:
                raise RokuFailure("This Roku isn’t reporting mute state. Say ‘toggle mute’ to send the mute button explicitly.")
            if muted != value:
                self.press(client, "VolumeMute")
                sleep(.15)
                _, muted = self.audio(client)
                if muted != value:
                    return RokuAccepted("Roku accepted the mute toggle. Its resulting mute state is unverified.",
                                        "mute", "Mute toggle sent.")
            return RokuAccepted(f"Roku reports audio {'muted' if muted else 'unmuted'}.", "state")
        if volume is None:
            raise RokuFailure("This Roku isn’t reporting its volume. Ask for a relative change instead.")
        for _ in range(20):
            if volume == value:
                return RokuAccepted(f"Roku reports volume {volume}.", "state")
            direction = 1 if volume < value else -1
            self.press(client, "VolumeUp" if direction == 1 else "VolumeDown")
            sleep(.12)
            next_volume, _ = self.audio(client)
            if next_volume is None or (next_volume - volume) * direction <= 0 or (value - next_volume) * direction < 0:
                raise RokuFailure("Roku’s volume response could not confirm progress toward the requested level.")
            volume = next_volume
        if volume == value:
            return RokuAccepted(f"Roku reports volume {volume}.", "state")
        raise RokuFailure(f"Stopped after 20 steps. Roku last reported volume {volume}.")

    def press_text(self, client, value):
        for index, char in enumerate(value):
            if index:
                sleep(.10)
            self.press(client, "Lit_" + quote(char, safe=""))


class RokuFailure(RuntimeError):
    pass


def truth(value):
    if value is None:
        return None
    return {"true": True, "false": False, "1": True, "0": False}.get(value.strip().lower())


def local_address(value):
    try:
        address = IPv4Address(value)
    except (ValueError, TypeError):
        return None
    return str(address) if any(address in network for network in LOCAL_NETWORKS) else None


def discover_addresses():
    request = (b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
               b'MAN: "ssdp:discover"\r\nMX: 1\r\nST: roku:ecp\r\n\r\n')
    deadline = monotonic() + 1.4
    found = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            sock.sendto(request, ("239.255.255.250", 1900))
            while len(found) < 4 and monotonic() < deadline:
                sock.settimeout(max(.01, deadline - monotonic()))
                packet, peer = sock.recvfrom(4096)
                headers = {}
                for line in packet.decode("ascii", "replace").splitlines()[1:]:
                    key, _, value = line.partition(":")
                    headers[key.casefold()] = value.strip()
                try:
                    endpoint = urlsplit(headers.get("location", ""))
                    address = local_address(peer[0])
                    if (address and headers.get("st", "").casefold() == "roku:ecp"
                            and endpoint.scheme == "http" and endpoint.netloc == f"{address}:8060"):
                        found.add(address)
                except ValueError:
                    continue
    except OSError:
        pass
    return sorted(found)
