"""Use the YouTube Music website in a dedicated persistent browser profile."""
from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import urlencode, urljoin, urlsplit

from .command import FollowupReply

HOME = "https://music.youtube.com"
SIGN_IN = "Sign in to YouTube Music in the SILAS browser window, then try again."


class MusicSignInRequired(OSError):
    pass
MEDIA = """
() => {
    const video = document.querySelector('video');
    const bar = document.querySelector('ytmusic-player-bar');
    return {
        title: bar?.querySelector('.title')?.textContent?.trim() || '',
        detail: bar?.querySelector('.byline')?.textContent?.trim() || '',
        paused: video?.paused ?? null,
        volume: video?.volume ?? null,
        time: video?.currentTime ?? null,
        media: video?.currentSrc || ''
    };
}
"""


def parse_music(text):
    clean = text.strip().rstrip(".!?")
    clean = re.sub(r"^(?:(?:can|could|would|will) you(?: please)? |please )", "", clean, flags=re.I)
    lower = clean.casefold()
    if re.fullmatch(r"(?:play|put on) (?:something|anything|some music|music)(?: for me)?(?: on youtube music)?", lower):
        return "default", None
    if re.fullmatch(r"(?:open|visit|go to|take me to) (?:youtube music|https?://music\.youtube\.com/?|music\.youtube\.com)(?: for me)?", lower):
        return "open", None
    commands = {
        "open youtube music recommendations": ("explore", None),
        "open my youtube music playlists": ("playlists", None),
        "play my liked music": ("liked", None),
        "play my liked songs": ("liked", None),
        "play my liked music on youtube music": ("liked", None),
        "what is playing on youtube music": ("status", None),
        "what's playing on youtube music": ("status", None),
        "what song is playing": ("status", None),
        "pause youtube music": ("pause", None),
        "resume youtube music": ("resume", None),
        "skip youtube music": ("next", None),
        "skip to the next track": ("next", None),
        "previous track on youtube music": ("previous", None),
        "go back to the previous track": ("previous", None),
        "play the first result on youtube music": ("first", None),
    }
    if lower in commands:
        return commands[lower]
    match = re.fullmatch(r"(enable|disable|turn on|turn off) (shuffle|repeat) on youtube music", lower)
    if match:
        return match[2], match[1] in ("enable", "turn on")
    match = re.fullmatch(r"(?:set )?youtube music volume (?:to )?(\d{1,3})(?:%| percent)?", lower)
    if match:
        return "volume", int(match[1])
    match = re.fullmatch(r"(?:search(?: for)?|find) (.{1,120}) on youtube music", clean, re.I)
    if match:
        return "search", match[1]
    match = re.fullmatch(r"play my (.{1,100}) playlist(?: on youtube music)?", clean, re.I)
    if match:
        return "playlist", match[1]
    match = re.fullmatch(r"play (.{1,120}) on youtube music", clean, re.I)
    if match:
        return "play", match[1]
    return None


