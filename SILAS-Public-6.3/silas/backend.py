"""Shared assistant services with independent interaction state for each client."""
import json
import re
from time import monotonic
from threading import RLock

from .memory import Memory
from .providers import FishService, GroqService, desktop_intent
from .actions import APPS
from .command import DeviceReply, FollowupReply, command_text
from .personality import music_reply, roku_reply
from .research import EXPLICIT, SECRET, ResearchedReply, Source
from .roku import INPUTS, TURN_CANCEL, app_name, input_key, number
from .media import MediaSession
from .turn_plan import clauses, memory_instruction

CANCEL = re.compile(r"(?:no(?: thanks)?|cancel|stop|never mind|nevermind|that['’]?s all|that is all)[.!?]*", re.I)
NEW_TOPIC = re.compile(
    r"^(?:(?:could|can|would|will) you |please )?(?:recommend|suggest|tell me|explain|"
    r"who|what|when|where|why|how|is|are|did|do|should|thanks|thank you|good job|hello|hi)\b", re.I)

DELETION = re.compile(r"(?:forget \d{1,18}|delete (?:history|all memory))[.!?]*", re.I)


class Assistant:
    def __init__(self, settings):
        self.groq = GroqService(settings)
        self.fish = FishService(settings)
        self.memory = Memory(settings.data_dir / "memory.sqlite3", settings.memory_enabled,
                             (settings.groq_key, settings.fish_key, settings.tavily_key, settings.reference_id)) if settings.data_dir else None
        self.media = MediaSession(self.groq, self.memory)
        self.conversation = self.memory.conversation() if self.memory else None
        self.turn_lock = RLock()
        self.roku_action = None
        self.pending = None
        self.deadline = 0
        self.followup_wait = settings.followup_wait
        self.groq.diagnostic("roku_configuration", "configured" if settings.roku_ip else "missing")

    def mobile_session(self, conversation):
        session = object.__new__(Assistant)
        session.groq, session.fish, session.memory = self.groq, self.fish, self.memory
        session.turn_lock = self.turn_lock
        session.media = MediaSession(session.groq, session.memory)
        session.conversation = conversation
        session.followup_wait = self.followup_wait
        session.pending, session.deadline = None, 0
        session.roku_action = None
        return session

    def reply(self, history, text, *, confirm_delete=None, cancelled=None):
        with self.turn_lock:
            token = TURN_CANCEL.set(cancelled)
            try:
                if cancelled is not None and cancelled.is_set():
                    return DeviceReply("Cancelled.")
                return self._reply(history, text, confirm_delete=confirm_delete)
            finally:
                TURN_CANCEL.reset(token)

    def _reply(self, history, text, *, confirm_delete=None):
        command = command_text(text)
        self.groq.diagnostic("user_input", text)
        pending = self.pending if monotonic() < self.deadline else None
        self.pending = None
        self.deadline = 0
        if pending and CANCEL.fullmatch(command):
            self.end_followup()
            return DeviceReply("Very well.")
        if not command:
            return DeviceReply("I didn’t catch that. Could you say it again?")
        media_reply = None
        if not SECRET.search(command) and not any(
                key and key in command for key in (self.groq.settings.groq_key, self.groq.settings.fish_key,
                                                   self.groq.settings.tavily_key)):
            if not clauses(command):
                device_command = self.groq.roku.parse(command)
                if not device_command or device_command[0] == "launch":
                    media_reply = self.media.reply(command, pending)
        if self.memory and media_reply is None:
            deleting = bool(DELETION.fullmatch(command))
            if deleting and (confirm_delete is None or not confirm_delete(command)):
                return "Memory deletion cancelled."
            instruction = memory_instruction(command) or command
            split = clauses(command)
            # Unqualified "and" can be part of a note. Explicit sequencing
            # opts in to processing it as multiple steps.
            composite_note = split and re.search(r"\bthen\b", command, re.I)
            local = None if composite_note and instruction.casefold().startswith(("remember ", "recall ")) else (
                self.memory.command(instruction, allow_delete=deleting))
            if local is not None:
                return local
            notes = self.memory.notes(text, limit=4)
        else:
            notes = []
        answer = media_reply or (self.continue_action(pending, command) if pending else None)
        if answer is None and self.roku_action:
            clean = command.casefold().rstrip(".!?")
            more = re.fullmatch(r"another (.+)", clean)
            count = number(more[1]) if more else None
            if self.roku_action in ("VolumeUp", "VolumeDown") and count is not None:
                answer = self.groq.roku_turn((self.roku_action, count))
            elif clean == "mute it":
                answer = self.groq.roku_turn(("mute", True))
            elif clean in ("what about its volume", "what volume is it at", "is it muted"):
                answer = self.groq.roku_turn(("query", "audio-device"))
        if answer is None:
            routed_text = text
            if pending and pending[0] == "desktop":
                selection = re.sub(r"^(?:the )?", "", command.casefold().rstrip(".!?")).removesuffix(", please")
                if pending[1] and selection in ("yes", "yes please", "go ahead"):
                    routed_text = pending[1]
                elif selection.replace(" ", "_") in APPS or re.fullmatch(r"https://[^\s<>]+", command):
                    routed_text = "Open " + command
            if self.memory and clauses(command):
                answer = self.groq.reply(history, routed_text, notes=notes, memory=self.memory)
            else:
                answer = self.groq.reply(history, routed_text, notes=notes)
        self.roku_action = getattr(answer, "roku_action", None)
        if isinstance(answer, FollowupReply):
            self.pending = answer.pending
        if self.pending:
            self.activate_followup()
        self.groq.diagnostic("conversation_state", "awaiting " + self.pending[0] if self.pending else "complete")
        if self.memory:
            self.memory.save(text, answer, self.conversation)
        return answer

    def pending_seconds(self):
        if not self.pending:
            return 0
        return 120 if self.pending[0] == "youtube_keyboard" else self.followup_wait

    def activate_followup(self):
        if self.pending:
            self.deadline = monotonic() + self.pending_seconds()

    def end_followup(self):
        self.pending = None
        self.deadline = 0
        self.groq.diagnostic("conversation_state", "standby")

    def continue_action(self, pending, text):
        route, choices = pending
        clean = text.casefold().rstrip(".!?").strip()
        clean = re.sub(r",? please$", "", clean)
        # A new, complete request takes precedence over the prior question.
        if desktop_intent(text) or EXPLICIT.search(text) or NEW_TOPIC.search(text):
            return None
        from .music import parse_music
        request = self.groq.roku.parse(text)
        if parse_music(text) or (request and route not in ("roku_input", "roku_app")):
            return None
        ordinal = re.fullmatch(r"(?:the )?(first|second|third|fourth)(?: one| option| result)?", clean)
        index = ("first", "second", "third", "fourth").index(ordinal[1]) if ordinal else None
        if route == "roku_app":
            if request:
                return None
            selected = next((label for label in choices if app_name(label) == app_name(clean)), None)
            if selected is None and index is not None and index < len(choices):
                selected = choices[index]
            if selected:
                return self.groq.roku_turn(("launch", selected))
            return FollowupReply("Which Roku app? " + ", ".join(choices) + "?", pending)
        if route == "roku_input":
            if request and request[0] in INPUTS.values():
                key = request[0]
            elif request and request[0] != "playstation":
                return None
            elif request:
                return self.groq.reply([], text)
            else:
                key = input_key(clean, contextual=True) or next((key for key, label in choices if label.casefold() == clean), None)
                if key is None and index is not None and index < len(choices):
                    key = choices[index][0]
            if key:
                self.groq.diagnostic("selected_tool", "roku:" + key)
                result = self.groq.roku.execute(key)
                self.groq.diagnostic("tool_result", result)
                return roku_reply(result, self.groq.settings.user_address)
            return FollowupReply("Which HDMI input number would you like?", pending)
        if route == "music_result" and len(choices) == 1 and clean in ("yes", "go ahead"):
            index = 0
        if route == "music_result" and index is not None and index < len(choices):
            self.groq.diagnostic("selected_tool", "youtube_music:result")
            result = self.groq.music.execute("result", choices[index])
            self.groq.diagnostic("tool_result", result)
            return music_reply(result)
        if route in ("music", "music_result"):
            if re.fullmatch(r"(?:anything(?: you like)?|surprise me|you choose|yes(?: please)?)", clean):
                return self.groq.reply([], "Play something on YouTube Music")
            if not re.fullmatch(r"[\w .’'&+,:()!-]{1,120}", text) or len(text.split()) > 8:
                return None
            return self.groq.reply([], f"Play {text.rstrip('.!')} on YouTube Music")
        return None

    def recent(self):
        return self.memory.recent(self.conversation) if self.memory else []

    def recent_dialogue(self):
        for text, answer, provenance, sources in self.recent():
            if provenance == "external_sources":
                answer = ResearchedReply(answer, [Source(**source) for source in json.loads(sources)])
            elif provenance == "device_output":
                answer = DeviceReply(answer)
            yield text, answer

    def new_conversation(self):
        self.roku_action = None
        self.media.current = None
        self.end_followup()
        if self.memory:
            self.conversation = self.memory.new_conversation()

    def close(self):
        if self.groq.music:
            self.groq.music.close()
