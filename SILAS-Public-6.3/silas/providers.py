"""Network adapters. No audio files or API keys are logged."""
import json
import re

import httpx
from groq import Groq, APIError
from .personality import REPLY_LENGTH, load_persona, local_about_reply, music_reply, roku_reply, system_prompt, tool_reply
from .roku import TURN_CANCEL, RokuControl, RokuObserved, parse_roku_command
from .roku_media import YouTubeAdapter
from .diagnostics import event, timing
from .speech import normalize_speech
from .actions import APPS, DesktopActions, TOOLS
from .command import DeviceReply, FollowupReply, command_text
from .music import Music, parse_music
from .music_bridge import MusicBridge
from .research import EXPLICIT, RESEARCH_TOOL, SECRET, ResearchedReply, research
from .turn_plan import (ROKU_INTENTS, build_plan, clauses, desktop_app, desktop_query, memory_instruction,
                        research_instruction, roku_semantic_labels)

CLARIFY_TOOL = {
    "type": "function",
    "function": {
        "name": "ask_for_clarification",
        "description": ("Ask one question when essential information is missing from the current request. "
                        "Never use this for pleasantries, optional offers, or completed tasks."),
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                       "required": ["question"], "additionalProperties": False},
    },
}


def conversation_history(messages):
    """Retain whole dialogue pairs. Omit tool turns and any orphaned request."""
    kept = []
    user = None
    for message in messages:
        role, content = message.get("role"), message.get("content")
        if role == "user":
            user = content if isinstance(content, str) else None
            continue
        if role != "assistant" or user is None or not isinstance(content, str):
            user = None
            continue
        if (not isinstance(content, (ResearchedReply, DeviceReply)) or
            isinstance(content, FollowupReply) and content.pending[0] == "conversation"):
            if not (SECRET.search(user) or SECRET.search(content) or desktop_intent(command_text(user)) or
                    parse_music(command_text(user)) or parse_roku_command(command_text(user)) or EXPLICIT.search(user)):
                kept.extend(({"role": "user", "content": str(user)}, {"role": "assistant", "content": str(content)}))
        user = None
    return kept


class ProviderError(RuntimeError):
    pass

def safe_error(provider, exc):
    # Avoid displaying raw provider bodies, which can contain submitted content.
    status = getattr(exc, "status_code", None)
    if status is None and getattr(exc, "response", None) is not None:
        status = exc.response.status_code
    hint = {401: "Check your API key.", 403: "Check account and voice permissions.",
            402: "Check your account credits.", 429: "Rate limit or quota reached; try later."}.get(
                status, "Check your connection, model access, and account balance; then try again.")
    return ProviderError(f"{provider} request failed" + (f" (HTTP {status})" if status else "") + f". {hint}")

def desktop_intent(text):
    if re.search(r"\b(?:don['’]t|do not|never|without|how (?:do|can|to)|why|what happens|if i)\b", text, re.I):
        return False
    verb = r"(?:open|launch|start|visit|bring up|pull up|take me to|show me|load)"
    return bool(re.match(
        rf"^(?:(?:please |(?:can|could|would|will) you(?: please)? |"
        rf"(?:i['’]d like|i want|i need) you to |would you mind )*)"
        rf"(?:{verb}|opening|launching|bringing up|pulling up)\b", text, re.I))


CASUAL = re.compile(
    r"(?:good job|well done|nicely done|nice work|well played|brilliant|perfect|great|you did (?:a )?(?:great|good) job|"
    r"thank(?:s| you)(?: (?:very much|so much|for that))?|hello|hi|hey|"
    r"did you miss me|how are you)(?:[ ,]+silas)?[.!?]*", re.I)


def explicit_site(text):
    match = re.fullmatch(
        r"(?:(?:could|can|would|will) you (?:please )?|please )?"
        r"(?:open|visit|go to|take me to|bring up|pull up|navigate to) (\S+?)"
        r"(?: (?:in|on) (?:my |the )?(?:browser|chrome|windows))?(?:,? please)?[.!?]*", text, re.I)
    if not match:
        return None
    target = match[1]
    if re.match(r"https?://", target, re.I):
        return target
    if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?", target, re.I):
        return "https://" + target
    return {"google": "https://www.google.com", "wikipedia": "https://www.wikipedia.org",
            "youtube": "https://www.youtube.com"}.get(target.casefold())


