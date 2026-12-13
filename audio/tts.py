import re

import threading

import pyttsx3

 

from security import redact_secrets, sanitize_text

from config import MAX_OUTPUT_CHARS, OPENROUTER_API_KEY, TTS_RATE

 

_tts_lock = threading.Lock()

_engine = None

_engine_thread_id: int | None = None

_stop_requested = threading.Event()

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

 

 

def _get_engine(rate: int):

    """Reuse a single pyttsx3 engine bound to the speaking thread for low latency."""

    global _engine, _engine_thread_id

    current_tid = threading.get_ident()

    if _engine is None or _engine_thread_id != current_tid:

        _engine = pyttsx3.init()

        _engine_thread_id = current_tid

    _engine.setProperty("rate", rate)

    return _engine

 

 

def _split_sentences(text: str) -> list[str]:

    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]

    return parts or [text]

 

 

def stop_speaking() -> None:

    """Interrupt ongoing speech. The engine is discarded so the next reply starts clean."""

    global _engine, _engine_thread_id

    _stop_requested.set()

    engine = _engine

    if engine is not None:

        try:

            engine.stop()

        except Exception:

            pass

    _engine = None

    _engine_thread_id = None

 

 

def speak(text: str, ui=None, rate: int | None = None, stop_check=None):

    """Prints, updates orb state (if UI provided), and speaks sentences with low latency."""

    global _engine, _engine_thread_id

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

 

    print(f"LEAF: {safe_text}")

    if ui:

        if hasattr(ui, "set_state"):

            ui.set_state("speaking", "SPEAKING")

        elif hasattr(ui, "set_status"):

            ui.set_status("Speaking", "#22c55e")

 

    sentences = _split_sentences(safe_text)

    with _tts_lock:

        try:

            engine = _get_engine(safe_rate)

            for sentence in sentences:

                if _stop_requested.is_set() or (stop_check and stop_check()):

                    break

                engine.say(sentence)

                engine.runAndWait()

        except Exception:

            _engine = None

            _engine_thread_id = None

            print("TTS unavailable in current environment.")

        finally:

            if _stop_requested.is_set():

                _engine = None

                _engine_thread_id = None