"""Validated media references, favorites, and explicit playback destinations."""
from dataclasses import dataclass
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from .command import DeviceReply, FollowupReply
from .research import ResearchedReply, Source

VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST = re.compile(r"[A-Za-z0-9_-]{10,80}")
CHANNEL = re.compile(r"(?:UC[A-Za-z0-9_-]{22}|@[\w.-]{2,60})")
TV_SUFFIX = r"\s+on (?:the |my )?(?:tv|television|roku)"
PC_SUFFIX = r"\s+on (?:the |my )?(?:computer|windows|pc|laptop)"


@dataclass(frozen=True)
class MediaRef:
    kind: str
    value: str

    @property
    def url(self):
        if self.kind == "video":
            return "https://www.youtube.com/watch?" + urlencode({"v": self.value})
        if self.kind == "playlist":
            return "https://www.youtube.com/playlist?" + urlencode({"list": self.value})
        if self.kind == "channel":
            return "https://www.youtube.com/" + ("" if self.value.startswith("@") else "channel/") + self.value
        if self.kind == "music":
            return "https://music.youtube.com/playlist?" + urlencode({"list": self.value})
        return None


def media_ref(value):
    value = value.strip()
    if VIDEO.fullmatch(value):
        return MediaRef("video", value)
    try:
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc.lower() not in (
                "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"):
            return None
        query = parse_qs(url.query)
    except ValueError:
        return None
    path = url.path.strip("/")
    if url.netloc.lower() == "youtu.be":
        return MediaRef("video", path) if VIDEO.fullmatch(path) else None
    if path == "playlist":
        ids = query.get("list", [])
        if len(ids) == 1 and PLAYLIST.fullmatch(ids[0]):
            return MediaRef("music" if url.netloc.lower() == "music.youtube.com" else "playlist", ids[0])
    if url.netloc.lower() == "music.youtube.com":
        return None
    if path == "watch":
        ids = query.get("v", [])
        if len(ids) == 1 and VIDEO.fullmatch(ids[0]):
            return MediaRef("video", ids[0])
    if path.startswith(("shorts/", "live/")) and VIDEO.fullmatch(path.partition("/")[2]):
        return MediaRef("video", path.partition("/")[2])
    channel = path.removeprefix("channel/")
    if (path.startswith("channel/") or path.startswith("@")) and CHANNEL.fullmatch(channel):
        return MediaRef("channel", channel)
    return None


def favorite_ref(value):
    if value.lower().startswith("app:"):
        label = value[4:].strip()
        if re.fullmatch(r"[\w &'!+.-]{1,80}", label):
            return MediaRef("app", label)
    return media_ref(value)


