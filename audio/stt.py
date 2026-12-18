import re
import threading
import time
import speech_recognition as sr
from audio import whisper_stt
from security import redact_secrets, sanitize_text
from config import (
    MAX_INPUT_CHARS,
    STT_ALTERNATIVES,
    STT_AMBIENT_DURATION_SEC,
    STT_CONFIRMATION_ENERGY_RATIO,
    STT_CONFIRMATION_NON_SPEAKING_DURATION_SEC,
    STT_CONFIRMATION_PAUSE_THRESHOLD_SEC,
    STT_CONFIRMATION_PHRASE_THRESHOLD_SEC,
    STT_CONFIRMATION_SLICE_SEC,
    STT_CONFIRMATION_TIMEOUT_SEC,
    DEFAULT_SPEECH_LANGUAGE,
    SPEECH_LANGUAGES,
    STT_DEBUG,
    STT_ENGINES,
    STT_ENERGY_THRESHOLD_MAX,
    STT_ENERGY_THRESHOLD_MIN,
    STT_LANGUAGE,
    STT_LISTEN_SLICE_SEC,
    STT_LISTEN_TIMEOUT_SEC,
    STT_NON_SPEAKING_DURATION_SEC,
    STT_PAUSE_THRESHOLD_SEC,
    STT_PHRASE_TIME_LIMIT_SEC,
    STT_SHORT_AUDIO_PAD_SEC,
)

_recognizer = sr.Recognizer()
_recognizer.pause_threshold = STT_PAUSE_THRESHOLD_SEC
_recognizer.non_speaking_duration = STT_NON_SPEAKING_DURATION_SEC
_recognizer.dynamic_energy_threshold = True
_calibrated = False
_language_mode = DEFAULT_SPEECH_LANGUAGE if DEFAULT_SPEECH_LANGUAGE in SPEECH_LANGUAGES else "auto"
_timings = {"engine": "", "recognize_sec": 0.0}
_warned: set[str] = set()


def set_language(name: str) -> str:
    """Choose what you will speak: english, hindi, telugu, japanese, or auto (detect among your languages)."""
    global _language_mode
    key = (name or "").strip().lower()
    if key in {"auto", "automatic", "detect", "any"}:
        _language_mode = "auto"
        return "Okay, I'll detect your language automatically."
    if key in SPEECH_LANGUAGES:
        _language_mode = key
        return f"Okay, I'll listen for {key.title()}."
    return "I can listen in English, Hindi, Telugu, Japanese, or automatic."


def get_language() -> str:
    return _language_mode


def last_timings() -> dict:
    """{'engine': 'whisper'|'google', 'recognize_sec': float} for the most recent phrase."""
    return dict(_timings)


def warm_up_async() -> threading.Thread | None:
    """Load the local speech model in the background so your first command isn't slow."""
    if "whisper" not in STT_ENGINES:
        return None

    def _load() -> None:
        started = time.monotonic()
        if whisper_stt.warm_up():
            print(f"Speech model ready ({time.monotonic() - started:.1f}s).")
        else:
            print(f"Local speech model not used: {whisper_stt.unavailable_reason() or 'load failed'}. Using Google.")

    thread = threading.Thread(target=_load, daemon=True)
    thread.start()
    return thread


def calibrate_mic(duration: float = STT_AMBIENT_DURATION_SEC, force: bool = False) -> bool:
    """Calibrate ambient noise threshold once at session startup and clamp to safe range."""
    global _calibrated
    if _calibrated and not force:
        return True
    try:
        with sr.Microphone() as source:
            _recognizer.adjust_for_ambient_noise(
                source, duration=max(0.1, min(float(duration), 1.0))
            )
        _recognizer.energy_threshold = max(
            STT_ENERGY_THRESHOLD_MIN,
            min(float(_recognizer.energy_threshold), STT_ENERGY_THRESHOLD_MAX),
        )
        _calibrated = True
        return True
    except Exception:
        return False


def _set_ui_state(ui, state: str, text: str, color: str) -> None:
    if not ui:
        return
    if hasattr(ui, "set_state"):
        ui.set_state(state, text)
    elif hasattr(ui, "set_status"):
        ui.set_status(text, color)


def _debug(message: str) -> None:
    if STT_DEBUG:
        print(f"STT: {message}")


def _pad_with_silence(audio, seconds: float):
    """Add silence before and after a clip. Google rejects or mangles one-word clips without it."""
    if seconds <= 0:
        return audio
    pad = b"\x00" * (int(audio.sample_rate * seconds) * audio.sample_width)
    return sr.AudioData(pad + audio.frame_data + pad, audio.sample_rate, audio.sample_width)


