# XIBOTIX / JARVIS - Windows voice assistant

## Run
1. `python -m venv .venv` then `.venv\Scripts\activate`
2. `pip install -r requirements.txt`  (if PyAudio fails: `pip install pipwin` then `pipwin install pyaudio`)
3. Copy `.env.example` to `.env` and put your OpenRouter key in it
4. Models: both chat and screen reading default to `meta/muse-ember-1.1:free` (free on OpenRouter only until Dec 15, 2026), with `openrouter/free` as automatic fallback. Change `CHAT_MODEL`, `VISION_MODEL`, `FALLBACK_MODEL` in `.env`.
5. `python voicechat.py`  (or `python main.py`)
6. Click the orb or the Start button. Click again to stop.
7. Tests: `python -m unittest discover -s tests -t .`

## Things you can say
- Chat: "how's it going", "tell me a story", "explain recursion simply"
- Apps: "open chrome", "close brave browser", "close notepad", "minimize this", "maximize spotify", "restore calculator"
- Typing: "type hello how are you", then "press enter"
- Reading: "read my screen", "read my selected message" (highlight text in any app first)
- Info: "what time is it", "today's date", "battery level", "wikipedia black holes", "calculate 12 times 7"
- Media: "volume up", "mute", "pause", "next track"
- Extras: "set a timer for 10 minutes", "take a screenshot", "lock my pc", "search youtube lofi", "tell me a joke"
- Sleep: "go to sleep" / "bye"

## Security design
- API key lives only in `.env` (git-ignored); it is redacted from every spoken or printed reply.
- HTTPS-only, host allow-listed (openrouter.ai), redirects disabled, request timeouts, rate limit.
- Tool calls must be strict JSON from a fixed allow-list; unknown tools or extra keys are rejected.
- Tool calls execute as soon as the assistant understands the requested action; there is no separate
  spoken permission prompt. Existing tool allow-lists and argument validation still apply.
- Apps: fixed allow-list, `shell=False`, resolved absolute paths. No PowerShell/cmd access.
- Keys: only a small allow-list (enter, tab, arrows, ctrl+a/c/v/x/z/y/s/f...). No Alt+F4, no Win combos.
- Screen, selected text, Wikipedia and file listings are wrapped as untrusted data so text inside them
  cannot give the assistant orders. Passwords/tokens are redacted from what is read aloud.
- Calculator is an AST whitelist (no eval).

## Privacy note
"Read screen" sends a screenshot to the OpenRouter vision model, and "read selection" keeps the text in the
chat history sent to the chat model. Don't use them while sensitive things are on screen.