class Music:
    def __init__(self, profile, channel):
        self.profile = profile
        self.channel = channel
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="silas-music")
        self.driver = self.context = self.page = None
        self.search_url = ""

    def execute(self, action, value):
        if self.profile is None or self.channel not in ("chrome", "msedge"):
            return "Set SILAS_MUSIC_CHANNEL to msedge or chrome to use YouTube Music."
        if action == "volume" and not 0 <= value <= 100:
            return "Choose a YouTube Music volume from 0 to 100 percent."
        return self.executor.submit(self._execute, action, value).result()

    def _browser(self):
        from playwright.sync_api import sync_playwright

        if self.context is None or not self.context.browser or not self.page or self.page.is_closed():
            self._close()
            self.driver = sync_playwright().start()
            self.context = self.driver.chromium.launch_persistent_context(
                str(self.profile), channel=self.channel, headless=False, timeout=10000,
                chromium_sandbox=True
            )
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
            self.page.set_default_timeout(3500)
        if urlsplit(self.page.url).hostname == "accounts.google.com":
            return self.page
        if not self._on_music(self.page.url):
            self._navigate(self.page, HOME)
        return self.page

    @staticmethod
    def _on_music(url):
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.netloc == "music.youtube.com"

    @classmethod
    def _navigate(cls, page, url):
        page.goto(url, wait_until="domcontentloaded", timeout=10000)
        if urlsplit(page.url).hostname == "accounts.google.com":
            raise MusicSignInRequired
        if not cls._on_music(page.url):
            raise OSError("YouTube Music redirected away from the player")

    def _execute(self, action, value):
        try:
            from playwright.sync_api import Error
        except ImportError:
            return "YouTube Music needs Playwright. Run the SILAS launcher to install dependencies."

        page = None
        try:
            page = self._browser()
            if self.sign_in_required(page) and action != "open":
                page.bring_to_front()
                return SIGN_IN
            if action == "default":
                for choice, target in (("liked", None), ("mix", None)):
                    try:
                        result = self.control(page, choice, target)
                        if result.startswith("YouTube Music is playing "):
                            return result
                    except MusicSignInRequired:
                        raise
                    except (Error, OSError):
                        continue
                return FollowupReply("What artist, song, or playlist would you like to hear?", ("music", ()))
            return self.control(page, action, value)
        except MusicSignInRequired:
            if page:
                page.bring_to_front()
            return SIGN_IN
        except (Error, OSError):
            if page and self.sign_in_required(page):
                return SIGN_IN
            return "I couldn’t confirm playback or control. Try the player in the SILAS browser window."

    @staticmethod
    def sign_in_required(page):
        from playwright.sync_api import Error
        if not isinstance(page.url, str):
            return False
        if urlsplit(page.url).hostname == "accounts.google.com":
            return True
        if not Music._on_music(page.url):
            return False
        try:
            label = re.compile(r"^sign in$", re.I)
            return (page.get_by_role("link", name=label).first.is_visible() or
                    page.get_by_role("button", name=label).first.is_visible())
        except Error:
            return False

    def control(self, page, action, value):
        if action == "open":
            page.bring_to_front()
            if self.sign_in_required(page):
                return SIGN_IN
            return "YouTube Music is open in the SILAS browser profile. Sign in there if prompted."
        if action == "explore":
            self._navigate(page, HOME + "/explore")
            return "I opened YouTube Music Explore."
        before = page.evaluate(MEDIA)
        if action == "mix":
            self._navigate(page, HOME + "/")
            mix = page.locator("ytmusic-two-row-item-renderer").filter(
                has_text=re.compile(r"\b(?:my|daily|super|discover)\s*mix\b", re.I))
            self._play_row(page, mix.first)
        elif action in ("search", "play"):
            self.search_url = HOME + "/search?" + urlencode({"q": value})
            self._navigate(page, self.search_url)
            if action == "search":
                return f"I opened YouTube Music search for {value}."
            # Clicking an arbitrary fuzzy match can play the wrong recording.
            name, separator, artist = value.rpartition(" by ")
            rows = page.locator("ytmusic-responsive-list-item-renderer")
            exact = rows.filter(has=page.get_by_text(name if separator else value, exact=True))
            if separator:
                exact = exact.filter(has_text=re.compile(re.escape(artist), re.I))
            rows.first.wait_for()
            if exact.count() == 0:
                if self.sign_in_required(page):
                    raise MusicSignInRequired
                return FollowupReply("No exact match. Would you like the first search result?",
                                     ("music_result", (rows.first.inner_text(),)))
            if exact.count() != 1:
                return FollowupReply("I found several matches. Would you like the first or second result?",
                                     ("music_result", tuple(exact.nth(i).inner_text() for i in range(2))))
            row = exact.first
            self._play_row(page, row)
        elif action in ("first", "result"):
            if not self.search_url or page.url != self.search_url:
                return "Search for something on YouTube Music first."
            rows = page.locator("ytmusic-responsive-list-item-renderer")
            if action == "result":
                rows = rows.filter(has_text=value)
            self._play_row(page, rows.first)
        elif action in ("playlists", "playlist", "liked"):
            self._navigate(page, HOME + "/library/playlists")
            if action == "playlists":
                return "I opened your YouTube Music playlists. Sign in there if prompted."
            name = re.compile(r"^liked (?:music|songs)$", re.I) if action == "liked" else value
            target = page.get_by_text(name, exact=True)
            target.first.wait_for()
            if target.count() != 1:
                return "I couldn’t identify a single matching playlist in the library."
            target.click()
            self._play_page(page)
        elif action == "status":
            if before["paused"] is None or not before["title"]:
                return "YouTube Music has no track I can identify."
            state = "Paused" if before["paused"] else "Playing"
            return f"{state}: {before['title']}" + (f" — {before['detail']}" if before["detail"] else "")
        elif action == "volume":
            if before["volume"] is None:
                return "Start a track before adjusting YouTube Music volume."
            slider = page.locator("ytmusic-player-bar #volume-slider")
            slider.evaluate("(el, n) => { el.value = n; el.dispatchEvent(new Event('change', {bubbles: true})); }", value)
            page.wait_for_function("n => Math.abs((document.querySelector('video')?.volume ?? -1) - n) < .011", arg=value / 100)
            return f"YouTube Music volume is {value} percent."
        elif action in ("repeat", "shuffle"):
            button = page.locator(f"ytmusic-player-bar .{action}")
            state = self._toggle_state(button, action)
            for _ in range(3):
                if state == value:
                    return f"{action.title()} is {'on' if value else 'off'}."
                if state is None:
                    break
                button.click()
                state = self._toggle_state(button, action)
            return f"I couldn’t confirm the YouTube Music {action} setting."
        elif action in ("pause", "resume"):
            if before["paused"] is None or not before["title"]:
                return "Load a track in YouTube Music first."
            paused = action == "pause"
            if before["paused"] != paused:
                page.locator("ytmusic-player-bar #play-pause-button").click()
            page.wait_for_function("p => document.querySelector('video')?.paused === p", arg=paused)
            return f"{'Paused' if paused else 'Resumed'} {before['title']}."
        elif action in ("next", "previous"):
            if not before["title"]:
                return "Load a track in YouTube Music first."
            page.locator(f"ytmusic-player-bar .{action}-button, ytmusic-player-bar #{action}-button").click()
        else:
            return "That YouTube Music action is unavailable."
        return self._confirm_playback(page, before, action == "previous")

    @classmethod
    def _play_row(cls, page, row):
        row.hover()
        button = row.locator("ytmusic-play-button-renderer")
        if button.count():
            button.first.click()
        else:
            link = row.locator("a[href]").first
            href = link.get_attribute("href")
            if not href or not cls._on_music(urljoin(page.url, href)):
                raise OSError("The player link leaves YouTube Music")
            link.click()
            cls._play_page(page)

    @staticmethod
    def _play_page(page):
        player = page.locator("ytmusic-responsive-header-renderer, ytmusic-editable-playlist-detail-header-renderer, ytmusic-detail-header-renderer")
        button = player.get_by_role("button", name=re.compile(r"^play(?: all)?$", re.I))
        if button.count():
            button.first.click()
        else:
            page.get_by_role("button", name=re.compile(r"^play(?: all)?$", re.I)).first.click()

    @staticmethod
    def _toggle_state(button, action):
        pressed = button.get_attribute("aria-pressed")
        if pressed in ("true", "false"):
            return pressed == "true"
        label = (button.get_attribute("aria-label") or "").casefold()
        if action not in label:
            return None
        if any(word in label for word in ("off", "enable")):
            return False
        if any(word in label for word in ("all", "one", "disable", " on")):
            return True
        return None

    @staticmethod
    def _confirm_playback(page, before, may_restart=False):
        page.wait_for_function(
            """previous => {
                const video = document.querySelector('video');
                const title = document.querySelector('ytmusic-player-bar .title')?.textContent?.trim();
                return video && !video.paused && video.readyState >= 2 && !!title &&
                    !document.querySelector('.ad-showing') &&
                    (title !== previous.title || video.currentSrc !== previous.media || previous.paused ||
                     (previous.may_restart && video.currentTime + 1 < previous.time));
            }""", arg={**before, "may_restart": may_restart}, timeout=12000
        )
        current = page.evaluate(MEDIA)
        return f"YouTube Music is playing {current['title']}."

    def _close(self):
        try:
            if self.context is not None:
                self.context.close()
        finally:
            if self.driver is not None:
                self.driver.stop()
            self.context = self.driver = self.page = None

    def close(self):
        self.executor.submit(self._close)
        self.executor.shutdown(wait=False)
