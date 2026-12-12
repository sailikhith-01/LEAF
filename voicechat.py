import threading
import time

from agent.brain import JarvisAgent
from audio import calibrate_mic, listen_with_status, speak, stop_speaking
from tools import cancel_all_timers
from ui.overlay_ui import JarvisUI

_SLEEP_COMMANDS = {
    "go to sleep", "exit", "bye", "goodbye", "sleep", "standby", "stand by",
    "stop listening", "that's all", "thats all",
}


def _speak_pending_notifications(agent: JarvisAgent, ui: JarvisUI, stop_check) -> None:
    """Announce timers that finished since the last check."""
    try:
        notes = agent.pop_notifications()
    except Exception:
        return
    for note in notes or []:
        if stop_check():
            return
        speak(note, ui, stop_check=stop_check)


def run_active_session(
    agent: JarvisAgent,
    ui: JarvisUI,
    active_event: threading.Event,
    exit_event: threading.Event,
) -> None:
    """Run one continuous Start->Stop voice session until stopped or sleep-commanded."""
    stop_check = lambda: (not active_event.is_set()) or exit_event.is_set()

    calibrate_mic()
    if stop_check():
        return

    speak("Online and ready, boss.", ui, stop_check=stop_check)
    time.sleep(0.15)

    consecutive_misses = 0
    while not stop_check():
        _speak_pending_notifications(agent, ui, stop_check)
        if stop_check():
            break

        query, status = listen_with_status(ui, stop_check=stop_check)
        if status == "stopped" or stop_check():
            break

        if status in {"mic_error", "api_error"}:
            msg = (
                "Microphone isn't available right now, boss."
                if status == "mic_error"
                else "Speech service isn't reachable right now, boss."
            )
            speak(msg, ui, stop_check=stop_check)
            active_event.clear()
            ui.set_running(False)
            break

        if not query or status in {"timeout", "unrecognized"}:
            consecutive_misses += 1
            if consecutive_misses == 2:
                speak("I'm still listening, boss.", ui, stop_check=stop_check)
            continue

        consecutive_misses = 0
        if query.strip() in _SLEEP_COMMANDS:
            speak("Going back to standby, boss.", ui, stop_check=stop_check)
            active_event.clear()
            ui.set_running(False)
            break

        ui.set_state("thinking", "THINKING")
        response = agent.ask(query)
        if stop_check():
            break
        speak(response, ui, stop_check=stop_check)
        time.sleep(0.1)


def agent_loop(
    ui: JarvisUI,
    active_event: threading.Event,
    exit_event: threading.Event,
) -> None:
    """Background worker managing Start/Stop continuous voice sessions."""
    agent = JarvisAgent()
    try:
        while not exit_event.is_set():
            if not active_event.wait(timeout=0.1):
                continue
            if exit_event.is_set():
                break
            try:
                run_active_session(agent, ui, active_event, exit_event)
            except Exception as exc:
                print(f"Session error: {type(exc).__name__}")
                active_event.clear()
                ui.set_running(False)
                ui.set_state("idle", "ERROR — Click to Start")
            finally:
                if not active_event.is_set() and not exit_event.is_set():
                    ui.set_running(False)
    finally:
        agent.close()


def main() -> None:
    active_event = threading.Event()
    exit_event = threading.Event()

    def on_start() -> None:
        active_event.set()

    def on_stop() -> None:
        active_event.clear()
        stop_speaking()

    def on_close() -> None:
        active_event.clear()
        exit_event.set()
        stop_speaking()
        cancel_all_timers()

    ui = JarvisUI(
        on_start_callback=on_start,
        on_stop_callback=on_stop,
        on_close_callback=on_close,
    )
    worker = threading.Thread(
        target=agent_loop,
        args=(ui, active_event, exit_event),
        daemon=True,
    )
    worker.start()
    try:
        ui.mainloop()
    finally:
        on_close()
        worker.join(timeout=1.0)


if __name__ == "__main__":
    main()