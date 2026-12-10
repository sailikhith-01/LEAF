import threading
import speech_recognition as sr
import pyttsx3

from audio.clap_detector import wait_for_clap
from agent.brain import JarvisAgent
from ui.overlay_ui import JarvisUI
from audio import wait_for_clap, listen_once, speak


def agent_loop(ui: JarvisUI, stop_event: threading.Event):
    agent = JarvisAgent()
    speak("Online and ready, boss.", ui)

    while not stop_event.is_set():
        # 1. Wait for a clap to wake up
        wait_for_clap(on_status=lambda s: ui.set_status(s, "#94a3b8"))
        if stop_event.is_set():
            break

        speak("Yes boss?", ui)

        # 2. Listen for up to 2 follow-up turns per wake
        for _ in range(2):
            if stop_event.is_set():
                break
            query = listen_once(ui)
            if not query:
                continue
            if "go to sleep" in query or "exit" in query or "bye" in query:
                speak("Going back to standby, boss.", ui)
                break

            ui.set_status("Thinking...", "#c084fc")
            response = agent.ask(query)
            speak(response, ui)


def main():
    stop_event = threading.Event()
    ui = JarvisUI(on_stop_callback=stop_event.set)
    worker = threading.Thread(target=agent_loop, args=(ui, stop_event), daemon=True)
    worker.start()
    ui.mainloop()


if __name__ == "__main__":
    main()