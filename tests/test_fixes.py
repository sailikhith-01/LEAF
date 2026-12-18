import queue
import threading
import unittest
from unittest.mock import MagicMock, patch

from agent.brain import LeafAgent
import audio.stt as stt_mod
import speech_recognition as sr
import audio.tts as tts_mod
from config import (
    LLM_CONTEXT_MESSAGES,
    CONFIRM_POST_TTS_SETTLE_SEC,
    STT_ENERGY_THRESHOLD_MAX,
    STT_ENERGY_THRESHOLD_MIN,
    STT_CONFIRMATION_ENERGY_RATIO,
    STT_CONFIRMATION_PHRASE_THRESHOLD_SEC,
    STT_SHORT_AUDIO_PAD_SEC,
    STT_CONFIRMATION_PAUSE_THRESHOLD_SEC,
    STT_CONFIRMATION_NON_SPEAKING_DURATION_SEC,
    STT_LISTEN_SLICE_SEC,
    STT_PAUSE_THRESHOLD_SEC,
)
from tools.pc_actions import close_app, maximize_app, minimize_app, open_app, reopen_closed_tab, type_text
from ui.overlay_ui import LeafUI
import voicechat


class TestPCActionToolsAndAgent(unittest.TestCase):
    def test_reopen_closed_tab_only_sends_chord_to_focused_chrome(self):
        win32con = MagicMock()
        win32con.SW_RESTORE = 9
        win32gui = MagicMock()
        win32gui.IsIconic.return_value = False
        win32gui.GetForegroundWindow.return_value = 123
        with patch("tools.pc_actions._find_target_windows", return_value=([123], "chrome")), \
             patch("tools.pc_actions._window_pid", return_value=456), \
             patch("tools.pc_actions._get_process_image_name", return_value="chrome.exe"), \
             patch("tools.pc_actions._send_key_combo") as send_combo, \
             patch("tools.pc_actions.time.sleep"), \
             patch.dict("sys.modules", {"win32con": win32con, "win32gui": win32gui}):
            self.assertEqual(reopen_closed_tab("chrome"), "Sent Ctrl+Shift+T to Chrome.")
        win32gui.SetForegroundWindow.assert_called_once_with(123)
        send_combo.assert_called_once_with([0x11, 0x10, ord("T")])
        self.assertIn("only be reopened in Chrome", reopen_closed_tab("edge"))
    def test_open_app_aliases_and_uri_and_blocklist(self):
        with patch("tools.pc_actions._resolve_safe_executable", return_value=r"C:\Windows\System32\calc.exe"), \
             patch("tools.pc_actions.subprocess.Popen") as mock_popen:
            self.assertEqual(open_app("open calc"), "Opened calculator.")
            self.assertEqual(mock_popen.call_args.args[0], [r"C:\Windows\System32\calc.exe"])
            self.assertFalse(mock_popen.call_args.kwargs["shell"])

        with patch("tools.pc_actions.os.startfile") as mock_start:
            self.assertEqual(open_app("settings"), "Opened settings.")
            mock_start.assert_called_once_with("ms-settings:")

        self.assertIn("not in the safe app list", open_app("powershell"))

    def test_close_app_uses_wm_close_and_protects_explorer_taskkill(self):
        with patch("tools.pc_actions._close_matching_windows", return_value=1):
            self.assertEqual(close_app("notepad"), "Closed notepad.")

        with patch("tools.pc_actions._close_matching_windows", return_value=0), \
             patch("tools.pc_actions.subprocess.run") as mock_run:
            self.assertEqual(close_app("explorer"), "No open explorer windows found.")
            mock_run.assert_not_called()

        self.assertIn("not in the safe app list", close_app("svchost"))

    def test_close_app_taskkill_fallback_uses_shell_false(self):
        with patch("tools.pc_actions._close_matching_windows", return_value=0), \
             patch("tools.pc_actions._resolve_safe_executable", return_value=r"C:\Windows\System32\taskkill.exe"), \
             patch("tools.pc_actions.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            self.assertEqual(close_app("notepad"), "Closed notepad.")
            args, kwargs = mock_run.call_args
            self.assertEqual(args[0], [r"C:\Windows\System32\taskkill.exe", "/IM", "notepad.exe"])
            self.assertFalse(kwargs["shell"])

    def test_minimize_and_maximize_window_tools(self):
        import win32con

        with patch("tools.pc_actions._find_target_windows", return_value=([101], "the current window")), \
             patch("win32gui.ShowWindow") as mock_show:
            self.assertEqual(minimize_app("current"), "Minimized the current window.")
            mock_show.assert_called_once_with(101, win32con.SW_MINIMIZE)

        with patch("tools.pc_actions._find_target_windows", return_value=([202], "notepad")), \
             patch("win32gui.ShowWindow") as mock_show:
            self.assertEqual(maximize_app("notepad"), "Maximized notepad.")
            mock_show.assert_called_once_with(202, win32con.SW_MAXIMIZE)

        with patch("tools.pc_actions._find_target_windows", return_value=([], "notepad")):
            self.assertEqual(minimize_app("notepad"), "Couldn't find an open window for notepad.")

    def test_agent_dispatches_minimize_and_maximize(self):
        agent = LeafAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.minimize_app", return_value="Minimized the current window.") as mock_min, \
             patch("agent.brain.maximize_app", return_value="Maximized notepad.") as mock_max:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '{"tool": "minimize_app", "arg": "this"}'}}]
            }
            mock_post.return_value = mock_resp
            self.assertEqual(agent.ask("minimize this"), "Minimized the current window.")
            mock_min.assert_called_once_with("this")

            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '{"tool": "maximize_app", "arg": "notepad"}'}}]
            }
            self.assertEqual(agent.ask("maximize notepad"), "Maximized notepad.")
            mock_max.assert_called_once_with("notepad")

    def test_type_text_strips_control_chars_and_uses_send_input(self):
        with patch("tools.pc_actions._send_unicode_text") as mock_send:
            res = type_text("Hello\nWorld\t!", delay_sec=0)
            self.assertEqual(res, "Typed the text into the active window.")
            mock_send.assert_called_once_with("HelloWorld!")

        self.assertEqual(type_text("\n\r\t", delay_sec=0), "No printable text provided to type.")

    def test_agent_requires_confirmation_for_type_and_uses_compact_history(self):
        agent = LeafAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.type_text", return_value="Typed the text into the active window.") as mock_type:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '```json\n{"tool": "type_text", "arg": "hello world"}\n```'}}]
            }
            mock_post.return_value = mock_resp

            prompt = agent.ask("type hello world")
            self.assertIn("Please confirm", prompt)
            mock_type.assert_not_called()

            res = agent.ask("yes")
            self.assertEqual(res, "Typed the text into the active window.")
            mock_type.assert_called_once_with("hello world")

            mock_resp.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
            for i in range(6):
                agent.ask(f"turn {i}")
            sent_messages = mock_post.call_args.kwargs["json"]["messages"]
            self.assertEqual(len(sent_messages), 1 + LLM_CONTEXT_MESSAGES)


