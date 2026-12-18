"""Compare speech engines on YOUR voice and laptop.   Run:  python benchmark_stt.py

For each phrase you speak, it runs the local Whisper model and Google on the SAME recording and prints what each
heard and how long it took. Use the numbers to choose WHISPER_MODEL (base = faster, small = more accurate) and the
order in STT_ENGINES (config.py / .env).
"""
import time

import speech_recognition as sr

from audio import stt
from audio.whisper_stt import WhisperUnavailable

PHRASES = [
    "Say in English: open chrome and play some music",
    "Say a short one: yes",
    "Say a short one: no",
    "Say in Hindi (any short sentence), e.g. chrome kholo",
    "Say in Telugu (any short sentence), e.g. avunu",
    "Say in Japanese (any short sentence), e.g. hai",
]


def timed(label, function, audio, short):
    started = time.monotonic()
    try:
        text = function(audio, short)
        note = text
    except WhisperUnavailable as exc:
        note = f"unavailable: {exc}"
    except (sr.UnknownValueError, sr.RequestError) as exc:
        note = f"failed: {type(exc).__name__}"
    print(f"    {label:8} {time.monotonic() - started:5.2f}s  {note}")


def main() -> None:
    print("Loading the local speech model (the first run downloads it, about half a GB)...")
    started = time.monotonic()
    try:
        from audio import whisper_stt
        whisper_stt.get_engine()
        whisper_stt.warm_up()
        print(f"  ready in {time.monotonic() - started:.1f}s\n")
    except WhisperUnavailable as exc:
        print(f"  not available: {exc}\n  (Only Google will be timed.)\n")
    if not stt.calibrate_mic(force=True):
        print("Could not open the microphone. Check Windows Settings > Privacy > Microphone.")
        return
    for prompt in PHRASES:
        input(f"\n{prompt}\n  Press Enter, then speak... ")
        try:
            with sr.Microphone() as source:
                audio = stt._recognizer.listen(source, timeout=6, phrase_time_limit=8)
        except sr.WaitTimeoutError:
            print("    (nothing heard)")
            continue
        short = len(audio.frame_data) / (audio.sample_rate * audio.sample_width) < 1.2
        timed("whisper", stt._recognize_whisper, audio, short)
        timed("google", stt._recognize_google, audio, short)
    print("\nPick the engine that is both fast enough and gets your languages right.")


if __name__ == "__main__":
    main()
