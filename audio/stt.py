import speech_recognition as sr


def listen_once(ui=None, phrase_time_limit: int = 8) -> str:
    """Listens from the default microphone and returns lowercase recognized text."""
    if ui:
        ui.set_status("Listening...", "#facc15")

    recognizer = sr.Recognizer()
    recognizer.pause_threshold = 0.7

    try:
        with sr.Microphone() as source:
            print("Listening...")
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(source, timeout=5, phrase_time_limit=phrase_time_limit)
    except sr.WaitTimeoutError:
        return ""
    except Exception as e:
        print(f"Microphone error: {e}")
        return ""

    try:
        text = recognizer.recognize_google(audio).lower().strip()
        print(f"You: {text}")
        if ui and text:
            ui.append_message("You", text)
        return text
    except sr.UnknownValueError:
        return ""
    except sr.RequestError as e:
        print(f"Speech recognition request failed: {e}")
        return ""