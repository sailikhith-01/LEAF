"""Local speech recognition with faster-whisper (runs on this PC, no internet, your voice stays here).

Optional: if faster-whisper isn't installed or the model can't load, LEAF quietly uses Google instead.
"""
import threading

from config import (
    SPEECH_LANGUAGES,
    WHISPER_COMPUTE_TYPE,
    WHISPER_CONFIRM_PROMPT,
    WHISPER_CPU_THREADS,
    WHISPER_LANGUAGES,
    WHISPER_MODEL,
    WHISPER_PROMPT,
)

_LOCK = threading.Lock()
_ENGINE = None
_UNAVAILABLE: str | None = None
_NOISE_ONLY = {"", ".", "..", "...", "-", "you"}  # what Whisper invents from silence / hiss
_WHISPER_CODES = {code for _, code in SPEECH_LANGUAGES.values()}


class WhisperUnavailable(RuntimeError):
    """faster-whisper is missing or its model could not be loaded."""


def unavailable_reason() -> str | None:
    return _UNAVAILABLE


def get_engine() -> "WhisperEngine":
    """Load the model once. A failure is remembered so every later phrase goes straight to the fallback."""
    global _ENGINE, _UNAVAILABLE
    with _LOCK:
        if _ENGINE is not None:
            return _ENGINE
        if _UNAVAILABLE is not None:
            raise WhisperUnavailable(_UNAVAILABLE)
        try:
            _ENGINE = WhisperEngine()
        except WhisperUnavailable as exc:
            _UNAVAILABLE = str(exc)
            raise
        except Exception as exc:  # model download/load problems
            _UNAVAILABLE = f"could not load the '{WHISPER_MODEL}' model ({type(exc).__name__})"
            raise WhisperUnavailable(_UNAVAILABLE) from exc
        return _ENGINE


def audio_to_float32(audio):
    """sr.AudioData -> 16 kHz mono float32 samples in [-1, 1]."""
    import numpy as np
    raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class WhisperEngine:
    def __init__(self) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise WhisperUnavailable("faster-whisper is not installed (pip install faster-whisper)") from exc
        self.model = WhisperModel(
            WHISPER_MODEL, device="cpu", compute_type=WHISPER_COMPUTE_TYPE, cpu_threads=WHISPER_CPU_THREADS
        )

    def _pick_language(self, samples, mode: str) -> str | None:
        """A fixed language if you chose one; otherwise the most likely among YOUR languages (not all 99)."""
        if mode in SPEECH_LANGUAGES:
            return SPEECH_LANGUAGES[mode][1]
        allowed = [code for code in WHISPER_LANGUAGES if code in _WHISPER_CODES or len(code) == 2]
        if len(allowed) == 1:
            return allowed[0]
        try:
            _, _, probabilities = self.model.detect_language(samples)
            scores = dict(probabilities)
            return max(allowed, key=lambda code: scores.get(code, 0.0))
        except Exception:
            return None  # let Whisper decide for itself

    def transcribe(self, audio, short_utterance: bool = False, language_mode: str = "auto") -> list[str]:
        samples = audio_to_float32(audio)
        if samples.size == 0:
            return []
        language = self._pick_language(samples, language_mode)
        segments, _info = self.model.transcribe(
            samples,
            language=language,
            task="transcribe",
            beam_size=1 if short_utterance else 2,
            temperature=0.0,
            condition_on_previous_text=False,
            without_timestamps=True,
            initial_prompt=WHISPER_CONFIRM_PROMPT if short_utterance else WHISPER_PROMPT,
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
        )
        pieces = []
        for segment in segments:
            if getattr(segment, "no_speech_prob", 0.0) > 0.6 and getattr(segment, "avg_logprob", 0.0) < -1.0:
                continue  # almost certainly not speech
            text = segment.text.strip()
            if text:
                pieces.append(text)
        text = " ".join(pieces).strip()
        return [] if text.lower().strip(" .") in _NOISE_ONLY else [text]


def warm_up() -> bool:
    """Load the model and run it once on silence, so your first command isn't the slow one."""
    try:
        import numpy as np
        engine = get_engine()
        list(engine.model.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)[0])
        return True
    except Exception:
        return False
