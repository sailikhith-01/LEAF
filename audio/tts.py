import re

import threading

import time

import pyttsx3

 

from security import redact_secrets, sanitize_text

from config import MAX_OUTPUT_CHARS, OPENROUTER_API_KEY, TTS_RATE

 

_tts_lock = threading.Lock()

_engine = None

_engine_thread_id: int | None = None

_stop_requested = threading.Event()

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

 

 

def _get_engine(rate: int):
    """Create or update the pyttsx3 engine on the thread that owns the utterance."""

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


def _run_sentence(engine, sentence: str, stop_check, timeout: float) -> bool:
    loop_started = False
    try:
        engine.say(sentence)
        engine.startLoop(False)
        loop_started = True
        deadline = time.monotonic() + timeout
        while True:
            if _stop_requested.is_set() or (stop_check and stop_check()):
                engine.stop()
                return False
            if time.monotonic() >= deadline:
                engine.stop()
                raise TimeoutError("SAPI5 did not finish the utterance before its deadline")
            engine.iterate()
            if not engine.isBusy():
                return True
            time.sleep(0.01)
    finally:
        if loop_started:
            engine.endLoop()


def stop_speaking() -> None:
    """Request cancellation; the speaking thread stops its own SAPI engine."""
    _stop_requested.set()

 

 

def speak(text: str, ui=None, rate: int | None = None, stop_check=None):

    """Prints, updates orb state (if UI provided), and speaks sentences with low latency."""

    global _engine, _engine_thread_id

    if not isinstance(text, str) or not text.strip():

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
        _stop_requested.clear()
        if stop_check and stop_check():
            return
        for index, sentence in enumerate(sentences, start=1):
            completed = False
            for attempt in range(2):
                if _stop_requested.is_set() or (stop_check and stop_check()):
                    break
                engine = None
                try:
                    engine = _get_engine(safe_rate)
                    expected_duration = len(sentence.split()) * 60.0 / safe_rate
                    timeout = max(15.0, expected_duration * 2.0 + 8.0)
                    completed = _run_sentence(engine, sentence, stop_check, timeout)
                    break
                except Exception as exc:
                    print(
                        f"TTS error in sentence {index}/{len(sentences)} "
                        f"(attempt {attempt + 1}/2): {type(exc).__name__}: {exc}"
                    )
                    if engine is not None:
                        try:
                            engine.stop()
                        except Exception as cleanup_exc:
                            print(
                                f"TTS cleanup error: {type(cleanup_exc).__name__}: "
                                f"{cleanup_exc}"
                            )
                finally:
                    _engine = None
                    _engine_thread_id = None
            if _stop_requested.is_set() or (stop_check and stop_check()):
                break
            if not completed:
                return