def _clean(raw: str) -> str:
    return redact_secrets(sanitize_text(raw, max_length=MAX_INPUT_CHARS)).lower()


def _google_language() -> str:
    return SPEECH_LANGUAGES[_language_mode][0] if _language_mode in SPEECH_LANGUAGES else STT_LANGUAGE


def _recognize_google(audio, short_utterance: bool) -> list[str]:
    """Ranked transcripts (best first). Raises sr.UnknownValueError / sr.RequestError."""
    language = _google_language()
    if not short_utterance:
        text = _clean(_recognizer.recognize_google(audio, language=language))
        return [text] if text else []
    padded = _pad_with_silence(audio, STT_SHORT_AUDIO_PAD_SEC)
    result = _recognizer.recognize_google(padded, language=language, show_all=True)
    if isinstance(result, str):  # some versions/mocks return the best string directly
        text = _clean(result)
        return [text] if text else []
    alternatives = result.get("alternative", []) if isinstance(result, dict) else []
    texts: list[str] = []
    seen: set[str] = set()
    for item in alternatives[: max(1, STT_ALTERNATIVES)]:
        text = _clean(item.get("transcript", "")) if isinstance(item, dict) else ""
        key = " ".join(re.findall(r"[\w']+", text))
        if text and key not in seen:  # "No." and "no" are the same guess
            seen.add(key)
            texts.append(text)
    return texts


def _recognize_whisper(audio, short_utterance: bool) -> list[str]:
    engine = whisper_stt.get_engine()  # raises WhisperUnavailable -> caller falls back to Google
    return [t for t in (_clean(x) for x in engine.transcribe(audio, short_utterance, _language_mode)) if t]


def _recognize(audio, short_utterance: bool, accept=None) -> list[str]:
    """Run the engines in STT_ENGINES order and merge their transcripts (best first).

    The next engine is only asked if the previous one heard nothing, or `accept(candidates)` says its answer
    isn't good enough (for yes/no: "that isn't clearly a yes or a no"). Raises sr.UnknownValueError /
    sr.RequestError only if no engine produced anything.
    """
    candidates: list[str] = []
    last_error: Exception | None = None
    for engine in STT_ENGINES or ("google",):
        try:
            if engine == "whisper":
                texts = _recognize_whisper(audio, short_utterance)
            elif engine == "google":
                texts = _recognize_google(audio, short_utterance)
            else:
                continue
        except whisper_stt.WhisperUnavailable as exc:
            if "whisper" not in _warned:
                _warned.add("whisper")
                print(f"Local speech model unavailable ({exc}). Using Google.")
            continue
        except (sr.UnknownValueError, sr.RequestError) as exc:
            last_error = exc
            continue
        for text in texts:
            if text and text not in candidates:
                candidates.append(text)
        if candidates:
            _timings["engine"] = engine
            if accept is None or accept(candidates):
                break
    if candidates:
        return candidates
    if last_error is not None:
        raise last_error
    return []


