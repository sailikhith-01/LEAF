import os
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import speech_recognition as sr

import audio.stt as stt_mod
from agent.brain import LeafAgent
from agent.confirmation import KIND_ACTION, KIND_CALL, KIND_SEND, NO, YES, classify_confirmation, classify_one
from tools.guardrails import AuditLogger, Guardrails


class TestSingleAnswers(unittest.TestCase):
    def check(self, cases, kind=KIND_ACTION):
        for text, expected in cases:
            self.assertEqual(classify_one(text, kind), expected, (text, kind))

    def test_plain_yes_and_variants(self):
        self.check([("yes", YES), ("Yes.", YES), ("yeah", YES), ("yep", YES), ("yup", YES), ("ya", YES), ("sure", YES),
                    ("okay", YES), ("ok", YES), ("o k", YES), ("do it", YES), ("go ahead", YES), ("uh yeah", YES),
                    ("yes please", YES), ("absolutely", YES), ("yess", YES), ("yas", YES)])

    def test_plain_no_and_variants(self):
        self.check([("no", NO), ("No!", NO), ("nope", NO), ("nah", NO), ("cancel", NO), ("stop", NO), ("don't", NO),
                    ("do not", NO), ("never mind", NO), ("no don't", NO), ("not now", NO), ("noo", NO)])

    def test_common_mishearings_lean_towards_no(self):
        self.check([("know", NO), ("now", NO), ("cancer", NO), ("cancell", NO), ("top", NO)])

    def test_unclear_or_contradictory_is_not_a_decision(self):
        self.check([("", None), ("what", None), ("maybe", None), ("yes no", None), ("yes do not", None),
                    ("shore", None), ("hello there", None)])

    def test_long_chatter_is_not_an_answer(self):
        self.assertIsNone(classify_one("yes I think the weather is really nice today and I like it", KIND_ACTION))

    def test_send_and_call_follow_ups(self):
        self.check([("send", YES), ("send it", YES), ("sent", YES), ("sand", YES), ("yes", YES), ("cancel", NO),
                    ("don't send", NO), ("end", None)], KIND_SEND)
        self.check([("call", YES), ("calling", YES), ("start the call", YES), ("yes", YES), ("cancel", NO),
                    ("don't call", NO), ("cool", None)], KIND_CALL)
        # "send"/"call" only answer their own question, never an ordinary "should I do X?"
        self.assertIsNone(classify_one("send", KIND_ACTION))
        self.assertIsNone(classify_one("call", KIND_ACTION))


class TestAlternativesVoting(unittest.TestCase):
    def test_unclear_top_result_is_rescued_by_the_alternatives(self):
        self.assertEqual(classify_confirmation(["noh", "no"]), NO)
        self.assertEqual(classify_confirmation(["gas", "yes", "yeah"]), YES)
        self.assertEqual(classify_confirmation(["", "yes"]), YES)

    def test_clear_top_result_wins_unless_the_rest_disagree(self):
        self.assertEqual(classify_confirmation(["yes", "yeah", "no"]), YES)
        self.assertIsNone(classify_confirmation(["yes", "no", "know"]))

    def test_ties_and_nothing_heard_ask_again(self):
        self.assertIsNone(classify_confirmation(["maybe", "yes", "no"]))
        self.assertIsNone(classify_confirmation([]))
        self.assertIsNone(classify_confirmation(["", "  "]))

    def test_a_mishearing_can_never_turn_no_into_yes(self):
        for heard in (["know"], ["now"], ["no", "know"], ["nope"], ["cancer"]):
            self.assertNotEqual(classify_confirmation(heard), YES, heard)


