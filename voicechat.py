import queue
import threading
import time

from agent.brain import LeafAgent
from agent.confirmation import classify_confirmation
from agent.latency import TurnTimer
from audio import (
    calibrate_mic,
    last_timings,
    listen_with_alternatives,
    listen_with_status,
    speak,
    stop_speaking,
    warm_up_async,
)
from config import (
    CONFIRM_LISTEN_LIMIT_SEC,
    CONFIRM_MAX_RETRIES,
    CONFIRM_POST_TTS_SETTLE_SEC,
    SHOW_TIMINGS,
    STREAM_REPLIES,
)
from tools.remainder import restore_reminders
from ui.overlay_ui import LeafUI

_SLEEP_COMMANDS = {
    "go to sleep", "exit", "bye", "goodbye", "sleep", "standby", "stand by",
    "stop listening", "that's all", "thats all",
}


def _button_queue(ui):
    """The UI's Yes/No tap queue (None for a UI without buttons)."""
    q = getattr(ui, "confirm_queue", None)
    return q if isinstance(q, queue.Queue) else None


def _button_waiting(ui) -> bool:
    q = _button_queue(ui)
    return bool(q is not None and not q.empty())


def _button_answer(ui) -> str | None:
    q = _button_queue(ui)
    if q is None:
        return None
    try:
        return q.get_nowait()
    except queue.Empty:
        return None


def _drain_buttons(ui) -> None:
    while _button_answer(ui) is not None:
        pass


def _show_buttons(ui) -> None:
    show = getattr(ui, "show_confirm_buttons", None)
    if callable(show):
        show()


def _hide_buttons(ui) -> None:
    hide = getattr(ui, "hide_confirm_buttons", None)
    if callable(hide):
        hide()


def _speak_pending_notifications(agent: LeafAgent, ui: LeafUI, stop_check) -> None:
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
    agent: LeafAgent,
    ui: LeafUI,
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
    confirm_misses = 0
    while not stop_check():
        _speak_pending_notifications(agent, ui, stop_check)
        if stop_check():
            break

        pending = agent.has_pending_action
        if pending:
            # Yes/No mode: the Yes/No buttons are showing and the mic uses the short-word profile.
            _show_buttons(ui)
            time.sleep(CONFIRM_POST_TTS_SETTLE_SEC)
            if stop_check():
                break
            tapped = _button_answer(ui)
            if tapped:
                candidates, status = [tapped], "ok"
            else:
                kind = agent.pending_kind
                candidates, status = listen_with_alternatives(
                    ui,
                    phrase_time_limit=CONFIRM_LISTEN_LIMIT_SEC,
                    stop_check=stop_check,
                    short_utterance=True,
                    interrupt_check=lambda: _button_waiting(ui),
                    # if the local model's answer isn't clearly yes/no, Google gets a second try
                    accept=lambda texts: classify_confirmation(texts, kind) is not None,
                )
                if status == "interrupted":
                    tapped = _button_answer(ui)
                    candidates, status = ([tapped], "ok") if tapped else ([], "timeout")
        else:
            confirm_misses = 0
            _hide_buttons(ui)
            heard, status = listen_with_status(ui, stop_check=stop_check)
            candidates = [heard] if heard else []
        query = candidates[0] if candidates else ""
        if status == "stopped" or stop_check():
            break
        if agent.has_pending_action and status in {"timeout", "unrecognized"}:
            print(f"Confirmation STT returned {status}.")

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
            if agent.has_pending_action:
                confirm_misses += 1
                if confirm_misses > CONFIRM_MAX_RETRIES:
                    agent.cancel_pending("no spoken answer")
                    confirm_misses = 0
                    speak("I didn't hear a yes or no, so I cancelled that, boss.", ui, stop_check=stop_check)
                else:
                    speak("Please say yes or no, or tap a button.", ui, stop_check=stop_check)
            elif consecutive_misses == 2:
                speak("I'm still listening, boss.", ui, stop_check=stop_check)
            continue

        consecutive_misses = 0
        confirm_misses = 0
        if query.strip() in _SLEEP_COMMANDS:
            if agent.has_pending_action:
                agent.cancel_pending("going to standby")
            speak("Going back to standby, boss.", ui, stop_check=stop_check)
            active_event.clear()
            ui.set_running(False)
            break

        ui.set_state("thinking", "THINKING")
        timer = TurnTimer()
        heard = last_timings()
        if heard.get("recognize_sec"):
            timer.set("hear", heard["recognize_sec"], heard.get("engine", ""))
        first_word = {"seen": False}

        def on_sentence(sentence: str) -> None:
            if not first_word["seen"]:
                first_word["seen"] = True
                timer.lap("think")
            speak(sentence, ui, stop_check=stop_check)

        if pending:
            response, already_spoken = agent.answer_confirmation(candidates), False
        elif STREAM_REPLIES:
            response, already_spoken = agent.ask_streaming(query, on_sentence=on_sentence)
        else:
            response, already_spoken = agent.ask(query), False
        _drain_buttons(ui)  # a late tap must never answer the NEXT question
        if stop_check():
            break
        if not first_word["seen"]:
            timer.lap("think")
        if not already_spoken:
            speak(response, ui, stop_check=stop_check)
        timer.lap("speak")
        if SHOW_TIMINGS:
            print(f"Timing | {timer.summary()}")
        if not agent.has_pending_action:
            time.sleep(0.1)


def agent_loop(
    agent: LeafAgent,
    ui: LeafUI,
    active_event: threading.Event,
    exit_event: threading.Event,
) -> None:
    """Background worker managing Start/Stop continuous voice sessions."""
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
                if agent.has_pending_action:
                    agent.cancel_pending("session ended")
                _hide_buttons(ui)
                if not active_event.is_set() and not exit_event.is_set():
                    ui.set_running(False)
    finally:
        agent.close()


def main() -> None:
    active_event = threading.Event()
    exit_event = threading.Event()
    agent = LeafAgent()
    warm_up_async()   # load the local speech model in the background
    agent.warm_up()   # open the connection to the model in the background
    try:
        restore_reminders()  # re-arm saved reminders; missed ones are announced at the first Start
    except Exception as exc:
        print(f"Reminder restore skipped: {type(exc).__name__}")

    def on_start() -> None:
        active_event.set()

    def on_stop() -> None:
        active_event.clear()
        agent.request_cancel()  # abort an in-flight model request so Stop feels instant
        stop_speaking()
    def on_close() -> None:
        active_event.clear()
        exit_event.set()
        agent.request_cancel()
        stop_speaking()

    ui = LeafUI(
        on_start_callback=on_start,
        on_stop_callback=on_stop,
        on_close_callback=on_close,
    )
    worker = threading.Thread(
        target=agent_loop,
        args=(agent, ui, active_event, exit_event),
        daemon=True,
    )
    ui.worker_thread = worker
    worker.start()
    ui.mainloop()


if __name__ == "__main__":
    main()
