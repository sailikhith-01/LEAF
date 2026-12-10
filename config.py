import os
from dotenv import load_dotenv

load_dotenv()

OPENROUTER_API_KEY = os.getenv("api_key") or os.getenv("OPENROUTER_API_KEY")
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

# Fast chat model & vision-capable model via OpenRouter
CHAT_MODEL = "nvidia/nemotron-3.5-lightning:free"
VISION_MODEL = "google/gemini-3-flash-preview"

# Clap detector tuning (adjust based on your mic sensitivity)
SAMPLE_RATE = 16000
CLAP_THRESHOLD = 0.35      # Peak amplitude (0.0 - 1.0)
CLAP_COOLDOWN_SEC = 1.2    # Ignore echoes right after a clap