import os
from dotenv import load_dotenv

def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY") or os.getenv("api_key")
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
ALLOWED_API_HOSTS = {"openrouter.ai"}

# Meta Muse Ember 1.1 is multimodal (text + image) and supports tool calling, so one model does both jobs.
CHAT_MODEL = os.getenv("CHAT_MODEL", "meta/muse-ember-1.1:free")
VISION_MODEL = os.getenv("VISION_MODEL", "meta/muse-ember-1.1:free")
# Tried automatically if the main model errors out (rate limit, model removed, etc.). Set empty to disable.
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "openrouter/free")
# Reasoning models are slow by default; "minimal" keeps voice replies fast. Set empty to omit the parameter.
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "minimal")

# Security & resource limits
MAX_INPUT_CHARS = 500
MAX_TOOL_ARG_CHARS = 300
MAX_HISTORY_MESSAGES = 20
MAX_OUTPUT_CHARS = 1500
MIN_REQUEST_INTERVAL_SEC = 1.0
MAX_REQUESTS_PER_MINUTE = 20
MAX_LLM_TOKENS = int(os.getenv("MAX_LLM_TOKENS", "400"))  # reasoning models spend part of this before they answer  # short replies = faster speech start

# ---- Guardrails --------------------------------------------------------------------
MAX_TOOL_STEPS_PER_TURN = 3          # hard cap on tool calls per spoken request
CONFIRM_MAX_RETRIES = 2              # unclear answers to a yes/no question before it is cancelled
CONFIRM_LISTEN_LIMIT_SEC = 5         # short phrase window while waiting for yes/no
CONFIRM_POST_TTS_SETTLE_SEC = 0.3
PENDING_ACTION_TTL_SEC = 60          # an unanswered confirmation expires
TAINT_TURNS = 2                      # after reading untrusted content, non-read tools need a "yes" for N turns
# HIGH_IMPACT tools always need a "yes". Add more tool names here to require it for them too.
# (These read private data and send it to a cloud model, so they ask first by default.)
CONFIRM_EXTRA_TOOLS = {"read_screen", "read_selection", "read_clipboard", "read_file", "summarize_file"}

# ---- Audit log (git-ignored) ----------------------------------------------------------
LOG_DIR = os.getenv("LEAF_LOG_DIR", os.path.join(BASE_DIR, "logs"))
AUDIT_LOG_FILE = os.path.join(LOG_DIR, "actions.jsonl")
AUDIT_LOG_MAX_BYTES = 2_000_000

# ---- Daily-use tools -------------------------------------------------------------------
DATA_DIR = os.getenv("LEAF_DATA_DIR", BASE_DIR)          # notes + reminders live here (git-ignored)
NOTES_FILE = os.path.join(DATA_DIR, "notes.txt")
REMINDERS_FILE = os.path.join(DATA_DIR, "reminders.json")
ROUTINES_FILE = os.getenv("LEAF_ROUTINES_FILE", os.path.join(BASE_DIR, "routines.json"))
MAX_REMINDERS = 20
MAX_REMINDER_DAYS = 30
MAX_ROUTINE_STEPS = 6
MAX_NOTE_CHARS = 300
MAX_NOTES_FILE_BYTES = 1_000_000
TYPE_FOCUS_DELAY_SEC = 0.5           # lets the target window keep/regain focus before SendInput
SELECTION_COPY_TIMEOUT_SEC = 0.8
MAX_SELECTION_CHARS = 1200
MAX_TIMER_SEC = 24 * 60 * 60
MAX_ACTIVE_TIMERS = 5
SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "LEAF_Screenshots")

# ---- WhatsApp (staged, never auto-sent) ---------------------------------------------------
CONTACTS_FILE = os.getenv("LEAF_CONTACTS_FILE", os.path.join(BASE_DIR, "contacts.json"))
WHATSAPP_MODE = os.getenv("WHATSAPP_MODE", "desktop")   # desktop = whatsapp:// app, web = https://wa.me
WHATSAPP_MAX_MESSAGE_CHARS = 500
WHATSAPP_STAGE_TTL_SEC = 120         # a staged draft expires if you don't confirm
WHATSAPP_FOCUS_TIMEOUT_SEC = 4.0
# Keys WhatsApp Desktop (Windows) uses to start a call from an open chat. Empty = never press anything:
# LEAF then only opens the chat and you click the call button yourself. Only ctrl/alt/shift + one letter allowed.
WHATSAPP_VOICE_CALL_KEYS = os.getenv("WHATSAPP_VOICE_CALL_KEYS", "ctrl+shift+c")
WHATSAPP_VIDEO_CALL_KEYS = os.getenv("WHATSAPP_VIDEO_CALL_KEYS", "ctrl+shift+v")