def listen_with_alternatives(
    ui=None,
    phrase_time_limit: int | None = None,
    stop_check=None,
    short_utterance: bool = False,
    interrupt_check=None,
    accept=None,
) -> tuple[list[str], str]:
    """Listen from the default microphone. Returns (ranked_transcripts, status_code).

    accept(texts) -> bool lets the caller say "that transcript isn't good enough", which makes the next
    engine (Google after Whisper) get a try. The yes/no loop uses it.

    short_utterance=True is the yes/no profile: it keeps the mic threshold just above the room noise (never
    below it), accepts very short words, pads the clip with silence and asks Google for every alternative.
    interrupt_check lets something else (the Yes/No buttons) end the wait early with status 'interrupted'.

    status_code is one of: 'ok', 'timeout', 'unrecognized', 'mic_error', 'api_error', 'stopped', 'interrupted'.
    """
    global _calibrated
    if stop_check and stop_check():
        return [], "stopped"

    raw_limit = STT_PHRASE_TIME_LIMIT_SEC if phrase_time_limit is None else phrase_time_limit
    safe_limit = max(1, min(int(raw_limit), 15))
    timeout = STT_CONFIRMATION_TIMEOUT_SEC if short_utterance else STT_LISTEN_TIMEOUT_SEC
    total_timeout = max(2.0, min(float(timeout), 15.0))
    slice_value = STT_CONFIRMATION_SLICE_SEC if short_utterance or interrupt_check else STT_LISTEN_SLICE_SEC
    slice_timeout = max(0.1, min(float(slice_value), total_timeout))
    _set_ui_state(ui, "listening", "SAY YES OR NO" if short_utterance else "LISTENING", "#00d2ff")
    audio = None
    saved = None
    try:
        with sr.Microphone() as source:
            if not _calibrated:
                _recognizer.adjust_for_ambient_noise(
                    source, duration=max(0.1, min(float(STT_AMBIENT_DURATION_SEC), 1.0))
                )
                _recognizer.energy_threshold = max(
                    STT_ENERGY_THRESHOLD_MIN,
                    min(float(_recognizer.energy_threshold), STT_ENERGY_THRESHOLD_MAX),
                )
                _calibrated = True
            if short_utterance:
                saved = (
                    _recognizer.energy_threshold,
                    _recognizer.pause_threshold,
                    _recognizer.non_speaking_duration,
                    _recognizer.phrase_threshold,
                )
                # Slightly more sensitive than normal, but ALWAYS above the room noise: a threshold below
                # the noise floor makes the recorder think you never stop talking and send ~5 s of hiss.
                ambient = float(_recognizer.energy_threshold) / max(1.0, float(_recognizer.dynamic_energy_ratio))
                _recognizer.energy_threshold = max(
                    STT_ENERGY_THRESHOLD_MIN,
                    min(float(_recognizer.energy_threshold), ambient * STT_CONFIRMATION_ENERGY_RATIO),
                )
                _recognizer.pause_threshold = STT_CONFIRMATION_PAUSE_THRESHOLD_SEC
                _recognizer.non_speaking_duration = STT_CONFIRMATION_NON_SPEAKING_DURATION_SEC
                # Default is 0.3 s: anything shorter is thrown away as a click. "no" is often shorter.
                _recognizer.phrase_threshold = STT_CONFIRMATION_PHRASE_THRESHOLD_SEC
            deadline = time.monotonic() + total_timeout
            while time.monotonic() < deadline:
                if stop_check and stop_check():
                    return [], "stopped"
                if interrupt_check and interrupt_check():
                    return [], "interrupted"
                remaining = max(0.1, min(slice_timeout, deadline - time.monotonic()))
                try:
                    audio = _recognizer.listen(
                        source, timeout=remaining, phrase_time_limit=safe_limit
                    )
                    break
                except sr.WaitTimeoutError:
                    continue
    except Exception:
        print("Microphone error: unable to capture audio.")
        _set_ui_state(ui, "idle", "MICROPHONE UNAVAILABLE", "#ef4444")
        return [], "mic_error"
    finally:
        if saved is not None:
            (
                _recognizer.energy_threshold,
                _recognizer.pause_threshold,
                _recognizer.non_speaking_duration,
                _recognizer.phrase_threshold,
            ) = saved
    if stop_check and stop_check():
        return [], "stopped"
    if interrupt_check and interrupt_check():
        return [], "interrupted"
    if audio is None:
        _debug("listen timed out before speech was detected")
        return [], "timeout"

    started = time.monotonic()
    _timings["engine"] = ""
    try:
        texts = _recognize(audio, short_utterance, accept)
        _timings["recognize_sec"] = time.monotonic() - started
    except sr.UnknownValueError:
        _debug("speech was not recognized")
        return [], "unrecognized"
    except sr.RequestError:
        print("Speech recognition service request failed.")
        _set_ui_state(ui, "idle", "SPEECH SERVICE UNAVAILABLE", "#ef4444")
        return [], "api_error"
    if not texts:
        _debug("speech recognition returned an empty transcript")
        return [], "unrecognized"
    print(f"You: {texts[0]}")
    if len(texts) > 1:
        _debug(f"alternatives: {texts[1:]}")
    return texts, "ok"


def listen_with_status(
    ui=None,
    phrase_time_limit: int | None = None,
    stop_check=None,
    short_utterance: bool = False,
    interrupt_check=None,
    accept=None,
) -> tuple[str, str]:
    """Like listen_with_alternatives but returns only the best transcript: (text, status_code)."""
    texts, status = listen_with_alternatives(
        ui=ui,
        phrase_time_limit=phrase_time_limit,
        stop_check=stop_check,
        short_utterance=short_utterance,
        interrupt_check=interrupt_check,
        accept=accept,
    )
    return (texts[0] if texts else ""), status


def listen_once(ui=None, phrase_time_limit: int | None = None, stop_check=None) -> str:
    """Listens from the default microphone and returns lowercase recognized text."""
    text, _ = listen_with_status(
        ui=ui, phrase_time_limit=phrase_time_limit, stop_check=stop_check
    )
    return text
