import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from agent.brain import JarvisAgent
import audio.stt as stt_mod
import audio.tts as tts_mod
from config import (
    LLM_CONTEXT_MESSAGES,
    STT_ENERGY_THRESHOLD_MAX,
    STT_ENERGY_THRESHOLD_MIN,
    STT_PAUSE_THRESHOLD_SEC,
)
from tools.pc_actions import (
    _resolve_safe_executable,
    SAFE_APP_SPECS,
    close_app,
    maximize_app,
    minimize_app,
    open_app,
    open_new_tab,
    press_key,
    type_text,
)
from ui.overlay_ui import JarvisUI
import voicechat


class TestPCActionToolsAndAgent(unittest.TestCase):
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

    def test_open_new_tab_chrome_and_url_validation(self):
        chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        with patch("tools.pc_actions._resolve_safe_executable", return_value=chrome_path), \
             patch("tools.pc_actions.subprocess.Popen") as mock_popen:
            self.assertEqual(open_new_tab(""), "Opened a new tab in Chrome.")
            mock_popen.assert_called_with([chrome_path, "--new-tab", "chrome://newtab"], shell=False)

            self.assertEqual(open_new_tab("github.com"), "Opened a new tab in Chrome.")
            mock_popen.assert_called_with([chrome_path, "--new-tab", "https://github.com"], shell=False)

            mock_popen.reset_mock()
            self.assertEqual(
                open_new_tab("javascript:alert(1)"),
                "I can only open blank tabs or safe web URLs in Chrome.",
            )
            mock_popen.assert_not_called()

        with patch("tools.pc_actions._focus_previous_app_if_needed"), \
             patch("tools.pc_actions._send_key_combo") as mock_combo:
            self.assertEqual(press_key("new tab"), "Pressed ctrl+t.")
            mock_combo.assert_called_once_with([0x11, ord("T")])

    def test_agent_dispatches_open_new_tab(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.open_new_tab", return_value="Opened a new tab in Chrome.") as mock_tab:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '{"tool": "open_new_tab", "arg": ""}'}}]
            }
            mock_post.return_value = mock_resp
            self.assertEqual(agent.ask("open a new tab in chrome"), "Opened a new tab in Chrome.")
            mock_tab.assert_called_once_with("")

    def test_agent_closes_brave_directly(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.close_app", return_value="Closed brave.") as mock_close:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '{"tool": "close_app", "arg": "brave browser"}'}}]
            }
            mock_post.return_value = mock_resp
            self.assertEqual(agent.ask("close the Brave browser"), "Closed brave.")
            mock_close.assert_called_once_with("brave browser")

    def test_close_app_uses_wm_close_and_protects_explorer_taskkill(self):
        with patch("tools.pc_actions._close_matching_windows", return_value=1):
            self.assertEqual(close_app("notepad"), "Closed notepad.")

        with patch("tools.pc_actions._close_matching_windows", return_value=0), \
             patch("tools.pc_actions.subprocess.run") as mock_run:
            self.assertEqual(close_app("explorer"), "No open explorer windows found.")
            mock_run.assert_not_called()

        self.assertIn("No open svchost windows found.", close_app("svchost"))

    def test_close_brave_and_other_named_apps(self):
        with patch("tools.pc_actions._close_matching_windows", return_value=1) as mock_close:
            self.assertEqual(close_app("Brave Browser"), "Closed brave.")
            mock_close.assert_called_once_with(SAFE_APP_SPECS["brave"])

            mock_close.reset_mock()
            self.assertEqual(close_app("Acme Editor"), "Closed acme editor.")
            mock_close.assert_called_once_with(
                {
                    "close_exes": set(),
                    "title_hint": "acme editor",
                    "allow_taskkill": False,
                }
            )

        with patch("tools.pc_actions._close_matching_windows", return_value=0), \
             patch("tools.pc_actions.subprocess.run") as mock_run:
            self.assertEqual(close_app("Acme Editor"), "No open acme editor windows found.")
            mock_run.assert_not_called()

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
        agent = JarvisAgent()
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

    def test_agent_executes_type_text_and_uses_compact_history(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.type_text", return_value="Typed the text into the active window.") as mock_type:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": '```json\n{"tool": "type_text", "arg": "hello world"}\n```'}}]
            }
            mock_post.return_value = mock_resp

            res = agent.ask("type hello world")
            self.assertEqual(res, "Typed the text into the active window.")
            self.assertEqual(mock_type.call_count, 1)
            mock_type.assert_called_with("hello world")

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

    def test_stt_listener_reports_transcript_and_listening_state(self):
        audio = MagicMock()
        ui = MagicMock()
        with patch("audio.stt._calibrated", False), \
             patch("audio.stt.sr.Microphone") as mock_mic, \
             patch.object(stt_mod._recognizer, "listen", return_value=audio), \
             patch.object(stt_mod._recognizer, "recognize_google", return_value="go ahead"), \
             patch("builtins.print") as mock_print:
            mock_mic.return_value.__enter__.return_value = MagicMock()
            self.assertEqual(stt_mod.listen_with_status(ui=ui), ("go ahead", "ok"))
            ui.set_state.assert_called_with("listening", "LISTENING")
            mock_print.assert_called_once_with("You: go ahead", flush=True)

    def test_tts_reuses_engine_and_splits_sentences(self):
        mock_engine = MagicMock()
        with patch("audio.tts._speak_sapi_direct", return_value=False), \
             patch("audio.tts._engine", None), \
             patch("audio.tts._engine_thread_id", None), \
             patch("audio.tts.pyttsx3.init", return_value=mock_engine) as mock_init:
            tts_mod.speak("First sentence. Second sentence!")
            tts_mod.speak("Third reply.")
            mock_init.assert_called_once()
            mock_engine.setProperty.assert_any_call("volume", 1.0)
            self.assertEqual(mock_engine.say.call_count, 3)
            self.assertEqual(mock_engine.runAndWait.call_count, 3)
            mock_engine.stop.assert_not_called()

    def test_tts_sapi_direct_sets_volume_and_stops_promptly(self):
        mock_voice = MagicMock()
        mock_voice.WaitUntilDone.side_effect = [False, True]
        with patch("audio.tts._sapi_voice", None), \
             patch("audio.tts._sapi_thread_id", None), \
             patch("win32com.client.Dispatch", return_value=mock_voice):
            tts_mod.speak("Hello boss.")
            self.assertEqual(mock_voice.Volume, 100)
            mock_voice.Speak.assert_called_once_with("Hello boss.", 1)

        mock_voice.reset_mock()
        mock_voice.WaitUntilDone.side_effect = lambda _ms: (tts_mod.stop_speaking() or False)
        with patch("audio.tts._sapi_voice", None), \
             patch("audio.tts._sapi_thread_id", None), \
             patch("win32com.client.Dispatch", return_value=mock_voice):
            tts_mod.speak("Long sentence that gets stopped.")
            mock_voice.Speak.assert_any_call("", 3)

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
        mock_agent.ask.return_value = "The time is 11:55 PM."

        with patch("voicechat.calibrate_mic", return_value=True), \
             patch("voicechat.speak", side_effect=fake_speak), \
             patch("voicechat.listen_with_status", side_effect=fake_listen), \
             patch("voicechat.time.sleep"):
            voicechat.run_active_session(mock_agent, ui, active_event, exit_event)

        self.assertIn("Online and ready, boss.", spoken)
        self.assertIn("I'm still listening, boss.", spoken)
        self.assertIn("The time is 11:55 PM.", spoken)

    def test_orb_ui_has_no_textbox_and_toggles_and_closes_cleanly(self):
        import time

        started = []
        stopped = []
        closed = []
        ui = JarvisUI(
            on_start_callback=lambda: started.append(True),
            on_stop_callback=lambda: stopped.append(True),
            on_close_callback=lambda: closed.append(True),
        )
        try:
            self.assertFalse(hasattr(ui, "chat_box"))
            self.assertEqual(ui.toggle_btn.cget("text"), "Start")
            ui._on_toggle()
            self.assertEqual(len(started), 1)
            self.assertEqual(ui.toggle_btn.cget("text"), "Stop")
            ui._on_toggle()
            self.assertEqual(len(stopped), 1)
            self.assertEqual(ui.toggle_btn.cget("text"), "Start")
        finally:
            t0 = time.monotonic()
            ui._on_close()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.0)
            self.assertEqual(len(closed), 1)
            self.assertIsNone(ui._animate_after_id)

    def test_agent_loop_exits_promptly_on_close(self):
        import time

        active_event = threading.Event()
        exit_event = threading.Event()
        active_event.set()
        ui = MagicMock()

        def slow_listen(_ui=None, stop_check=None):
            while not (stop_check and stop_check()):
                time.sleep(0.05)
            return ("", "stopped")

        with patch("voicechat.calibrate_mic", return_value=True), \
             patch("voicechat.speak"), \
             patch("voicechat.listen_with_status", side_effect=slow_listen):
            worker = threading.Thread(
                target=voicechat.agent_loop, args=(ui, active_event, exit_event), daemon=True
            )
            worker.start()
            time.sleep(0.1)
            t0 = time.monotonic()
            active_event.clear()
            exit_event.set()
            worker.join(timeout=1.0)
            self.assertFalse(worker.is_alive())
            self.assertLess(time.monotonic() - t0, 1.0)


if __name__ == "__main__":
    unittest.main()