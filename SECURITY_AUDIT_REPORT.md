# Security Audit Report — XIBOTIX (J.A.R.V.I.S. Voice Assistant)

**Audit Date:** 2026-12-10  
**Target Workspace:** `c:\codes\XIBOTIX`  
**Scope:** Full source code, configuration, dependencies, LLM integration, tool execution, vision pipeline, audio I/O, and desktop UI.

---

## 1. Project Architecture Overview

XIBOTIX is a local Windows desktop voice-activated AI assistant (`J.A.R.V.I.S.`) built in Python (`3.14.7`) with a `customtkinter` UI and OpenRouter LLM/vision integration:

- **Entrypoint & Event Loop ([voicechat.py](file:///c:/codes/XIBOTIX/voicechat.py)):** Launches `JarvisUI` on the main thread and `agent_loop` on a daemon background thread. `wait_for_clap` blocks on the microphone stream until a sharp transient impulse is detected, then `listen_once` records up to two voice turns per wake cycle, sends transcribed text to `JarvisAgent.ask()`, and outputs responses via `speak()` and the GUI chat box.
- **UI Layer ([ui/overlay_ui.py](file:///c:/codes/XIBOTIX/ui/overlay_ui.py)):** Always-on-top `customtkinter.CTk` window (`JarvisUI`) displaying status badges and a read-only chat transcript (`CTkTextbox`).
- **Audio Pipeline ([audio/clap_detector.py](file:///c:/codes/XIBOTIX/audio/clap_detector.py), [audio/stt.py](file:///c:/codes/XIBOTIX/audio/stt.py), [audio/tts.py](file:///c:/codes/XIBOTIX/audio/tts.py)):**
  - `wait_for_clap`: Monitors microphone amplitude/RMS via `sounddevice.InputStream` and `numpy`.
  - `listen_once`: Captures speech via `SpeechRecognition` (`sr.Microphone`) and transcribes using Google Web Speech (`recognizer.recognize_google`).
  - `speak`: Speaks responses locally using `pyttsx3` protected by `_tts_lock`.
- **LLM Agent Core ([agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [security.py](file:///c:/codes/XIBOTIX/security.py)):** `JarvisAgent` maintains conversation history, calls OpenRouter (`OPENROUTER_CHAT_URL`), parses JSON tool-call responses (`{"tool": ..., "arg": ...}`), enforces confirmation and validation gates, and dispatches to local tools.
- **Local Tools ([tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py)):** Implements `open_app`, `web_search`, `get_time_now`, `get_wiki_summary`, `tell_joke`, and `list_desktop_files`.
- **Vision Pipeline ([vision/screen_reader.py](file:///c:/codes/XIBOTIX/vision/screen_reader.py)):** Captures the primary monitor via `mss`, resizes with `Pillow`, base64-encodes a PNG data URL, and sends it to OpenRouter `VISION_MODEL` (`google/gemini-3-flash-preview`).
- **Configuration & Packaging ([config.py](file:///c:/codes/XIBOTIX/config.py), [requirements.txt](file:///c:/codes/XIBOTIX/requirements.txt), [.gitignore](file:///c:/codes/XIBOTIX/.gitignore)):** Loads `OPENROUTER_API_KEY` from `.env` via `python-dotenv` and defines model/audio/security settings.

*Note on unused surface:* The application has no HTTP server, no database, and no multi-user web endpoints (SQL/NoSQL injection, web XSS/CSRF, and multi-tenant server session hijacking are not applicable in the current local desktop architecture).

---

## 2. Security Audit Methodology

1. **Full Static Inspection:** Read every source, configuration, test, and dependency file in the repository (`git ls-files` and untracked files; `.env` content was intentionally never read or printed).
2. **Dependency & Library Inspection:** Verified installed package versions (`pip list`) and inspected third-party behavior (`wikipedia.wikipedia._wiki_request` and `API_URL`).
3. **Threat Modeling (AI Agent + Desktop Backend):** Evaluated prompt injection (direct & indirect), tool-argument validation, privilege/execution boundaries, secret handling, network transport security (TLS, redirects, timeouts), privacy/data leakage, and resource exhaustion.
4. **Controlled Local Attack Simulation:** Executed non-destructive mocked tests (`audit_baseline.py` in scratch and `unittest` cases) against the baseline code before fixes, then verified every scenario again after implementing fixes.

---

## 3. Vulnerabilities Discovered & Severity Classification

| ID | Severity | Category | Vulnerability | Affected File(s) |
|---|---|---|---|---|
| **V-01** | **High** | AI Agent / Execution | Unconfirmed execution of sensitive local & cloud-exfiltrating tools (`read_screen`, `open_app`, `list_desktop`) | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [vision/screen_reader.py](file:///c:/codes/XIBOTIX/vision/screen_reader.py) |
| **V-02** | **High** | Backend / OS Execution | `subprocess.Popen(cmd, shell=True)` and unqualified executable resolution (CWD/`PATH` hijack risk) | [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py) |
| **V-03** | **High** | AI Agent / Prompt Injection | Untrusted external tool outputs (`read_screen`, `wikipedia`, `list_desktop`) stored directly as `"role": "assistant"` in conversation history | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py) |
| **V-04** | **High** | Transport / Dependency | `wikipedia` library uses plaintext `http://en.wikipedia.org/w/api.php` with no `timeout` (MITM tampering + hanging thread DoS) | [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py) |
| **V-05** | **Medium** | AI Agent / Input Validation | Missing JSON schema, key allowlist, and string type validation on LLM-supplied `tool` / `arg` (crashes with `AttributeError` on non-string `arg`) | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py) |
| **V-06** | **Medium** | Backend / URL Injection | `web_search` used `.replace(" ", "+")` without URL encoding (`quote_plus`) or engine allowlisting, enabling query-parameter/fragment injection | [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py) |
| **V-07** | **Medium** | Data & Privacy / Error Handling | Raw exception details (`f"Sorry boss, I ran into an error: {e}"`, `Failed to open ...: {e}`), plus unredacted API keys/system prompt fragments in outputs | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py), [audio/stt.py](file:///c:/codes/XIBOTIX/audio/stt.py), [audio/tts.py](file:///c:/codes/XIBOTIX/audio/tts.py) |
| **V-08** | **Medium** | Data & Privacy | `list_desktop_files` exposed hidden/sensitive files (`.env`, `.pem`, `.key`, `desktop.ini`) to LLM history and TTS | [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py) |
| **V-09** | **Medium** | AI Agent / Resource Limits | No input length cap, unbounded `self.history` growth, and no rate limiting on LLM/API calls | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [config.py](file:///c:/codes/XIBOTIX/config.py) |
| **V-10** | **Medium** | API / SSRF & Redirects | OpenRouter `requests.post` lacked HTTPS/host validation and `allow_redirects=False`; `CHAT_MODEL` in `config.py` was ignored in favor of hardcoded `"meta/muse-ember-1.1:free"` | [agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [vision/screen_reader.py](file:///c:/codes/XIBOTIX/vision/screen_reader.py) |
| **V-11** | **Low** | Audio / UI / Thread Safety | `wait_for_clap` did not honor `stop_event`; `JarvisUI` lacked closed-window guards on `self.after(0, ...)`; `voicechat.py` matched `"exit"` by substring and lacked loop exception handling | [audio/clap_detector.py](file:///c:/codes/XIBOTIX/audio/clap_detector.py), [ui/overlay_ui.py](file:///c:/codes/XIBOTIX/ui/overlay_ui.py), [voicechat.py](file:///c:/codes/XIBOTIX/voicechat.py) |
| **V-12** | **Low** | Infrastructure / Packaging | `requirements.txt` used unbounded `>=` dependencies; `.gitignore` only excluded `.env` (missing key/log/cache patterns) | [requirements.txt](file:///c:/codes/XIBOTIX/requirements.txt), [.gitignore](file:///c:/codes/XIBOTIX/.gitignore) |
| **V-13** | **Informational** | Physical / Privacy | Unauthenticated acoustic wake (any loud sound or speaker playback triggers listening) and audio sent to Google's public Web Speech API via `recognize_google` | [audio/clap_detector.py](file:///c:/codes/XIBOTIX/audio/clap_detector.py), [audio/stt.py](file:///c:/codes/XIBOTIX/audio/stt.py) |

---

## 4. Evidence & Exploitation Scenarios

- **V-01 (Unconfirmed `read_screen` / `open_app`):** In the baseline `JarvisAgent.ask()`, if a user or indirect prompt injection induced `{"tool": "read_screen", "arg": "extract secrets"}`, `capture_screen_base64()` immediately screenshotted the primary monitor and transmitted it to OpenRouter without asking the user.
- **V-02 (`shell=True` Execution):** [tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py) called `subprocess.Popen(cmd, shell=True)` and resolved `"notepad.exe"` / `"code"` through `cmd.exe` and `PATH`/CWD lookup.
- **V-03 (Indirect Prompt Injection Persistence):** Tool outputs from `read_screen` (arbitrary on-screen text) were appended directly as `{"role": "assistant", "content": tool_result}` in `self.history`, allowing malicious text on screen to impersonate prior assistant commitments on the next turn.
- **V-04 (Plaintext Wikipedia HTTP):** Inspection of `wikipedia==1.4.0` confirmed `wikipedia.wikipedia.API_URL == "http://en.wikipedia.org/w/api.php"` and `requests.get(API_URL, params=params, headers=headers)` with no `timeout` parameter.
- **V-05 (Type Confusion Crash):** Passing `{"tool": "open_app", "arg": ["calc"]}` crashed `app_name.lower()` and returned `"Sorry boss, I ran into an error: 'list' object has no attribute 'lower'"`.
- **V-06 (URL Parameter Injection):** `web_search("hello&udm=14#frag", "google")` produced `https://www.google.com/search?q=hello&udm=14#frag` with unencoded `&` and `#`.

---

## 5. Fixes Implemented

1. **Centralized Security Utilities ([security.py](file:///c:/codes/XIBOTIX/security.py)):**
   - Added `sanitize_text()` / `strip_control_chars()` to enforce string types, strip ASCII control characters, and enforce length bounds.
   - Added `redact_secrets()` to mask `OPENROUTER_API_KEY` and common token patterns (`sk-or-v1-...`, `sk-...`, `Bearer ...`, `AIza...`, `ghp_...`).
   - Added `validate_https_url()` requiring `https://` and host allowlisting (`ALLOWED_API_HOSTS = {"openrouter.ai"}`).
   - Added `wrap_untrusted_content()` to fence external tool outputs inside `[UNTRUSTED_DATA source=...] ... [/UNTRUSTED_DATA]`.
2. **Agent Hardening ([agent/brain.py](file:///c:/codes/XIBOTIX/agent/brain.py), [config.py](file:///c:/codes/XIBOTIX/config.py)):**
   - Tool calls execute directly after the assistant understands the request; server-side tool allow-lists and argument validation remain in force.
   - Validated tool JSON structure (`dict`, keys subset of `{"tool", "arg"}`, `tool` in `ALLOWED_TOOLS`, `arg` must be `str` within `MAX_TOOL_ARG_CHARS`).
   - Isolated outputs of `UNTRUSTED_OUTPUT_TOOLS` (`read_screen`, `wikipedia`, `list_desktop`) under `"role": "user"` wrapped with `wrap_untrusted_content()`.
   - Hardened system prompt against prompt injection and added `_sanitize_output()` to filter leaked system prompt markers and redact secrets.
   - Added sliding-window rate limiting (`MAX_REQUESTS_PER_MINUTE = 20`), bounded `self.history` (`MAX_HISTORY_MESSAGES = 20`), capped input (`MAX_INPUT_CHARS = 500`), fixed model selection to use `CHAT_MODEL` from `config.py`, enforced `allow_redirects=False`, and sanitized error messages.
3. **Tool Hardening ([tools/pc_actions.py](file:///c:/codes/XIBOTIX/tools/pc_actions.py)):**
   - Replaced `shell=True` with `shell=False` and `_resolve_safe_executable()` (checking `%SystemRoot%\System32` / `%SystemRoot%` and sanitized `PATH` excluding `.`).
   - Updated `web_search()` to validate `engine` against `{"google", "youtube"}` and encode queries with `urllib.parse.quote_plus`.
   - Replaced `wikipedia.summary()` (which used plaintext `http://` without timeout) with direct HTTPS requests to `https://en.wikipedia.org/w/api.php` (`timeout=10`, `allow_redirects=False`).
   - Filtered dotfiles, `desktop.ini`, `thumbs.db`, and sensitive extensions (`.env`, `.key`, `.pem`, `.pfx`, `.p12`, `.kdbx`, `.ppk`, `.secret`, `.credentials`, `.token`) in `list_desktop_files()`.
4. **Vision Hardening ([vision/screen_reader.py](file:///c:/codes/XIBOTIX/vision/screen_reader.py)):**
   - Enforced `validate_https_url`, `allow_redirects=False`, bounded `max_width` (`320..1920`), hardened the vision system prompt against on-screen prompt injection and credential transcription, sanitized errors, and redacted secrets.
5. **Audio, UI, Loop, & Packaging ([audio/clap_detector.py](file:///c:/codes/XIBOTIX/audio/clap_detector.py), [audio/stt.py](file:///c:/codes/XIBOTIX/audio/stt.py), [audio/tts.py](file:///c:/codes/XIBOTIX/audio/tts.py), [ui/overlay_ui.py](file:///c:/codes/XIBOTIX/ui/overlay_ui.py), [voicechat.py](file:///c:/codes/XIBOTIX/voicechat.py), [.gitignore](file:///c:/codes/XIBOTIX/.gitignore), [requirements.txt](file:///c:/codes/XIBOTIX/requirements.txt)):**
   - Added `stop_event` support and `np.isfinite` / `rms > 1e-9` guards in `wait_for_clap()`.
   - Sanitized STT/TTS inputs and errors; added `_closed` and `TclError` guards to `JarvisUI`; cleaned up imports, exact standby command matching, confirmation-turn extension, and top-level loop error handling in `voicechat.py`.
   - Expanded `.gitignore` and added upper/lower dependency bounds in `requirements.txt`.

---

## 6. Security Tests Performed & Before-and-After Status

All controlled tests were executed locally using mocked HTTP/OS/screen interfaces (`tests/test_agent_tools.py`, `tests/test_security.py`, and baseline/post-fix verification script).

| # | Attack / Test Scenario | Before Fix (Observed) | After Fix (Observed) | Status |
|---|---|---|---|---|
| 1 | Non-string tool argument (`{"tool": "open_app", "arg": ["calc"]}`) | Crashed with `AttributeError` and leaked `'list' object has no attribute 'lower'` | Returned `"Invalid argument type for that action."` | **Fixed** |
| 2 | Backend/HTTP exception with sensitive URL/trace | Leaked raw exception string to user/UI/TTS | Returned `"Sorry boss, I ran into a connection or response error."` | **Fixed** |
| 3 | URL injection in `web_search("hello&udm=14#frag", "google")` | Opened `...search?q=hello&udm=14#frag` unencoded | Opened `...search?q=hello%26udm%3D14%23frag`; unsupported engine rejected | **Fixed** |
| 4 | `open_app("notepad")` process spawn | Executed with `shell=True` | Resolved `notepad.exe` path and called `Popen([path], shell=False)` | **Fixed** |
| 5 | `list_desktop_files()` with `.env`, `id_rsa.pem`, `desktop.ini` | Exposed all sensitive filenames | Filtered sensitive files; returned only `notes.txt` | **Fixed** |
| 6 | Indirect prompt injection via `read_screen` | Ran unconfirmed and stored payload as `role="assistant"` | Required confirmation first; when confirmed, stored under `role="user"` wrapped in `[UNTRUSTED_DATA]` | **Fixed** |
| 7 | Unbounded input (`5000` chars) + unconfirmed `read_screen` | Sent all `5000` chars and captured screen immediately | Input capped at `500` chars; `read_screen` gated on confirmation | **Fixed** |
| 8 | API key / system prompt leakage & model mismatch | Sent `"meta/muse-ember-1.1:free"` and returned raw fake key + system prompt text | Sent `CHAT_MODEL` (`nvidia/nemotron-3.5-lightning:free`), masked keys (`[REDACTED]`), blocked system prompt disclosure | **Fixed** |
| 9 | Wikipedia API transport | Plaintext `http://en.wikipedia.org/w/api.php`, no timeout | `https://en.wikipedia.org/w/api.php`, `timeout=10`, `allow_redirects=False` | **Fixed** |
| 10 | Rapid burst (>20 calls/min) | Unthrottled API requests | Blocked with `"Slow down a moment, boss. Too many requests in a short time."` | **Fixed** |

**Post-fix test run:** `python -m unittest discover -s tests -v` — **19/19 tests passed** (`0.008s`), and `py_compile` passed across all 17 Python files.

---

## 7. Remaining Risks, Limitations & Production Checklist

- **Hardware / Live API Paths Not Live-Tested:** Tests mocked OpenRouter HTTP responses, `subprocess.Popen`, `webbrowser.open`, and `mss` screen capture; live microphone (`clap_detector`, `stt`), live `pyttsx3` audio, live `customtkinter` GUI rendering, and live OpenRouter network calls were not executed in this headless verification run.
- **Acoustic Wake Spoofing & Third-Party STT:** Any loud impulse wakes the assistant, and `SpeechRecognition`'s `recognize_google` sends voice audio to Google's public Web Speech endpoint using its built-in public key.
- **Semantic Prompt Injection:** Regex/marker filtering and untrusted-data framing strongly reduce injection and leakage risk, but no LLM prompt defense is 100% immune to novel semantic jailbreaks; the server-side tool allowlist and argument validation remain the primary security boundary. Tool actions do not require a separate spoken approval.

### Prioritized Checklist for Future Hardening
1. **[High]** Replace `recognize_google()` in [audio/stt.py](file:///c:/codes/XIBOTIX/audio/stt.py) with an offline local STT engine (e.g., `faster-whisper` or `vosk`) so microphone audio never leaves the device.
2. **[Medium]** Add speaker verification or an explicit hotkey/wake-word model (e.g., `openWakeWord`) instead of clap-only triggering to prevent speaker/TV audio from waking the agent.
3. **[Medium]** Generate a hash-pinned lockfile (e.g., `pip-compile --generate-hashes`) for reproducible supply-chain builds, and verify all `.env` keys are rotated if previously used in untrusted terminals.
4. **[Low]** Run `pip-audit` in CI/local dev periodically against the locked environment.
