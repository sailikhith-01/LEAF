import time

import speech_recognition as sr

from security import redact_secrets, sanitize_text

from config import (

    MAX_INPUT_CHARS,

    STT_LANGUAGE,

    STT_AMBIENT_DURATION_SEC,

    STT_ENERGY_THRESHOLD_MAX,

    STT_ENERGY_THRESHOLD_MIN,

    STT_LISTEN_SLICE_SEC,

    STT_LISTEN_TIMEOUT_SEC,

    STT_NON_SPEAKING_DURATION_SEC,

    STT_PAUSE_THRESHOLD_SEC,

    STT_PHRASE_TIME_LIMIT_SEC,

)

 

_recognizer = sr.Recognizer()

_recognizer.pause_threshold = STT_PAUSE_THRESHOLD_SEC

_recognizer.non_speaking_duration = STT_NON_SPEAKING_DURATION_SEC

_recognizer.dynamic_energy_threshold = True

_calibrated = False

 

 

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

 

 

def listen_with_status(

    ui=None,

    phrase_time_limit: int | None = None,

    stop_check=None,

) -> tuple[str, str]:

    """Listen from the default microphone and return (text, status_code).

 

    status_code is one of: 'ok', 'timeout', 'unrecognized', 'mic_error', 'api_error', 'stopped'.

    """

    global _calibrated

    if stop_check and stop_check():

        return "", "stopped"

 

    raw_limit = STT_PHRASE_TIME_LIMIT_SEC if phrase_time_limit is None else phrase_time_limit

    safe_limit = max(1, min(int(raw_limit), 15))

    total_timeout = max(2.0, min(float(STT_LISTEN_TIMEOUT_SEC), 15.0))

    slice_timeout = max(0.5, min(float(STT_LISTEN_SLICE_SEC), total_timeout))

 

    _set_ui_state(ui, "listening", "LISTENING", "#00d2ff")

 

    audio = None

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

 

            deadline = time.monotonic() + total_timeout

            while time.monotonic() < deadline:

                if stop_check and stop_check():

                    return "", "stopped"

                remaining = max(0.3, min(slice_timeout, deadline - time.monotonic()))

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

        return "", "mic_error"

 

    if stop_check and stop_check():

        return "", "stopped"

 

    if audio is None:

        return "", "timeout"

 

    try:

        raw_text = _recognizer.recognize_google(audio, language=STT_LANGUAGE)

        text = redact_secrets(sanitize_text(raw_text, max_length=MAX_INPUT_CHARS)).lower()

        if not text:

            return "", "unrecognized"

        print(f"You: {text}")

        return text, "ok"

    except sr.UnknownValueError:

        return "", "unrecognized"

    except sr.RequestError:

        print("Speech recognition service request failed.")

        _set_ui_state(ui, "idle", "SPEECH SERVICE UNAVAILABLE", "#ef4444")

        return "", "api_error"

 

 

def listen_once(ui=None, phrase_time_limit: int | None = None, stop_check=None) -> str:

    """Listens from the default microphone and returns lowercase recognized text."""

    text, _ = listen_with_status(

        ui=ui, phrase_time_limit=phrase_time_limit, stop_check=stop_check

    )

    return text