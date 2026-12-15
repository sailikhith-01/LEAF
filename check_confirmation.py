"""Check what LEAF hears when you answer yes/no. Run:  python check_confirmation.py

It asks you to say a few short answers, listens with the SAME yes/no microphone profile the assistant uses, and
prints every transcript Google offered plus what LEAF decided. Use it to tune the values in config.py.
"""
import os

os.environ.setdefault("STT_DEBUG", "1")

from agent.confirmation import KIND_ACTION, KIND_CALL, KIND_SEND, classify_confirmation  # noqa: E402
from audio.stt import calibrate_mic, listen_with_alternatives  # noqa: E402
from config import CONFIRM_LISTEN_LIMIT_SEC  # noqa: E402

PROMPTS = [
    ("Say: YES", KIND_ACTION),
    ("Say: NO", KIND_ACTION),
    ("Say: YES again", KIND_ACTION),
    ("Say: CANCEL", KIND_ACTION),
    ("Say: SEND", KIND_SEND),
    ("Say: CALL", KIND_CALL),
]


def main() -> None:
    print("Calibrating the microphone - stay quiet for a second...")
    if not calibrate_mic(force=True):
        print("Could not open the microphone. Check Windows Settings > Privacy > Microphone.")
        return
    results = []
    for prompt, kind in PROMPTS:
        input(f"\n{prompt}  (press Enter, then speak)")
        texts, status = listen_with_alternatives(
            phrase_time_limit=CONFIRM_LISTEN_LIMIT_SEC, short_utterance=True
        )
        decision = classify_confirmation(texts, kind) if texts else None
        print(f"  status={status}  heard={texts}  decision={decision or 'unclear'}")
        results.append((prompt, status, decision))
    ok = sum(1 for _, status, decision in results if status == "ok" and decision)
    print(f"\n{ok}/{len(results)} answers were understood.")
    if ok < len(results):
        print("If 'status' is timeout: raise your mic volume or lower STT_ENERGY_THRESHOLD_MIN in config.py.")
        print("If 'status' is unrecognized: move closer, or set STT_LANGUAGE=en-US in .env and try again.")
        print("You can always tap the Yes / No buttons or press the Y / N keys on the LEAF window.")


if __name__ == "__main__":
    main()