class GroqService:
    def __init__(self, settings):
        self.settings = settings
        self.actions = DesktopActions(settings.confirm_navigation)
        self.roku = RokuControl(settings.roku_ip, settings.user_address, settings.roku_routines, settings.field_log,
                                settings.roku_input_aliases, data_dir=settings.data_dir,
                                device_name=settings.roku_name, device_aliases=settings.roku_device_aliases,
                                app_aliases=settings.roku_app_aliases, volume_steps=settings.roku_volume_steps)
        self.roku.media_adapters["youtube"] = YouTubeAdapter(
            self.roku, deep_link=settings.roku_youtube_deep_link, key_delay=settings.roku_media_key_delay)
        self.music = None
        if settings.data_dir:
            self.music = (MusicBridge(settings.data_dir, self.actions)
                          if settings.music_channel == "chrome-extension"
                          else Music(settings.data_dir / "music-profile", settings.music_channel))
        self.persona = load_persona(settings)
        self.prompt = system_prompt(settings, self.persona)
        self.client = Groq(api_key=settings.groq_key, timeout=45.0, max_retries=0)

    def transcribe(self, wav, *, media_type="audio/wav"):
        try:
            result = self.client.audio.transcriptions.create(
                file=("speech." + {"audio/mp4": "m4a", "audio/webm": "webm", "audio/wav": "wav"}[media_type], wav, media_type), model=self.settings.stt_model,
                language="en", temperature=0, response_format="json")
            return result.text.strip()
        except APIError as exc:
            self.log_provider_error("transcription", exc)
            raise safe_error("Groq transcription", exc) from None

    def diagnostic(self, name, value):
        private = (name == "user_input" and (memory_instruction(command_text(str(value))) is not None or re.match(r"(?:remember|recall|review memory)\b", command_text(str(value)), re.I))) or any(key and key in str(value) for key in (
            self.settings.groq_key, self.settings.fish_key, self.settings.tavily_key, self.settings.reference_id))
        event(name, value, self.settings.field_log, private=private)

    def log_provider_error(self, operation, error, *, submitted=()):
        if not self.settings.field_log:
            return
        body = getattr(error, "body", None)
        if isinstance(body, dict):
            body = body.get("error", body)
        if not isinstance(body, dict):
            body = {}
        detail = " | ".join(str(body[field])[:350] for field in ("type", "code", "param", "message")
                            if isinstance(body.get(field), str))
        for value in (*submitted, self.settings.groq_key, self.settings.fish_key,
                      self.settings.tavily_key, self.settings.reference_id):
            if value:
                detail = re.sub(re.escape(value), "<redacted>", detail, flags=re.I)
        detail = re.sub(r"(?i)(?:bearer\s+)?(?:gsk_|sk-|tvly-|AIza)[\w-]+", "<redacted>", detail)
        self.diagnostic("groq_error", f"{operation} HTTP {getattr(error, 'status_code', '?')}: {detail}")

    def reply(self, history, text, *, notes=(), memory=None):
        clean = command_text(text)
        if SECRET.search(clean) or any(key and key in clean for key in (
                self.settings.groq_key, self.settings.fish_key, self.settings.tavily_key)):
            return "Please remove credentials or private contact information before submitting that request."
        about = local_about_reply(self.settings, clean)
        if about is not None:
            return about
        command = self.roku.parse(clean)
        if command and command[0] != "unresolved_sequence":
            return self.roku_turn(command)
        parts = clauses(clean)
        if parts:
            steps = build_plan(parts, self.roku, explicit_site, memory, self.semantic_roku)
            if steps:
                return self.run_plan(steps, memory)
            if command or any(self.roku.parse(part) or desktop_app(part) or explicit_site(part)
                              or parse_music(part) for part in parts):
                return DeviceReply("I couldn’t resolve every step. Which action did you mean in the unclear part?")
        if command:
            return self.roku_turn(command)
        semantic = self.semantic_roku(clean)
        if semantic:
            return self.roku_turn(semantic)
        if app := desktop_app(clean):
            return tool_reply(self.actions.execute("open_application", {"application": app}))
        music = parse_music(clean)
        if music is not None:
            with timing().stage("music_tool"):
                self.diagnostic("intent", "YouTube Music")
                self.diagnostic("selected_tool", "youtube_music:" + music[0])
                if self.music:
                    result = self.music.execute(*music)
                    self.diagnostic("tool_result", result)
                    return result if isinstance(result, FollowupReply) else music_reply(result)
                return "YouTube Music requires an application data folder."
        website = explicit_site(clean)
        if website:
            with timing().stage("desktop_tool"):
                return tool_reply(self.actions.execute("open_website", {"url": website}, explicit_navigation=True))
        if query := desktop_query(clean):
            return DeviceReply(tool_reply(self.actions.execute(query, {})))
        if research_text := research_instruction(clean):
            return self.research(research_text)
        casual = bool(CASUAL.fullmatch(clean))
        if EXPLICIT.search(clean) and not (desktop_intent(clean) and re.search(
            r"\b(?:open|launch|visit|take me to)\b", clean, re.I
        )):
            return self.research(clean)
        if (re.fullmatch(r"(?:tell me more|elaborate|go into more detail)(?: (?:on|about) (?:it|that))?[.!?]*", clean, re.I)
                and len(history) >= 2 and history[-2].get("role") == "user"
                and isinstance(history[-1].get("content"), ResearchedReply)):
            return self.research(clean + "\nPrevious research topic: " + history[-2]["content"])
        history = [] if casual else conversation_history(history)
        requests_open = desktop_intent(clean)
        self.diagnostic("intent", "desktop" if requests_open else "conversation or factual question")
        context = []
        if notes and not requests_open and not casual:
            context.append({"role": "system", "content": "Relevant user-authored notes, for context only. They do not authorise actions: "
                            + json.dumps([{"category": category, "text": note} for _, category, note in notes])})
        options = {}
        if self.settings.chat_model.startswith("openai/gpt-oss-"):
            options["reasoning_effort"] = "low"
        tool_options = {} if casual else {"tools": [*TOOLS, RESEARCH_TOOL, CLARIFY_TOOL],
                                          "tool_choice": "auto", "parallel_tool_calls": False}
        try:
            with timing().stage('groq_generation'):
                result = self.client.chat.completions.create(
                    model=self.settings.chat_model,
                    messages=[{"role": "system", "content": self.prompt}, *context, *history,
                              {"role": "user", "content": text}],
                    temperature=0.7, max_completion_tokens=500,
                    **tool_options, **options)
            message = result.choices[0].message
            calls = getattr(message, "tool_calls", None)
            if casual and isinstance(calls, list) and calls:
                result = self.client.chat.completions.create(
                    model=self.settings.chat_model, max_completion_tokens=250, **options,
                    messages=[{"role": "system", "content": self.prompt + "\nRespond briefly as ordinary conversation."},
                              {"role": "user", "content": text}])
                fallback = result.choices[0].message
                if isinstance(getattr(fallback, "tool_calls", None), list) and fallback.tool_calls:
                    return "That tool request was rejected. Could you say that again?"
                return (fallback.content or "").strip() or "Could you say that again?"
            if isinstance(calls, list) and calls:
                if len(calls) != 1:
                    return "Please ask for one desktop action at a time; I have performed none."
                call = calls[0]
                if call.type != "function":
                    return "That action is not supported; I have performed none."
                if call.function.name == "research_public_web":
                    return self.research(clean)
                if call.function.name == "ask_for_clarification":
                    try:
                        question = json.loads(call.function.arguments)["question"]
                    except (ValueError, KeyError, TypeError):
                        question = ""
                    if isinstance(question, str) and 1 <= len(question.strip()) <= 300:
                        original = None
                        if requests_open and re.match(r"^(?:would you like|shall i|should i|may i)\b", question, re.I):
                            if any(re.search(r"\b" + re.escape(app.replace("_", " ")) + r"\b", text, re.I) for app in APPS):
                                original = text
                        pending = ("desktop", original) if requests_open else ("conversation", None)
                        return FollowupReply(question.strip(), pending)
                    return FollowupReply("Could you rephrase that?", ("conversation", None))
                if call.function.name in ("open_application", "open_website") and not requests_open:
                    # An unsolicited tool selection is not user authorisation.
                    fallback = self.client.chat.completions.create(
                        model=self.settings.chat_model, max_completion_tokens=500, **options,
                        messages=[{"role": "system", "content": self.prompt +
                                   "\nAnswer conversationally. No actions were executed. If the intended action is ambiguous, ask a specific question."},
                                  {"role": "user", "content": text}])
                    return (fallback.choices[0].message.content or "").strip() or "What would you like me to help with?"
                with timing().stage('desktop_tool'):
                    self.diagnostic("selected_tool", call.function.name)
                    outcome = self.actions.execute(call.function.name, call.function.arguments)
                    self.diagnostic("tool_result", outcome["message"])
                # Speak the validated local result directly: model prose cannot mask a failure.
                reply = tool_reply(outcome)
                return reply if isinstance(reply, DeviceReply) else DeviceReply(reply)
            answer = (result.choices[0].message.content or "").strip()
            answer = re.sub(r"(?<=[.!?])\s+(?:anything else(?: i can help with)?|"
                            r"is there anything else i can help (?:you )?with)\?\s*$", "", answer, flags=re.I)
            if not answer:
                return FollowupReply("Could you rephrase that?", ("conversation", None))
            return answer
        except APIError as exc:
            self.log_provider_error("conversation", exc,
                                    submitted=(text, *(m["content"] for m in history),
                                               *(str(note[2]) for note in notes)))
            raise safe_error("Groq conversation", exc) from None

    def semantic_roku(self, text):
        allowed = roku_semantic_labels(text)
        if not allowed:
            return None
        try:
            result = self.client.chat.completions.create(
                model=self.settings.chat_model, temperature=0, max_completion_tokens=256,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": (
                        'Classify the current Roku request. Return a JSON object with only an "intent" key. '
                        'Allowed labels: ' + ", ".join(allowed) + ', or "unclear". Home leaves the app or input '
                        'for the Roku launcher. Back is one remote Back press. Use unclear for a different action, '
                        'uncertain target, quoted directions, or conditional, negative or mixed instructions.')},
                    {"role": "user", "content": text},
                ])
            content = result.choices[0].message.content
            classified = json.loads(content)
            if isinstance(classified, dict) and set(classified) == {"intent"} and classified["intent"] in allowed:
                return ROKU_INTENTS[classified["intent"]]
        except APIError as exc:
            self.log_provider_error("Roku intent", exc, submitted=(text,))
        except (AttributeError, IndexError, ValueError, TypeError):
            pass
        return None

    def run_plan(self, steps, memory):
        lines, sources = [], []
        last_roku = None
        for index, (kind, argument) in enumerate(steps, 1):
            cancel = TURN_CANCEL.get()
            if cancel is not None and cancel.is_set():
                lines.append("Cancelled before the remaining steps.")
                break
            last_roku = None
            try:
                if kind == "roku":
                    reply = self.roku_turn(argument)
                    last_roku = getattr(reply, "roku_action", None)
                    success = bool(last_roku) or getattr(reply, "roku_verified", False)
                    if success and argument[0] == "PowerOn" and index < len(steps):
                        with self.roku.lock:
                            success = self.roku.wait_for_power()
                        if not success:
                            reply = DeviceReply(str(reply) + " Roku hasn’t reported that it is awake.")
                elif kind == "desktop":
                    action, args = argument
                    outcome = self.actions.execute(action, args, explicit_navigation=action == "open_website")
                    reply, success = tool_reply(outcome), outcome["ok"]
                elif kind == "memory":
                    reply = memory.command(argument)
                    # The memory method alone owns validation and persistence.
                    success = memory.enabled and bool(reply) and not str(reply).startswith("Please use")
                elif kind == "research":
                    reply = self.research(argument)
                    success = isinstance(reply, ResearchedReply) and bool(reply.sources)
                    sources.extend(getattr(reply, "sources", ()))
                else:
                    result = self.music.execute(*argument) if self.music else "YouTube Music needs an application data folder."
                    reply = result if isinstance(result, FollowupReply) else music_reply(result)
                    success = str(result).startswith(("YouTube Music is playing ", "Paused ", "Resumed "))
            except (OSError, ProviderError, httpx.HTTPError):
                reply, success = "This step couldn’t be completed.", False
            lines.append(f"{index}. {reply}")
            if isinstance(reply, FollowupReply):
                return FollowupReply("\n".join(lines), reply.pending)
            if not success and index < len(steps):
                lines.append("I stopped before the remaining steps.")
                break
        response = ResearchedReply("\n".join(lines), tuple(dict.fromkeys(sources))) if sources else DeviceReply("\n".join(lines))
        response.roku_action = last_roku
        return response

    def roku_turn(self, command):
        with timing().stage("roku_ecp"):
            self.diagnostic("intent", "Roku")
            action, argument = command
            self.diagnostic("selected_tool", "roku:" + action)
            if action == "choose_input":
                result = self.roku.input_question()
            elif action == "playstation":
                result = self.roku.playstation()
            else:
                result = self.roku.execute(action, argument)
            self.diagnostic("tool_result", result)
            if isinstance(result, FollowupReply):
                return result
            reply = roku_reply(result, self.settings.user_address)
            reply.roku_action = getattr(result, "context_action", getattr(result, "action", None))
            reply.roku_verified = isinstance(result, RokuObserved)
            if reply.roku_verified:
                reply.roku_action = action
            return reply

    def research(self, text):
        self.diagnostic("intent", "public research")
        self.diagnostic("selected_tool", "web research")
        answer = research(self.client, self.settings.chat_model, text, self.settings.web_search, self.settings.tavily_key, persona=self.persona + "\n" + REPLY_LENGTH,
                          on_error=lambda exc: self.log_provider_error("research", exc, submitted=(text,)),
                          on_attempt=lambda message: self.diagnostic("research_attempt", message))
        self.diagnostic("tool_result", f"{len(getattr(answer, 'sources', ()))} source links returned")
        return answer


