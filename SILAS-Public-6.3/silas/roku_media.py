"""Application-specific behavior using only the configured Roku ECP connection."""
import re
from time import sleep
from urllib.parse import quote, urlencode

from .command import FollowupReply
from .media import VIDEO


class YouTubeAdapter:
    def __init__(self, controller, *, deep_link=False, key_delay=.12):
        self.roku = controller
        self.deep_link = deep_link
        self.key_delay = key_delay

    def installed_id(self, client):
        matches = [identifier for identifier, label in self.roku.refresh_apps(client)
                   if re.sub(r"\W|_", "", label).casefold() == "youtube"]
        return matches[0] if len(matches) == 1 else None

    def foreground(self, client, identifier):
        root = self.roku.optional_xml(client, "active-app")
        app = root.find("app") if root is not None else None
        return app is not None and app.get("id") == identifier

    def perform(self, client, instruction):
        from .roku import RokuAccepted, RokuFailure

        action, value = instruction
        identifier = self.installed_id(client)
        if not identifier:
            raise RokuFailure("I couldn’t identify a single installed YouTube app on that Roku.")
        if action == "video" and isinstance(value, str) and VIDEO.fullmatch(value) and self.deep_link:
            params = urlencode({"contentID": value, "mediaType": "shortFormVideo"})
            self.roku.request(client, "POST", f"/launch/{identifier}?{params}")
            for _ in range(2):
                self.roku.check_cancelled()
                sleep(.3)
                player = self.roku.optional_xml(client, "media-player")
                if player is not None:
                    plugin = player.find("plugin")
                    content = player.findtext("contentId") or player.findtext("content-id")
                    if (plugin is not None and plugin.get("id") == identifier and content == value
                            and player.get("state") in ("play", "playing")):
                        return RokuAccepted("Roku reports the requested video playing.", "youtube")
            return RokuAccepted("Roku accepted the video launch request. Check the TV to see what opened.",
                                "youtube", "Video requested. Check the TV.")
        if action == "prepare" and isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable():
            if not self.foreground(client, identifier):
                self.roku.request(client, "POST", f"/launch/{identifier}")
                sleep(.35)
            return FollowupReply("Open YouTube’s Search keyboard on the TV, then tell me “keyboard ready.”",
                                 ("youtube_keyboard", value))
        if not self.foreground(client, identifier):
            if action == "search":
                return FollowupReply("YouTube isn’t confirmed as the foreground app. Open its Search keyboard and say keyboard ready.",
                                     ("youtube_keyboard", value))
            raise RokuFailure("YouTube isn’t confirmed as the foreground Roku app.")
        if action == "search" and isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable():
            for index, char in enumerate(value):
                if index:
                    sleep(self.key_delay)
                self.roku.press(client, "Lit_" + quote(char, safe=""))
            return RokuAccepted("Roku accepted the search text. If YouTube hasn’t shown results, submit it on the TV.",
                                "youtube", "Search text sent. Check the TV.")
        if action == "control" and value == "pause":
            return self.roku.perform(client, "playback", "pause")
        if action == "control" and value in ("next", "restart"):
            raise RokuFailure("Roku doesn’t expose a verified YouTube next or restart command. Use YouTube’s player controls.")
        raise RokuFailure("That YouTube operation isn’t available on this Roku.")
