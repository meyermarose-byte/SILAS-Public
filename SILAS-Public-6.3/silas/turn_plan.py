"""Resolve explicitly requested steps through the existing capability validators."""
import re

from .actions import APPS, validate_url
from .music import parse_music
from .research import EXPLICIT

JOIN = re.compile(r"(?:,?\s+and(?: then)?\s+|,\s*then\s+|\s+then\s+)", re.I)
STEP_START = re.compile(
    r"(?:please )?(?:open|launch|start|visit|go|return|turn|switch|put|take|"
    r"bring|pull|fire|look|search|research|remember|recall|show|play|pause|resume|"
    r"mute|unmute|move|press|set|increase|decrease|make|find|exit|wake|what|which|is|are|check|tell|list)\b", re.I)
APP = re.compile(
    r"(?:(?:please|could you|can you|would you|would you mind|i(?:'d| would) like you to)\s+)*"
    r"(?:open(?:ing)?|launch(?:ing)?|start(?:ing)?|bring(?:ing)? up|pull(?:ing)? up|"
    r"fire up|run|show me)\s+(?:the )?(.+?)(?: app)?(?: on (?:my )?(?:pc|computer|windows))?[.!?]*",
    re.I,
)
APP_LABELS = {name.replace("_", " "): name for name in APPS}
APP_LABELS.update({"explorer": "file_explorer", "windows explorer": "file_explorer",
                   "google chrome": "chrome", "calc": "calculator"})


def desktop_app(text):
    match = APP.fullmatch(text.strip())
    return APP_LABELS.get(match[1].casefold()) if match else None


def memory_instruction(text):
    clean = text.strip().rstrip(".!?")
    match = re.fullmatch(
        r"(?:(?:could|can|would|will) you )?(?:please )?"
        r"(?:remember(?: that)?|make a note that|save a note that|keep in mind that) (.+)", clean, re.I)
    if match:
        return "remember " + match[1]
    match = re.fullmatch(
        r"(?:(?:could|can|would|will) you )?(?:please )?"
        r"(?:recall|what do you remember about|what have you saved about|what do you know about my notes on) (.+)",
        clean, re.I)
    if match:
        return "recall " + match[1]
    if re.fullmatch(r"(?:show me|list) (?:my|the) saved (?:notes|memories)", clean, re.I):
        return "review memory"
    return None


def clauses(text):
    # Quoted arguments and an explicitly typed TV keyboard payload stay intact.
    if text.startswith(("'", '"', "“")) or re.match(r"(?:(?:could|can|would) you |please )*(?:type|enter)\b", text, re.I):
        return None
    quotes = re.compile(r'"[^"]*"|“[^”]*”|(?<!\w)\'[^\']*\'(?!\w)')
    spans = [match.span() for match in quotes.finditer(text)]
    parts = []
    start = 0
    for match in JOIN.finditer(text):
        if any(left <= match.start() < right for left, right in spans):
            continue
        if STEP_START.match(text[match.end():]):
            parts.append(text[start:match.start()].strip())
            start = match.end()
    if not parts:
        return None
    return [*parts, text[start:].strip()]


def research_instruction(text):
    match = re.fullmatch(
        r"(?:(?:could|can|would|will) you )?(?:please )?"
        r"(?:check|look on|consult|look across) (?:the )?(?:web|internet|online sources) (?:for|about) (.+)",
        text.strip(), re.I)
    return "Search the web for " + match[1] if match else None


def desktop_query(text):
    if re.fullmatch(r"(?:what(?: is|'s) (?:the )?(?:local |system )?(?:time|date)|"
                    r"(?:show|tell) me (?:the )?(?:local |system )?(?:time|date))[.!?]*", text, re.I):
        return "local_datetime"
    if re.fullmatch(r"(?:show|tell) me (?:my |the )?(?:computer|system|windows) (?:specs|information)[.!?]*",
                    text, re.I):
        return "system_information"
    return None


def build_plan(parts, roku, explicit_site, memory, semantic):
    if not 2 <= len(parts) <= 5:
        return None
    steps = []
    for text in parts:
        command = roku.parse(text)
        if command and command[0] not in ("sequence", "unresolved_sequence", "choose_input", "text", "routine"):
            steps.append(("roku", command))
        elif app := desktop_app(text):
            steps.append(("desktop", ("open_application", {"application": app})))
        elif query := desktop_query(text):
            steps.append(("desktop", (query, {})))
        elif url := explicit_site(text):
            try:
                validate_url(url, allow_http=True)
            except ValueError:
                return None
            steps.append(("desktop", ("open_website", {"url": url})))
        elif memory and (instruction := memory_instruction(text)):
            steps.append(("memory", instruction))
        elif (music := parse_music(text)) is not None:
            steps.append(("music", music))
        elif research := research_instruction(text):
            steps.append(("research", research))
        elif EXPLICIT.match(text) or (EXPLICIT.search(text) and re.match(
                r"(?:what|when|where|will|is|how|give me|tell me|check)\b", text, re.I)):
            steps.append(("research", text))
        else:
            if command := semantic(text):
                steps.append(("roku", command))
            else:
                return None
    return steps

# The semantic fallback can choose only these local actions. Text entry, volume,
# power, app launch and other mutations use explicit deterministic arguments.
ROKU_INTENTS = {
    "home": ("Home", None),
    "back": ("Back", None),
    "device_status": ("query", "device-info"),
    "current_app_or_input": ("query", "active-app"),
    "installed_apps": ("query", "apps"),
    "audio_state": ("query", "audio-device"),
    "playback_state": ("query", "media-player"),
}
TV_REFERENCE = re.compile(r"\b(?:roku|tv|television|playstation input|ps\s?5 input)\b", re.I)
TV_NAVIGATION = re.compile(
    r"^(?:(?:please|could you|can you|would you|will you|i(?:['’]d| would) like you to)\s+)*"
    r"(?:take|bring|go|return|put|get|switch|leave|exit|back out|send)\b", re.I)
TV_QUESTION = re.compile(r"^(?:what|which|is|are|how loud|can you (?:tell|check))\b", re.I)
NON_ACTION = re.compile(
    r"\b(?:don['’]t|do not|never|without|only if|unless|if|whether|example|imagine|said|saying|"
    r"how (?:do|can|to)|why|what happens|might|should i|can i)\b", re.I)


def roku_semantic_labels(text):
    if not TV_REFERENCE.search(text) or NON_ACTION.search(text) or clauses(text) or re.search(r'["“”]', text):
        return ()
    if TV_NAVIGATION.match(text):
        labels = []
        if re.search(r"\b(?:home|menu|dashboard|main screen|launcher)\b|\b(?:out of|off)\b.*\b(?:app|input)\b", text, re.I):
            labels.append("home")
        if re.search(r"\b(?:back|previous)\b", text, re.I):
            labels.append("back")
        return tuple(labels)
    if TV_QUESTION.match(text):
        return tuple(label for label, command in ROKU_INTENTS.items() if command[0] == "query")
    return ()