class TestLatencyAndSessionLifecycleFixes(unittest.TestCase):
    def test_stt_calibrates_once_and_supports_stop_check(self):
        self.assertLessEqual(stt_mod._recognizer.pause_threshold, 0.55)
        self.assertEqual(stt_mod._recognizer.pause_threshold, STT_PAUSE_THRESHOLD_SEC)

        with patch("audio.stt._calibrated", False), \
             patch("audio.stt.sr.Microphone") as mock_mic, \
             patch.object(stt_mod._recognizer, "adjust_for_ambient_noise") as mock_adj:
            mock_mic.return_value.__enter__.return_value = MagicMock()
            stt_mod._recognizer.energy_threshold = 99999
            self.assertTrue(stt_mod.calibrate_mic())
            self.assertTrue(stt_mod.calibrate_mic())
            mock_adj.assert_called_once()
            self.assertLessEqual(stt_mod._recognizer.energy_threshold, STT_ENERGY_THRESHOLD_MAX)
            self.assertGreaterEqual(stt_mod._recognizer.energy_threshold, STT_ENERGY_THRESHOLD_MIN)

        text, status = stt_mod.listen_with_status(stop_check=lambda: True)
        self.assertEqual((text, status), ("", "stopped"))
    def test_stt_rechecks_stop_after_short_microphone_wait(self):
        stopped = threading.Event()
        microphone = MagicMock()
        microphone.return_value.__enter__.return_value = MagicMock()
        def wait_for_audio(_source, timeout, phrase_time_limit):
            self.assertLessEqual(timeout, 0.1)
            self.assertGreater(phrase_time_limit, 0)
            self.assertIsNotNone(_source)
            stopped.set()
            raise stt_mod.sr.WaitTimeoutError()
        with patch("audio.stt._calibrated", True), \
             patch("audio.stt.STT_LISTEN_SLICE_SEC", 0.1), \
             patch("audio.stt.sr.Microphone", microphone), \
             patch.object(stt_mod._recognizer, "listen", side_effect=wait_for_audio):
            result = stt_mod.listen_with_status(stop_check=stopped.is_set)
        self.assertEqual(result, ("", "stopped"))
    def test_stt_yes_no_profile_stays_above_room_noise_accepts_short_words_and_restores(self):
        r = stt_mod._recognizer
        original = (r.energy_threshold, r.dynamic_energy_threshold, r.pause_threshold,
                    r.non_speaking_duration, r.phrase_threshold)
        r.energy_threshold = 900
        r.dynamic_energy_threshold = True
        r.pause_threshold = STT_PAUSE_THRESHOLD_SEC
        r.non_speaking_duration = 0.3
        r.phrase_threshold = 0.3
        microphone = MagicMock()
        microphone.return_value.__enter__.return_value = MagicMock()
        clip = sr.AudioData(b"\x01\x00" * 1600, 16000, 2)
        seen = {}

        def listen(_source, timeout, phrase_time_limit):
            self.assertLessEqual(timeout, 0.3)
            self.assertEqual(phrase_time_limit, 4)
            # ambient = 900 / 1.5 = 600, so the yes/no threshold is 600 * ratio: lower than normal, never below noise
            seen["threshold"] = r.energy_threshold
            self.assertEqual(r.pause_threshold, stt_mod.STT_CONFIRMATION_PAUSE_THRESHOLD_SEC)
            self.assertEqual(r.non_speaking_duration, stt_mod.STT_CONFIRMATION_NON_SPEAKING_DURATION_SEC)
            self.assertEqual(r.phrase_threshold, STT_CONFIRMATION_PHRASE_THRESHOLD_SEC)
            self.assertTrue(r.dynamic_energy_threshold)
            return clip

        google = {"alternative": [{"transcript": "Know"}, {"transcript": "no"}, {"transcript": "no"}, {"transcript": "now"}]}
        try:
            with patch("audio.stt._calibrated", True), \
                 patch("audio.stt.sr.Microphone", microphone), \
                 patch.object(r, "listen", side_effect=listen), \
                 patch.object(r, "recognize_google", return_value=google) as recognize:
                result = stt_mod.listen_with_alternatives(phrase_time_limit=4, short_utterance=True)
            self.assertEqual(result, (["know", "no", "now"], "ok"))      # ranked, lower-cased, de-duplicated
            self.assertAlmostEqual(seen["threshold"], 600 * STT_CONFIRMATION_ENERGY_RATIO)
            self.assertGreater(seen["threshold"], 600)                   # never below the room noise
            padded = recognize.call_args.args[0]
            self.assertEqual(len(padded.frame_data), len(clip.frame_data) + 2 * int(16000 * STT_SHORT_AUDIO_PAD_SEC) * 2)
            self.assertTrue(recognize.call_args.kwargs["show_all"])
            self.assertEqual(
                (r.energy_threshold, r.dynamic_energy_threshold, r.pause_threshold, r.non_speaking_duration, r.phrase_threshold),
                (900, True, STT_PAUSE_THRESHOLD_SEC, 0.3, 0.3),
            )
        finally:
            (r.energy_threshold, r.dynamic_energy_threshold, r.pause_threshold,
             r.non_speaking_duration, r.phrase_threshold) = original

    def test_stt_wait_can_be_interrupted_by_a_button_tap(self):
        microphone = MagicMock()
        microphone.return_value.__enter__.return_value = MagicMock()
        tapped = threading.Event()

        def wait_for_audio(_source, timeout, phrase_time_limit):
            tapped.set()
            raise sr.WaitTimeoutError()

        with patch("audio.stt._calibrated", True), \
             patch("audio.stt.sr.Microphone", microphone), \
             patch.object(stt_mod._recognizer, "listen", side_effect=wait_for_audio):
            result = stt_mod.listen_with_alternatives(short_utterance=True, interrupt_check=tapped.is_set)
        self.assertEqual(result, ([], "interrupted"))

    def test_tts_finishes_each_sentence_without_normal_stop(self):
        class FakeEngine:
            def __init__(self):
                self.said = []
                self.busy = False
                self.iterations = 0
                self.start_modes = []
                self.end_count = 0
                self.stop_count = 0
            def setProperty(self, _name, _value):
                pass
            def say(self, sentence):
                self.said.append(sentence)
                self.busy = True
            def startLoop(self, use_driver_loop):
                self.start_modes.append(use_driver_loop)
                self.iterations = 0
            def iterate(self):
                self.iterations += 1
                if self.iterations >= 2:
                    self.busy = False
            def isBusy(self):
                return self.busy
            def endLoop(self):
                self.end_count += 1
            def stop(self):
                self.stop_count += 1
        mock_engine = FakeEngine()
        with patch("audio.tts._engine", None), \
             patch("audio.tts._engine_thread_id", None), \
             patch("audio.tts.pyttsx3.init", return_value=mock_engine) as mock_init:
            tts_mod.speak("First sentence. Second sentence!")
            tts_mod.speak("Third reply.")
            self.assertEqual(mock_init.call_count, 3)
            self.assertEqual(mock_engine.said, ["First sentence.", "Second sentence!", "Third reply."])
            self.assertEqual(mock_engine.start_modes, [False, False, False])
            self.assertEqual(mock_engine.end_count, 3)
            self.assertEqual(mock_engine.stop_count, 0)
            self.assertIsNone(tts_mod._engine)
    def test_tts_reinitializes_after_driver_error(self):
        broken_engine = MagicMock()
        broken_engine.startLoop.side_effect = RuntimeError("driver loop failed")
        class RecoveredEngine:
            def __init__(self):
                self.said = []
                self.busy = False
            def setProperty(self, _name, _value):
                pass
            def say(self, sentence):
                self.said.append(sentence)
                self.busy = True
            def startLoop(self, _use_driver_loop):
                pass
            def iterate(self):
                self.busy = False
            def isBusy(self):
                return self.busy
            def endLoop(self):
                pass
            def stop(self):
                pass
        recovered_engine = RecoveredEngine()
        with patch("audio.tts._engine", None), \
             patch("audio.tts._engine_thread_id", None), \
             patch("audio.tts.pyttsx3.init", side_effect=[broken_engine, recovered_engine]) as mock_init:
            tts_mod.speak("Recovered reply.")
        self.assertEqual(mock_init.call_count, 2)
        self.assertEqual(recovered_engine.said, ["Recovered reply."])
    def test_tts_recovers_after_stalled_driver_loop(self):
        class StalledEngine:
            def __init__(self):
                self.stop_count = 0
            def setProperty(self, _name, _value):
                pass
            def say(self, _sentence):
                pass
            def startLoop(self, _use_driver_loop):
                pass
            def iterate(self):
                pass
            def isBusy(self):
                return True
            def endLoop(self):
                pass
            def stop(self):
                self.stop_count += 1
        class RecoveredEngine:
            def __init__(self):
                self.said = []
                self.busy = False
            def setProperty(self, _name, _value):
                pass
            def say(self, sentence):
                self.said.append(sentence)
                self.busy = True
            def startLoop(self, _use_driver_loop):
                pass
            def iterate(self):
                self.busy = False
            def isBusy(self):
                return self.busy
            def endLoop(self):
                pass
            def stop(self):
                pass
        stalled_engine = StalledEngine()
        recovered_engine = RecoveredEngine()
        with patch("audio.tts._engine", None), \
             patch("audio.tts._engine_thread_id", None), \
             patch("audio.tts.pyttsx3.init", side_effect=[stalled_engine, recovered_engine]) as mock_init, \
             patch("audio.tts.time.monotonic", side_effect=[0.0, 20.0, 20.0, 20.0]):
            tts_mod.speak("Stall recovered.")
        self.assertEqual(mock_init.call_count, 2)
        self.assertGreater(stalled_engine.stop_count, 0)
        self.assertEqual(recovered_engine.said, ["Stall recovered."])
    def test_stop_speaking_does_not_stop_engine_from_caller_thread(self):
        mock_engine = MagicMock()
        with patch("audio.tts._engine", mock_engine):
            tts_mod.stop_speaking()
            mock_engine.stop.assert_not_called()
            self.assertTrue(tts_mod._stop_requested.is_set())
        tts_mod._stop_requested.clear()

    def test_continuous_session_stops_cleanly_on_stop_event(self):
        active_event = threading.Event()
        exit_event = threading.Event()
        active_event.set()
        ui = MagicMock()
        spoken = []

        def fake_speak(text, _ui=None, rate=190, stop_check=None):
            spoken.append(text)

        listen_seq = [
            ("", "timeout"),
            ("", "timeout"),
            ("what time is it", "ok"),
        ]

        def fake_listen(_ui=None, stop_check=None):
            if listen_seq:
                return listen_seq.pop(0)
            active_event.clear()
            return ("", "stopped")

        mock_agent = MagicMock()
        mock_agent.has_pending_action = False
        mock_agent.ask_streaming.return_value = ("The time is 11:55 PM.", False)

        with patch("voicechat.calibrate_mic", return_value=True), \
             patch("voicechat.speak", side_effect=fake_speak), \
             patch("voicechat.listen_with_status", side_effect=fake_listen), \
             patch("voicechat.time.sleep"):
            voicechat.run_active_session(mock_agent, ui, active_event, exit_event)

        self.assertIn("Online and ready, boss.", spoken)
        self.assertIn("I'm still listening, boss.", spoken)
        self.assertIn("The time is 11:55 PM.", spoken)
    def test_pending_action_listens_in_short_utterance_mode_and_passes_every_alternative(self):
        active_event = threading.Event()
        exit_event = threading.Event()
        active_event.set()
        ui = MagicMock()
        agent = MagicMock()
        agent.has_pending_action = True
        agent.answer_confirmation.return_value = "Closed notepad."
        calls = []

        def fake_listen(_ui=None, phrase_time_limit=None, stop_check=None, short_utterance=False, interrupt_check=None, accept=None):
            calls.append((phrase_time_limit, short_utterance, callable(interrupt_check)))
            if len(calls) == 1:
                return ["yeah", "yes"], "ok"
            active_event.clear()
            return [], "stopped"

        with patch("voicechat.calibrate_mic"), \
             patch("voicechat.speak"), \
             patch("voicechat.listen_with_alternatives", side_effect=fake_listen), \
             patch("voicechat.time.sleep") as sleep:
            voicechat.run_active_session(agent, ui, active_event, exit_event)
        self.assertEqual(calls[0], (voicechat.CONFIRM_LISTEN_LIMIT_SEC, True, True))
        sleep.assert_any_call(CONFIRM_POST_TTS_SETTLE_SEC)
        agent.answer_confirmation.assert_called_once_with(["yeah", "yes"])
        agent.ask.assert_not_called()
        agent.ask_streaming.assert_not_called()
        ui.show_confirm_buttons.assert_called()

    def test_button_tap_answers_the_question_without_listening(self):
        active_event = threading.Event()
        exit_event = threading.Event()
        active_event.set()
        ui = MagicMock()
        ui.confirm_queue = queue.Queue()
        ui.confirm_queue.put("yes")
        agent = MagicMock()
        agent.has_pending_action = True
        agent.answer_confirmation.side_effect = lambda _c: (active_event.clear(), "Done.")[1]
        with patch("voicechat.calibrate_mic"), patch("voicechat.speak"), patch("voicechat.time.sleep"), \
             patch("voicechat.listen_with_alternatives") as listen:
            voicechat.run_active_session(agent, ui, active_event, exit_event)
        listen.assert_not_called()
        agent.answer_confirmation.assert_called_once_with(["yes"])

    def test_late_tap_is_dropped_so_it_cannot_answer_the_next_question(self):
        ui = MagicMock()
        ui.confirm_queue = queue.Queue()
        ui.confirm_queue.put("yes")
        voicechat._drain_buttons(ui)
        self.assertTrue(ui.confirm_queue.empty())

    def test_confirmation_misses_print_the_stt_status(self):
        active_event = threading.Event()
        exit_event = threading.Event()
        active_event.set()
        agent = MagicMock()
        agent.has_pending_action = True
        listen_count = 0

        def fake_listen(_ui=None, phrase_time_limit=None, stop_check=None, short_utterance=False, interrupt_check=None, accept=None):
            nonlocal listen_count
            listen_count += 1
            if listen_count == 1:
                return [], "timeout"
            active_event.clear()
            return [], "stopped"

        with patch("voicechat.calibrate_mic"), \
             patch("voicechat.speak"), \
             patch("voicechat.listen_with_alternatives", side_effect=fake_listen), \
             patch("voicechat.time.sleep"), \
             patch("builtins.print") as printed:
            voicechat.run_active_session(agent, MagicMock(), active_event, exit_event)
        printed.assert_called_once_with("Confirmation STT returned timeout.")

    def test_yes_no_buttons_feed_the_queue_and_ignore_stale_taps(self):
        ui = LeafUI(on_start_callback=lambda: None, on_stop_callback=lambda: None)
        try:
            ui._answer_confirmation("yes")                    # buttons hidden: ignored
            self.assertTrue(ui.confirm_queue.empty())
            ui.show_confirm_buttons()
            ui.update()
            self.assertEqual(ui.confirm_frame.winfo_manager(), "pack")
            ui.yes_btn.invoke()
            self.assertEqual(ui.confirm_queue.get_nowait(), "yes")
            ui.no_btn.invoke()
            ui.yes_btn.invoke()
            self.assertEqual(ui.confirm_queue.get_nowait(), "yes")   # only the latest tap is kept
            self.assertTrue(ui.confirm_queue.empty())
            ui.no_btn.invoke()
            ui.hide_confirm_buttons()
            ui.update()
            self.assertEqual(ui.confirm_frame.winfo_manager(), "")
            self.assertTrue(ui.confirm_queue.empty())                # hiding drops unread taps
        finally:
            ui._on_close()

    def test_orb_ui_has_no_textbox_and_toggles_cleanly(self):
        started = []
        stopped = []
        ui = LeafUI(
            on_start_callback=lambda: started.append(True),
            on_stop_callback=lambda: stopped.append(True),
        )
        try:
            self.assertEqual(ui.resizable(), (True, True))
            self.assertEqual((ui._min_width, ui._min_height), (360, 440))
            self.assertFalse(hasattr(ui, "chat_box"))
            self.assertEqual(ui.toggle_btn.cget("text"), "Start")
            ui._on_canvas_configure(type("Event", (), {"width": 660, "height": 500})())
            self.assertEqual((ui.cx, ui.cy), (330, 250))
            self.assertAlmostEqual(ui.base_radius, 112.0 * (500 / 330))
            ui._on_toggle()
            self.assertEqual(len(started), 1)
            self.assertEqual(ui.toggle_btn.cget("text"), "Stop")
            ui._on_toggle()
            self.assertEqual(len(stopped), 1)
            self.assertEqual(ui.toggle_btn.cget("text"), "Start")
            worker = MagicMock()
            worker.ident = 123
            ui.worker_thread = worker
        finally:
            ui._on_close()
        worker.join.assert_called_once_with(timeout=0.5)


if __name__ == "__main__":
    unittest.main()
