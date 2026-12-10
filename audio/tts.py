import threading
import pyttsx3

_tts_lock = threading.Lock()


def speak(text: str, ui=None, rate: int = 180):
    """Prints, displays in UI (if provided), and speaks text aloud."""
    if not text:
        return

    print(f"JARVIS: {text}")
    if ui:
        ui.set_status("Speaking", "#22c55e")
        ui.append_message("JARVIS", text)

    with _tts_lock:
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", rate)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as e:
            print(f"TTS error (may be unsupported in headless/Colab environments): {e}")