class TestBrainUsesAllAlternatives(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._key = patch("agent.brain.OPENROUTER_API_KEY", "test-key")
        self._key.start()
        self.agent = LeafAgent(guardrails=Guardrails(audit=AuditLogger(os.path.join(self._tmp.name, "a.jsonl"))))

    def tearDown(self):
        self._key.stop()
        self._tmp.cleanup()

    def _ask_to_close_notepad(self, mock_post):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"choices": [{"message": {"content": '{"tool": "close_app", "arg": "notepad"}'}}]}
        mock_post.return_value = resp
        self.assertIn("Please confirm", self.agent.ask("close notepad"))

    def test_yes_heard_as_alternatives_runs_the_action(self):
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.close_app", return_value="Closed notepad.") as closer:
            self._ask_to_close_notepad(mp)
            self.assertEqual(self.agent.answer_confirmation(["yeah", "yes"]), "Closed notepad.")
            closer.assert_called_once_with("notepad")

    def test_no_misheard_as_know_cancels_and_runs_nothing(self):
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.close_app") as closer:
            self._ask_to_close_notepad(mp)
            self.assertIn("cancelled", self.agent.answer_confirmation(["know", "now"]))
            closer.assert_not_called()
            self.assertFalse(self.agent.has_pending_action)

    def test_unclear_answer_asks_again_then_cancels_after_the_retry_cap(self):
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.close_app") as closer:
            self._ask_to_close_notepad(mp)
            self.assertIn("yes or a no", self.agent.answer_confirmation(["banana"]))
            self.assertIn("yes or a no", self.agent.answer_confirmation([]))
            self.assertIn("didn't get a clear", self.agent.answer_confirmation(["hmm"]))
            closer.assert_not_called()
            self.assertFalse(self.agent.has_pending_action)

    def test_typed_ask_path_still_works_and_other_chat_is_not_swallowed(self):
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.close_app", return_value="Closed notepad."):
            self._ask_to_close_notepad(mp)
            self.assertEqual(self.agent.ask("Yes."), "Closed notepad.")
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"choices": [{"message": {"content": "Hello, boss."}}]}
        with patch("agent.brain.requests.Session.post", return_value=resp):
            self.assertEqual(self.agent.answer_confirmation(["hello"]), "Hello, boss.")   # nothing pending -> normal chat

    def test_whatsapp_send_follow_up_accepts_send_sand_and_yes(self):
        from tools import whatsapp_tool as wa
        for heard in (["send"], ["sand"], ["yes"], ["yeah"]):
            wa.clear_staged()
            agent = LeafAgent(guardrails=Guardrails(audit=AuditLogger(os.path.join(self._tmp.name, "b.jsonl"))))
            with patch("agent.brain.requests.Session.post") as mp, \
                 patch.object(wa, "load_contacts", return_value={"mom": "919876543210"}), \
                 patch.object(wa, "_open_draft"), \
                 patch.object(wa.pc_actions, "focus_window_by_title", return_value=True), \
                 patch.object(wa.pc_actions, "foreground_window_title", return_value="WhatsApp"), \
                 patch.object(wa.pc_actions, "send_enter_key") as enter:
                resp = MagicMock()
                resp.raise_for_status.return_value = None
                resp.json.return_value = {"choices": [{"message": {"content": '{"tool": "whatsapp_stage", "arg": "mom | hi"}'}}]}
                mp.return_value = resp
                agent.ask("message mom hi")
                agent.answer_confirmation(["yes"])
                self.assertIn("pressed Enter", agent.answer_confirmation(heard), heard)
                enter.assert_called_once()
        wa.clear_staged()


class TestSttShortWordHandling(unittest.TestCase):
    def test_padding_adds_silence_on_both_sides(self):
        clip = sr.AudioData(b"\x05\x00" * 800, 16000, 2)
        padded = stt_mod._pad_with_silence(clip, 0.4)
        pad = int(16000 * 0.4) * 2
        self.assertEqual(len(padded.frame_data), len(clip.frame_data) + 2 * pad)
        self.assertEqual(padded.frame_data[:pad], b"\x00" * pad)
        self.assertEqual(padded.frame_data[pad:pad + len(clip.frame_data)], clip.frame_data)
        self.assertIs(stt_mod._pad_with_silence(clip, 0), clip)

    def test_recognize_returns_ranked_unique_alternatives(self):
        clip = sr.AudioData(b"\x05\x00" * 800, 16000, 2)
        google = {"alternative": [{"transcript": "No."}, {"transcript": "no"}, {"transcript": "Know"}, {"confidence": 1}]}
        with patch.object(stt_mod._recognizer, "recognize_google", return_value=google):
            self.assertEqual(stt_mod._recognize(clip, True), ["no.", "know"])
        with patch.object(stt_mod._recognizer, "recognize_google", return_value=[]):
            self.assertEqual(stt_mod._recognize(clip, True), [])
        with patch.object(stt_mod._recognizer, "recognize_google", return_value="Hello") as g:
            self.assertEqual(stt_mod._recognize(clip, False), ["hello"])
            self.assertNotIn("show_all", g.call_args.kwargs)

    def test_normal_listening_is_unchanged_and_short_mode_restores_settings(self):
        r = stt_mod._recognizer
        before = (r.energy_threshold, r.pause_threshold, r.non_speaking_duration, r.phrase_threshold)
        mic = MagicMock()
        mic.return_value.__enter__.return_value = MagicMock()
        clip = sr.AudioData(b"\x05\x00" * 800, 16000, 2)
        with patch("audio.stt._calibrated", True), patch("audio.stt.sr.Microphone", mic), \
             patch.object(r, "listen", return_value=clip), patch.object(r, "recognize_google", return_value="open chrome"):
            self.assertEqual(stt_mod.listen_with_status(), ("open chrome", "ok"))
        self.assertEqual(before, (r.energy_threshold, r.pause_threshold, r.non_speaking_duration, r.phrase_threshold))

    def test_unrecognized_and_service_errors_have_their_own_status(self):
        mic = MagicMock()
        mic.return_value.__enter__.return_value = MagicMock()
        clip = sr.AudioData(b"\x05\x00" * 800, 16000, 2)
        with patch("audio.stt._calibrated", True), patch("audio.stt.sr.Microphone", mic), \
             patch.object(stt_mod._recognizer, "listen", return_value=clip):
            with patch.object(stt_mod._recognizer, "recognize_google", side_effect=sr.UnknownValueError()):
                self.assertEqual(stt_mod.listen_with_alternatives(short_utterance=True), ([], "unrecognized"))
            with patch.object(stt_mod._recognizer, "recognize_google", side_effect=sr.RequestError("x")):
                self.assertEqual(stt_mod.listen_with_alternatives(short_utterance=True), ([], "api_error"))
        stopped = threading.Event()
        stopped.set()
        self.assertEqual(stt_mod.listen_with_alternatives(stop_check=stopped.is_set), ([], "stopped"))


if __name__ == "__main__":
    unittest.main()
