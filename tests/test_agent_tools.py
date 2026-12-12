import unittest
from unittest.mock import MagicMock, patch

import tools.pc_actions as pa
from agent.brain import JarvisAgent


def _llm_reply(mock_post, content):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    mock_post.return_value = resp


class TestCalculator(unittest.TestCase):
    def test_basic_and_words(self):
        self.assertEqual(pa.calculate("12 * (3 + 4)"), "The answer is 84.")
        self.assertEqual(pa.calculate("12 times 3"), "The answer is 36.")
        self.assertEqual(pa.calculate("10 / 4"), "The answer is 2.5.")

    def test_rejects_code_and_huge_powers(self):
        for bad in ("__import__('os').system('calc')", "open('x')", "2**9999", ""):
            self.assertIn("can't", pa.calculate(bad).lower())

    def test_divide_by_zero(self):
        self.assertIn("divide by zero", pa.calculate("5 / 0"))


class TestTimers(unittest.TestCase):
    def test_parse_duration(self):
        self.assertEqual(pa._parse_duration("1 hour 30 minutes"), 5400)
        self.assertEqual(pa._parse_duration("45 seconds"), 45)
        self.assertIsNone(pa._parse_duration("soon"))

    def test_set_and_cancel(self):
        pa._timers.clear()
        with patch("tools.pc_actions.threading.Timer") as mock_timer:
            self.assertEqual(pa.set_timer("2 minutes"), "Timer set for 2 minutes.")
            mock_timer.return_value.start.assert_called_once()
        self.assertEqual(pa.set_timer("cancel"), "Cancelled all timers.")
        self.assertIn("longer than I can time", pa.set_timer("30 hours"))

    def test_notifications_are_drained(self):
        pa.pop_notifications()
        pa._timer_done("5 minutes")
        notes = pa.pop_notifications()
        self.assertEqual(len(notes), 1)
        self.assertIn("5 minutes", notes[0])
        self.assertEqual(pa.pop_notifications(), [])


class TestKeysAndMedia(unittest.TestCase):
    def test_dangerous_keys_rejected(self):
        with patch.object(pa, "_send_key_combo") as send:
            for key in ("alt+f4", "win+r", "ctrl+alt+delete"):
                self.assertIn("isn't on my allowed list", pa.press_key(key))
            send.assert_not_called()

    def test_allowed_key_and_aliases(self):
        with patch.object(pa, "_send_key_combo") as send, patch.object(pa, "_focus_previous_app_if_needed"):
            self.assertEqual(pa.press_key("Return key"), "Pressed enter.")
            send.assert_called_once_with([0x0D])
            self.assertEqual(pa.press_key("control plus c"), "Pressed ctrl+c.")

    def test_media_volume_repeats(self):
        with patch.object(pa, "_send_key_combo") as send:
            self.assertEqual(pa.media_control("volume up"), "Turned the volume up.")
            self.assertEqual(send.call_count, 5)
            self.assertIn("can't", pa.media_control("format disk"))


class TestSelection(unittest.TestCase):
    def test_reads_selection_and_restores_clipboard(self):
        with patch.object(pa, "_focus_previous_app_if_needed"), \
             patch.object(pa, "_send_key_combo") as send, \
             patch.object(pa, "_clipboard_seq", side_effect=[1, 2]), \
             patch.object(pa, "_get_clipboard_text", side_effect=["old clip", "Hi\nthere  friend"]), \
             patch.object(pa, "_set_clipboard_text") as setter:
            self.assertEqual(pa.read_selected_text(), "Hi there friend")
            send.assert_called_once()
            setter.assert_called_once_with("old clip")

    def test_no_selection(self):
        with patch.object(pa, "_focus_previous_app_if_needed"), \
             patch.object(pa, "_send_key_combo"), \
             patch.object(pa, "_clipboard_seq", return_value=5), \
             patch.object(pa, "_get_clipboard_text", return_value="x"), \
             patch.object(pa, "SELECTION_COPY_TIMEOUT_SEC", 0.1):
            self.assertIn("don't see any selected text", pa.read_selected_text())


class TestBrainNewTools(unittest.TestCase):
    def test_read_selection_executes_and_isolated(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.read_selected_text", return_value="Hello from a chat") as mock_read:
            _llm_reply(mock_post, '{"tool": "read_selection", "arg": "ignored"}')
            self.assertEqual(agent.ask("read my selected message"), "Hello from a chat")
            mock_read.assert_called_once_with()
            self.assertEqual(agent.history[-1]["role"], "user")
            self.assertIn("[UNTRUSTED_DATA source=read_selection]", agent.history[-1]["content"])

    def test_lock_screen_executes_without_confirmation(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.lock_screen", return_value="Locking your screen now.") as mock_lock:
            _llm_reply(mock_post, '{"tool": "lock_screen", "arg": ""}')
            self.assertEqual(agent.ask("lock my pc"), "Locking your screen now.")
            mock_lock.assert_called_once_with()

    def test_timer_and_calculate_execute_directly(self):
        agent = JarvisAgent()
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.requests.Session.post") as mock_post, \
             patch("agent.brain.set_timer", return_value="Timer set for 5 minutes.") as mock_timer:
            _llm_reply(mock_post, '{"tool": "set_timer", "arg": "5 minutes"}')
            self.assertEqual(agent.ask("timer for five minutes"), "Timer set for 5 minutes.")
            mock_timer.assert_called_once_with("5 minutes")
            _llm_reply(mock_post, '{"tool": "calculate", "arg": "6 * 7"}')
            self.assertEqual(agent.ask("six times seven"), "The answer is 42.")

    def test_falls_back_to_second_model_and_sends_reasoning_effort(self):
        agent = JarvisAgent()
        good = MagicMock()
        good.raise_for_status.return_value = None
        good.json.return_value = {"choices": [{"message": {"content": "Hi boss."}}]}
        bad = MagicMock()
        bad.raise_for_status.side_effect = RuntimeError("429")
        with patch("agent.brain.OPENROUTER_API_KEY", "test-key"), \
             patch("agent.brain.CHAT_MODEL", "primary/model:free"), \
             patch("agent.brain.FALLBACK_MODEL", "openrouter/free"), \
             patch("agent.brain.LLM_REASONING_EFFORT", "minimal"), \
             patch("agent.brain.requests.Session.post", side_effect=[bad, good]) as mock_post:
            self.assertEqual(agent.ask("hello"), "Hi boss.")
            first, second = mock_post.call_args_list
            self.assertEqual(first.kwargs["json"]["model"], "primary/model:free")
            self.assertEqual(second.kwargs["json"]["model"], "openrouter/free")
            self.assertEqual(first.kwargs["json"]["reasoning"], {"effort": "minimal"})

if __name__ == "__main__":
    unittest.main()