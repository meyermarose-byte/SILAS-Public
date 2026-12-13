from dataclasses import dataclass, field
from pathlib import Path
import json
import math
import os
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = Path(__file__).resolve().parent / "models"
BUNDLED_WAKE_MODEL = MODEL_DIR / "hey_silas.onnx"


def application_data():
    override = os.getenv("SILAS_DATA_HOME")
    if override:
        return Path(override)
    local = os.getenv("LOCALAPPDATA")
    if local:
        return Path(local) / "SILAS"
    xdg = os.getenv("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "silas"
    try:
        home = Path.home()
    except RuntimeError:
        return ROOT / ".silas-data"
    return home / ("AppData/Local/SILAS" if os.name == "nt" else ".local/share/silas")


@dataclass(frozen=True)
class Settings:
    groq_key: str = field(repr=False)
    fish_key: str = field(repr=False)
    chat_model: str = "openai/gpt-oss-120b"
    stt_model: str = "whisper-large-v3-turbo"
    fish_model: str = "s2.1-pro"
    reference_id: str = ""
    input_device: int | None = None
    diagnostics: bool = False
    field_log: bool = False
    fish_streaming: bool = False
    roku_ip: str = ""
    user_name: str = "Alex"
    user_name_spoken: str = "Alek"
    user_address: str = "Ma'am"

    output_device: int | None = None
    wake_model: str = ""
    wake_sound: str = ""
    wake_threshold: float = 0.5
    wake_silence: float = 0.9
    wake_wait: float = 4.0
    followup_wait: float = 15.0
    wake_level: float = 250.0
    creator_name: str = "SILAS developer"
    data_dir: Path | None = None
    memory_enabled: bool = True
    web_search: bool = True
    tavily_key: str = field(default="", repr=False)
    roku_routines: str = ""
    roku_input_aliases: str = ""
    roku_name: str = ""
    roku_device_aliases: str = ""
    roku_app_aliases: str = ""
    roku_volume_steps: tuple = (3, 1, 5)
    music_channel: str = "msedge"
    media_destination: str = "computer"
    roku_youtube_deep_link: bool = False
    roku_media_key_delay: float = .12
    confirm_navigation: bool = False

    @property
    def wake_phrase(self):
        return "Hey Silas" if Path(self.wake_model) == BUNDLED_WAKE_MODEL else "SILAS"

    @classmethod
    def load(cls):
        data_dir = application_data()
        stable_config = data_dir / ".env"
        load_dotenv(stable_config if stable_config.is_file() else ROOT / ".env", override=False)
        keys = [os.getenv(name, "").strip() for name in ("GROQ_API_KEY", "FISH_AUDIO_API_KEY")]
        if any(not key or key.startswith("your_") for key in keys):
            raise ValueError("Fill in both API keys (Groq and Fish Audio) in your SILAS .env file, then restart.")
        def device(name):
            value = os.getenv(name, "").strip()
            try:
                index = int(value) if value else None
                if index is not None and index < 0:
                    raise ValueError
                return index
            except ValueError:
                raise ValueError(f"{name} must be blank or a non-negative audio device number.") from None

        def number(name, default, minimum, maximum):
            try:
                value = float(os.getenv(name, str(default)))
                if math.isfinite(value) and minimum <= value <= maximum:
                    return value
            except ValueError:
                pass
            raise ValueError(f"{name} must be between {minimum} and {maximum}.")

        origin_file = data_dir / "config-origin.txt"
        origin = origin_file.read_text(encoding="utf-8").strip() if origin_file.is_file() else ""
        config_home = Path(os.getenv("SILAS_CONFIG_HOME") or origin or
                           (data_dir if stable_config.is_file() else ROOT))
        chat_model = os.getenv("GROQ_CHAT_MODEL", cls.chat_model)
        if chat_model == "llama-3.3-70b-versatile":
            chat_model = cls.chat_model

        def local_path(name):
            value = os.getenv(name, "").strip()
            if not value:
                return ""
            original = config_home / Path(value).expanduser()
            if original.is_file():
                return str(original)
            index = data_dir / "custom-audio" / "paths.json"
            if index.is_file():
                name = json.loads(index.read_text(encoding="utf-8")).get(str(original.resolve()))
                if name and (index.parent / name).is_file():
                    return str(index.parent / name)
            return str(original)

        flags = {}
        for env, field_name in [('SILAS_DIAGNOSTICS', 'diagnostics'), ('SILAS_FIELD_LOG', 'field_log'), ('SILAS_FISH_STREAMING', 'fish_streaming'),
                                ('SILAS_WAKE_ENABLED', 'wake_enabled'), ('SILAS_MEMORY', 'memory_enabled'),
                                ('SILAS_WEB_SEARCH', 'web_search'), ('SILAS_CONFIRM_NAVIGATION', 'confirm_navigation')]:
            value = os.getenv(env, '1' if field_name in ('wake_enabled', 'memory_enabled', 'web_search') else '0').strip().lower()
            if value not in ('0', '1', 'true', 'false'):
                raise ValueError(f'{env} must be 0, 1, true or false.')
            flags[field_name] = value in ('1', 'true')
        wake_enabled = flags.pop("wake_enabled")
        wake_model = local_path("SILAS_WAKE_MODEL") or str(BUNDLED_WAKE_MODEL)
        media_destination = os.getenv("SILAS_MEDIA_DESTINATION", "computer").strip().casefold()
        if media_destination not in ("computer", "tv"):
            raise ValueError("SILAS_MEDIA_DESTINATION must be computer or tv.")
        return cls(*keys, media_destination=media_destination,
                   roku_youtube_deep_link=os.getenv("SILAS_ROKU_YOUTUBE_DEEP_LINK", "0") == "1",
                   roku_media_key_delay=number("SILAS_ROKU_MEDIA_KEY_DELAY", .12, .05, .5), **flags, data_dir=data_dir,
                   roku_routines=os.getenv("SILAS_ROKU_ROUTINES", "").strip(),
                   roku_name=os.getenv("SILAS_ROKU_NAME", "").strip(),
                   roku_device_aliases=os.getenv("SILAS_ROKU_DEVICE_ALIASES", "").strip(),
                   roku_app_aliases=os.getenv("SILAS_ROKU_APP_ALIASES", "").strip(),
                   roku_volume_steps=tuple(int(number(f"SILAS_ROKU_VOLUME_{key}", default, 1, 20))
                                           for key, default in zip(("NORMAL", "SMALL", "LARGE"), (3, 1, 5))),
                   roku_input_aliases=os.getenv("SILAS_ROKU_INPUT_ALIASES", "").strip(),
                   music_channel=os.getenv("SILAS_MUSIC_CHANNEL", "msedge").strip(),
                   chat_model=chat_model,
                   tavily_key=os.getenv("TAVILY_API_KEY", "").strip(),
                   stt_model=os.getenv("GROQ_STT_MODEL", cls.stt_model),
                   fish_model=os.getenv("FISH_AUDIO_MODEL", cls.fish_model),
                   reference_id=os.getenv("FISH_AUDIO_REFERENCE_ID", cls.reference_id),
                   input_device=device("INPUT_DEVICE"),
                   output_device=device("OUTPUT_DEVICE"),
                   wake_model=wake_model if wake_enabled else "",
                   wake_sound=local_path("SILAS_WAKE_SOUND"),
                   wake_threshold=number("SILAS_WAKE_THRESHOLD", cls.wake_threshold, 0.01, 1),
                   wake_silence=number("SILAS_WAKE_SILENCE", cls.wake_silence, 0.2, 5),
                   followup_wait=number("SILAS_FOLLOWUP_WAIT", cls.followup_wait, 2, 45),
                   wake_wait=number("SILAS_WAKE_WAIT", cls.wake_wait, 1, 15),
                   wake_level=number("SILAS_WAKE_LEVEL", cls.wake_level, 1, 32767),
                   creator_name=os.getenv("SILAS_CREATOR_NAME", cls.creator_name).strip() or cls.creator_name,
                   roku_ip=os.getenv("SILAS_ROKU_IP", "").strip(),
                   user_name=os.getenv("SILAS_USER_NAME", cls.user_name).strip() or cls.user_name,
                   user_name_spoken=os.getenv("SILAS_USER_NAME_SPOKEN", cls.user_name_spoken).strip(),
                   user_address=os.getenv("SILAS_USER_ADDRESS", cls.user_address).strip())
