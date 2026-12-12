import os
from dotenv import load_dotenv

load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY") or os.getenv("api_key")
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
ALLOWED_API_HOSTS = {"openrouter.ai"}

# Fast chat model & vision-capable model via OpenRouter (override in .env if needed)
# Meta Muse Ember 1.1 is multimodal (text + image) and supports tool calling, so one model does both jobs.
CHAT_MODEL = os.getenv("CHAT_MODEL", "meta/muse-ember-1.1:free")
VISION_MODEL = os.getenv("VISION_MODEL", "meta/muse-ember-1.1:free")
# Tried automatically if the main model errors out (rate limit, model removed, etc.). Set empty to disable.
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "openrouter/free")
# Muse Ember is a reasoning model; "minimal" keeps voice replies fast. Set empty to omit the parameter.
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "minimal")

# Security & resource limits
MAX_INPUT_CHARS = 500
MAX_TOOL_ARG_CHARS = 300
MAX_HISTORY_MESSAGES = 20
MAX_OUTPUT_CHARS = 1500
MIN_REQUEST_INTERVAL_SEC = 1.0
MAX_REQUESTS_PER_MINUTE = 20
MAX_LLM_TOKENS = 400  # short replies = faster speech start

# Typing safety delay (lets target window keep/regain focus before SendInput)
TYPE_FOCUS_DELAY_SEC = 0.5

# Selected-text reading (copies the highlighted text, then restores your clipboard)
SELECTION_COPY_TIMEOUT_SEC = 0.8
MAX_SELECTION_CHARS = 1200

# Timers
MAX_TIMER_SEC = 24 * 60 * 60
MAX_ACTIVE_TIMERS = 5

# Screenshots
SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "XIBOTIX_Screenshots")

# Speech-to-text & continuous loop tuning (low-latency end-of-speech)
STT_LANGUAGE = os.getenv("STT_LANGUAGE", "en-IN")  # e.g. en-US, en-GB, hi-IN
STT_LISTEN_TIMEOUT_SEC = 7.0
STT_LISTEN_SLICE_SEC = 0.5
STT_OPERATION_TIMEOUT_SEC = 6.0
STT_PHRASE_TIME_LIMIT_SEC = 10
STT_AMBIENT_DURATION_SEC = 0.35
STT_PHRASE_THRESHOLD_SEC = 0.12
STT_PAUSE_THRESHOLD_SEC = 0.40
STT_NON_SPEAKING_DURATION_SEC = 0.20
STT_ENERGY_THRESHOLD_DEFAULT = 250
STT_ENERGY_THRESHOLD_MIN = 100
STT_ENERGY_THRESHOLD_MAX = 1500

# Text-to-speech
TTS_RATE = 190

# LLM history window sent per turn (system prompt + last N messages)
LLM_CONTEXT_MESSAGES = 6