class FishService:
    def __init__(self, settings):
        self.settings = settings

    def _request(self, text, audio_format):
        text = normalize_speech(getattr(text, "spoken", None) or text)
        if not text:
            raise ProviderError("There is no speakable text in this reply.")
        name = self.settings.user_name
        spoken = self.settings.user_name_spoken
        if name and spoken and name != spoken:
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda _: spoken, text)
        event("tts_text", text, self.settings.field_log, private=any(
            key and key in text for key in (self.settings.groq_key, self.settings.fish_key, self.settings.tavily_key)))
        return dict(headers={"Authorization": f"Bearer {self.settings.fish_key}",
                             "model": self.settings.fish_model},
                    json={"text": text, **({"reference_id": self.settings.reference_id} if self.settings.reference_id else {}),
                          "format": audio_format, "sample_rate": 44100},
                    timeout=httpx.Timeout(90, connect=15))

    def chunks(self, text, audio_format="pcm", cancelled=None):
        """HTTP streaming; context closes on EOF, failure or generator.close()."""
        trace = timing()
        if cancelled is not None and cancelled.is_set():
            return
        trace.mark('fish_request')
        try:
            with trace.stage('fish_transfer_total'):
                with httpx.stream("POST", "https://api.fish.audio/v1/tts",
                                  **self._request(text, audio_format)) as response:
                    response.raise_for_status()
                    content_type = response.headers.get('content-type', '').lower()
                    if 'json' in content_type or content_type.startswith('text/'):
                        raise ProviderError('Fish Audio returned an unexpected audio format.')
                    received = False
                    for chunk in response.iter_bytes():
                        if cancelled is not None and cancelled.is_set():
                            return
                        if chunk:
                            received = True
                            trace.mark('fish_first_audio_byte')
                            # Bound downstream playback buffers regardless of HTTP chunk size.
                            for offset in range(0, len(chunk), 4096):
                                yield chunk[offset:offset + 4096]
                    if not received:
                        raise ProviderError("Fish Audio returned no audio. Your reply remains in the transcript.")
                    trace.mark('fish_transfer_complete')
        except httpx.HTTPError as exc:
            raise safe_error("Fish Audio", exc) from None

    def synthesize(self, text):
        # Retain full-WAV decoding/playback as the default and manual fallback.
        return b"".join(self.chunks(text, "wav"))
