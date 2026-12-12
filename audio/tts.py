import re
import threading
import pyttsx3

from security import redact_secrets, sanitize_text
from config import MAX_OUTPUT_CHARS, OPENROUTER_API_KEY, TTS_RATE

_tts_lock = threading.Lock()
_engine = None
_engine_thread_id: int | None = None
_sapi_voice = None
_sapi_thread_id: int | None = None
_stop_requested = threading.Event()
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

_SVSFlagsAsync = 1
_SVSFPurgeBeforeSpeak = 2


def _co_initialize() -> None:
    """Ensure COM is initialized on the current thread for Windows SAPI5."""
    try:
        import pythoncom

        pythoncom.CoInitialize()
    except Exception:
        pass


def _sapi_rate_from_wpm(wpm: int) -> int:
    return max(-10, min(10, round((int(wpm) - 180) / 15)))


def _get_sapi_voice(rate: int):
    """Reuse a thread-bound Windows SAPI.SpVoice COM object with explicit volume/rate."""
    global _sapi_voice, _sapi_thread_id
    import win32com.client

    current_tid = threading.get_ident()
    _co_initialize()
    if _sapi_voice is None or _sapi_thread_id != current_tid:
        _sapi_voice = win32com.client.Dispatch("SAPI.SpVoice")
        _sapi_thread_id = current_tid
    _sapi_voice.Volume = 100
    _sapi_voice.Rate = _sapi_rate_from_wpm(rate)
    return _sapi_voice


def _get_engine(rate: int):
    """Reuse a single pyttsx3 engine bound to the speaking thread."""
    global _engine, _engine_thread_id
    current_tid = threading.get_ident()
    _co_initialize()
    if _engine is None or _engine_thread_id != current_tid:
        _engine = pyttsx3.init()
        _engine_thread_id = current_tid
    _engine.setProperty("rate", rate)
    _engine.setProperty("volume", 1.0)
    return _engine


def _split_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]
    return parts or [text]


def stop_speaking() -> None:
    """Signal TTS to stop immediately without cross-thread COM calls that can deadlock."""
    _stop_requested.set()


def _speak_sapi_direct(sentences: list[str], rate: int, stop_check) -> bool:
    """Speak via native SAPI5 async Speak + 50ms WaitUntilDone polling for instant stop."""
    global _sapi_voice, _sapi_thread_id
    try:
        voice = _get_sapi_voice(rate)
        for sentence in sentences:
            if _stop_requested.is_set() or (stop_check and stop_check()):
                voice.Speak("", _SVSFlagsAsync | _SVSFPurgeBeforeSpeak)
                return True
            voice.Speak(sentence, _SVSFlagsAsync)
            while not voice.WaitUntilDone(50):
                if _stop_requested.is_set() or (stop_check and stop_check()):
                    voice.Speak("", _SVSFlagsAsync | _SVSFPurgeBeforeSpeak)
                    return True
        return True
    except Exception as exc:
        _sapi_voice = None
        _sapi_thread_id = None
        print(f"TTS SAPI5 failed ({type(exc).__name__}): {exc}")
        return False


def _speak_pyttsx3(sentences: list[str], rate: int, stop_check) -> bool:
    """Fallback speech synthesis via pyttsx3 with explicit COM init and error diagnostics."""
    global _engine, _engine_thread_id
    try:
        engine = _get_engine(rate)
        for sentence in sentences:
            if _stop_requested.is_set() or (stop_check and stop_check()):
                break
            engine.say(sentence)
            engine.runAndWait()
        return True
    except Exception as exc:
        _engine = None
        _engine_thread_id = None
        print(f"TTS pyttsx3 failed ({type(exc).__name__}): {exc}")
        return False


def speak(text: str, ui=None, rate: int | None = None, stop_check=None):
    """Prints, updates orb state (if UI provided), and speaks sentences reliably on Windows."""
    if not isinstance(text, str) or not text.strip():
        return

    _stop_requested.clear()
    if stop_check and stop_check():
        return

    safe_text = redact_secrets(
        sanitize_text(text, max_length=MAX_OUTPUT_CHARS),
        known_secrets=(OPENROUTER_API_KEY,),
    )
    safe_rate = max(100, min(int(TTS_RATE if rate is None else rate), 300))

    print(f"JARVIS: {safe_text}")
    if ui:
        if hasattr(ui, "set_state"):
            ui.set_state("speaking", "SPEAKING")
        elif hasattr(ui, "set_status"):
            ui.set_status("Speaking", "#22c55e")

    sentences = _split_sentences(safe_text)
    with _tts_lock:
        if _speak_sapi_direct(sentences, safe_rate, stop_check):
            return
        if not _speak_pyttsx3(sentences, safe_rate, stop_check):
            print("TTS error: all speech backends failed; audio output skipped.")