def normalize(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def matches(query, sources, kind):
    """Resolve only evidence links with a matching title and a known URL form."""
    wanted = normalize(query)
    eligible = {}
    for source in sources:
        ref = media_ref(source.url)
        if not ref or ref.kind != kind:
            continue
        title = re.sub(r"\s*[-|–]\s*YouTube\s*$", "", source.title, flags=re.I)
        title_words = normalize(title)
        pieces = re.split(r"\s+by\s+", wanted, maxsplit=1)
        if all(re.search(r"(?:^| )" + re.escape(piece) + r"(?: |$)", title_words) for piece in pieces):
            eligible[ref] = title[:120]
    return list(eligible.items())[:5]


def parse_media(text, default):
    text = text.strip()
    if not re.fullmatch(r"[^\r\n]{1,500}", text):
        return None
    match = re.fullmatch(r"(?:search youtube for|find (?:the )?youtube channel|play the latest video from) (.+?)(?:"
                         + TV_SUFFIX + r")?[.!?]?", text, re.I)
    if match:
        verb = text.casefold()
        return ("channel" if verb.startswith("find") else "latest" if verb.startswith("play") else "search"), match[1]
    if re.fullmatch(r"(?:pause youtube|skip to the next video|restart (?:this|the) video)(?:" + TV_SUFFIX + r")?[.!?]?", text, re.I):
        return "control", ("pause" if text.lower().startswith("pause") else "next" if text.lower().startswith("skip") else "restart")
    if re.search(r"\bon youtube music[.!?]*$", text, re.I):
        return None
    match = re.fullmatch(r"(?:play|open) (.+?)(" + TV_SUFFIX + "|" + PC_SUFFIX + r")?[.!?]?", text, re.I)
    if not match:
        return None
    target, suffix = match.groups()
    if suffix and re.fullmatch(PC_SUFFIX, suffix, re.I):
        if media_ref(target):
            return "computer", target
        return ("computer_music", target) if text.casefold().startswith("play ") else None
    if media_ref(target):
        return ("video", target) if suffix or default == "tv" else ("computer", target)
    if re.match(r"my .+ playlist$", target, re.I):
        return "saved", (target[3:], bool(suffix))
    if (suffix or default == "tv" and text.casefold().startswith("play ")) and text.casefold().startswith("play "):
        return "video", target
    return None


class MediaLibrary:
    def __init__(self, memory):
        self.memory = memory

    def list(self, name=None):
        with self.memory.connection() as db:
            if name is None:
                rows = db.execute("SELECT name,kind,value,destination FROM media_favorites ORDER BY name").fetchall()
            else:
                rows = db.execute("SELECT name,kind,value,destination FROM media_favorites WHERE key=?",
                                  (normalize(name),)).fetchall()
        return [(label, MediaRef(kind, value), destination) for label, kind, value, destination in rows]

    def save(self, name, ref, destination, *, old_name=None):
        key = normalize(name)
        if (not key or len(name) > 80 or not name.isprintable() or self.memory.private(name)
                or not ref or destination not in ("tv", "computer") or ref.kind == "app" and destination != "tv"):
            raise ValueError("Choose a short favorite name, a supported link or app, and a playback destination.")
        with self.memory.connection() as db:
            if old_name is not None and normalize(old_name) != key:
                if db.execute("SELECT 1 FROM media_favorites WHERE key=?", (key,)).fetchone():
                    raise ValueError("A favorite already uses that name.")
                db.execute("DELETE FROM media_favorites WHERE key=?", (normalize(old_name),))
            db.execute("""INSERT INTO media_favorites VALUES (?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
                       name=excluded.name, kind=excluded.kind, value=excluded.value, destination=excluded.destination""",
                       (key, name, ref.kind, ref.value, destination))

    def remove(self, name):
        with self.memory.connection() as db:
            return bool(db.execute("DELETE FROM media_favorites WHERE key=?", (normalize(name),)).rowcount)


class MediaSession:
    """Conversation-local media context, with a shared persistent library."""

    def __init__(self, service, memory):
        self.service = service
        self.library = MediaLibrary(memory) if memory else None
        self.default = service.settings.media_destination
        self.current = None

    def roku(self, operation, value):
        return self.service.roku_turn(("app_media", ("youtube", operation, value)))

    def reference(self, ref, destination, label=""):
        self.current = (ref, destination)
        if ref.kind == "app":
            if destination != "tv":
                return DeviceReply("That application shortcut belongs to Roku.")
            return self.service.roku_turn(("launch", ref.value))
        if destination == "computer":
            from .personality import tool_reply
            return DeviceReply(tool_reply(self.service.actions.execute(
                "open_website", {"url": ref.url}, explicit_navigation=True)))
        if ref.kind == "video" and self.service.settings.roku_youtube_deep_link:
            return self.roku("video", ref.value)
        if label and ref.kind in ("video", "channel"):
            return self.roku("prepare", label)
        return ResearchedReply("Use this link with YouTube’s Cast controls on a compatible device. "
                               "SILAS can’t verify a direct Roku launch for this link.",
                               [Source("Open YouTube link", ref.url)])

    def resolve(self, query, kind, operation):
        answer = self.service.research(f"Find public YouTube {kind} links matching {query}. "
                                       "Prefer source titles with the requested title and artist or channel.")
        candidates = matches(query, getattr(answer, "sources", ()), kind)
        if len(candidates) == 1 and operation == "video":
            ref, label = candidates[0]
            return self.reference(ref, "tv", label)
        if len(candidates) == 1 and operation == "channel":
            ref, label = candidates[0]
            self.current = (ref, "tv")
            return ResearchedReply(f"I found {label}.", [Source(label, ref.url)])
        if candidates:
            return ResearchedReply("These YouTube links match parts of your request. Say “play” followed by the exact link on the TV.",
                                   [Source(label, ref.url) for ref, label in candidates])
        return self.roku("prepare", query)

    def reply(self, text, pending=None):
        if pending and pending[0] == "youtube_keyboard" and re.fullmatch(
                r"(?:the )?(?:(?:search )?keyboard (?:is )?(?:ready|open)|ready|it(?:’s|'s| is) open)[.!?]*", text, re.I):
            return self.roku("search", pending[1])
        clean = text.rstrip(".!?")
        library = self.library
        if re.fullmatch(r"(?:show(?: me)?|list) (?:my )?saved (?:playlists|favorites|media)", clean, re.I):
            if not library:
                return DeviceReply("Media favorites require a SILAS data folder.")
            rows = library.list()
            if clean.casefold().endswith("playlists"):
                rows = [row for row in rows if row[1].kind in ("playlist", "music")]
            return DeviceReply("\n".join(f"{name} · {ref.kind} · {destination}" for name, ref, destination in rows)
                               or "There are no matching media favorites.")
        match = re.fullmatch(r"(?:show(?: me)?|get|look up) (?:my |saved )?(.+?)(?: link)?", clean, re.I)
        if match and library and (rows := library.list(match[1])):
            name, ref, destination = rows[0]
            summary = f"{name} · {ref.kind} · {destination}."
            return ResearchedReply(summary, [Source(name, ref.url)]) if ref.url else DeviceReply(summary + f" App: {ref.value}.")
        match = re.fullmatch(r"(?:forget|remove|delete) (?:my )?(.+?)(?: favorite)?", clean, re.I)
        if match and not match[1].isdecimal() and library and library.list(match[1]):
            library.remove(match[1])
            return DeviceReply("Media favorite removed.")
        match = re.fullmatch(r"(?:save|remember) (.+?) as (?:my )?(.+?)(?: on (tv|computer))?", clean, re.I)
        current_save = re.fullmatch(r"save this (?:channel|video|playlist) as (?:a )?favorite", clean, re.I)
        if match or current_save:
            value = match[1] if match else "this"
            ref = favorite_ref(value)
            current = self.current if re.fullmatch(r"this(?: (?:channel|playlist|video))?", value, re.I) else None
            if current:
                ref, previous = current
            else:
                previous = self.default
            if current_save and not current:
                return DeviceReply("Give me the exact YouTube link to save as a favorite.")
            if ref:
                if not library:
                    return DeviceReply("Media favorites require a SILAS data folder.")
                name = match[2] if match and not current_save else ref.value
                try:
                    library.save(name, ref, (match[3] or previous).lower() if match else previous)
                except ValueError as exc:
                    return DeviceReply(str(exc))
                return DeviceReply(f"Saved {name}.")
            if value.casefold().startswith("this"):
                return DeviceReply("Give me the exact media link first. Roku hasn’t identified this item.")
        favorite = re.fullmatch(r"(?:play|open) my (.+?)(?:" + TV_SUFFIX + "|" + PC_SUFFIX + r")?", clean, re.I)
        if favorite and library:
            rows = library.list(favorite[1])
            if rows:
                name, ref, dest = rows[0]
                if re.search(TV_SUFFIX + "$", clean, re.I):
                    dest = "tv"
                elif re.search(PC_SUFFIX + "$", clean, re.I):
                    dest = "computer"
                return self.reference(ref, dest, name)
        parsed = parse_media(text, self.default)
        if not parsed:
            return None
        action, value = parsed
        if action == "saved":
            name, tv = value
            return DeviceReply(f"I don’t have a saved TV playlist named {name}. Give me its public YouTube link.") if tv or self.default == "tv" else None
        if action == "computer_music":
            return self.service.reply([], f"Play {value} on YouTube Music")
        if action == "computer":
            ref = media_ref(value)
            return self.reference(ref, "computer") if ref else None
        if action == "search":
            reply = self.roku("prepare", value)
            link = Source("Open YouTube search for manual Cast",
                          "https://www.youtube.com/results?" + urlencode({"search_query": value}))
            if isinstance(reply, FollowupReply):
                reply.sources = (link,)
                return reply
            return ResearchedReply(str(reply) + " You can also open the search link and use YouTube’s official Cast controls.",
                                   [link])
        if action == "control":
            return self.roku("control", value)
        if action == "latest":
            answer = self.service.research(f"Find recent public YouTube video links from the channel {value}. "
                                           "Include the channel and publication date in the sources if available.")
            links = {}
            for source in getattr(answer, "sources", ()):
                ref = media_ref(source.url)
                if ref and ref.kind == "video" and normalize(value) in normalize(source.title):
                    links[ref] = source.title[:120]
            if links:
                return ResearchedReply("I found these links mentioning the channel. I couldn’t verify the latest upload. "
                                       "Choose a video before launching it.",
                                       [Source(title, ref.url) for ref, title in list(links.items())[:5]])
            return self.roku("prepare", value)
        if action == "channel":
            return self.resolve(value, "channel", "channel")
        ref = media_ref(value)
        if ref:
            return self.reference(ref, "tv")
        if re.match(r"\w+://", value):
            return DeviceReply("Use a supported HTTPS YouTube video, playlist, or channel link.")
        return self.resolve(value, "video", "video")