# ---- Files (only these folders inside your user profile are ever touched) ----------------------
FILE_FOLDER_NAMES = ("Downloads", "Documents", "Desktop", "Pictures")
MAX_FILE_SEARCH_DEPTH = 4
MAX_FILE_SEARCH_SCANNED = 6000
MAX_FILE_SEARCH_SECONDS = 2.5
MAX_FILE_READ_BYTES = 1_000_000      # bigger files are refused
MAX_FILE_SUMMARY_CHARS = 6000        # sent to the model for "summarize"

# ---- Speech ------------------------------------------------------------------------------
STT_LANGUAGE = os.getenv("STT_LANGUAGE", "en-IN")  # e.g. en-US, en-GB, hi-IN
STT_LISTEN_TIMEOUT_SEC = 7.0
STT_LISTEN_SLICE_SEC = 1.2
STT_PHRASE_TIME_LIMIT_SEC = 10
STT_CONFIRMATION_TIMEOUT_SEC = 9.0
STT_CONFIRMATION_SLICE_SEC = 0.3          # how often the yes/no wait checks Stop and the Yes/No buttons
STT_CONFIRMATION_PHRASE_THRESHOLD_SEC = 0.08   # default 0.3 s silently drops short words like "no"
STT_CONFIRMATION_ENERGY_RATIO = 1.25      # yes/no mic threshold = room noise x this (never below the noise)
STT_SHORT_AUDIO_PAD_SEC = 0.4             # silence added around one-word clips before Google hears them
STT_ALTERNATIVES = 5                      # how many Google guesses to consider for yes/no
STT_CONFIRMATION_PAUSE_THRESHOLD_SEC = 0.65
STT_CONFIRMATION_NON_SPEAKING_DURATION_SEC = 0.35
STT_AMBIENT_DURATION_SEC = 0.35
STT_PAUSE_THRESHOLD_SEC = 0.50
STT_NON_SPEAKING_DURATION_SEC = 0.30
STT_ENERGY_THRESHOLD_MIN = 75
STT_ENERGY_THRESHOLD_MAX = 4000
STT_DEBUG = os.getenv("STT_DEBUG", "").strip().lower() in {"1", "true", "yes"}
TTS_RATE = 190

# ---- Speed ---------------------------------------------------------------------------------
FAST_PATH = _env_bool("FAST_PATH", True)            # run simple commands locally, no model call
STREAM_REPLIES = _env_bool("STREAM_REPLIES", True)  # speak the first sentence while the rest is still coming
SHOW_TIMINGS = _env_bool("SHOW_TIMINGS", True)      # print where the time went after every reply
LLM_DEBUG = _env_bool("LLM_DEBUG", False)           # print what the model call did (empty replies, fallbacks)

# ---- Speech engines --------------------------------------------------------------------------
# Tried in order. "whisper" = faster-whisper on this PC (offline); "google" = free web recognizer.
STT_ENGINES = tuple(e.strip().lower() for e in os.getenv("STT_ENGINES", "whisper,google").split(",") if e.strip())
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")              # base = faster, small = more accurate
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
WHISPER_CPU_THREADS = int(os.getenv("WHISPER_CPU_THREADS", "0"))  # 0 = library default
WHISPER_LANGUAGES = tuple(l.strip().lower() for l in os.getenv("WHISPER_LANGUAGES", "en,hi,te,ja").split(",") if l.strip())
WHISPER_PROMPT = os.getenv(
    "WHISPER_PROMPT",
    "LEAF, WhatsApp, Chrome, Notepad, VS Code, open, close, minimize, maximize, volume, timer, reminder, note, yes, no, send, call, cancel.",
)
WHISPER_CONFIRM_PROMPT = "yes, no, send, call, cancel."
# Voice-switchable listening languages: name -> (Google code, Whisper code). "auto" = detect among WHISPER_LANGUAGES.
SPEECH_LANGUAGES = {
    "english": ("en-IN", "en"),
    "hindi": ("hi-IN", "hi"),
    "telugu": ("te-IN", "te"),
    "japanese": ("ja-JP", "ja"),
}
DEFAULT_SPEECH_LANGUAGE = os.getenv("DEFAULT_SPEECH_LANGUAGE", "auto").strip().lower()

# LLM history window sent per turn (system prompt + last N messages)
LLM_CONTEXT_MESSAGES = int(os.getenv("LLM_CONTEXT_MESSAGES", "4"))
