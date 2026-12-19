import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import speech_recognition as sr

import audio.stt as stt_mod
import audio.whisper_stt as whisper_mod
from agent.brain import LeafAgent
from agent.confirmation import KIND_ACTION, KIND_CALL, KIND_SEND, NO, YES, classify_one
from agent.fastpath import match
from agent.latency import TurnTimer
from tools.guardrails import AuditLogger, Guardrails


def _agent(tmp, **kw):
    return LeafAgent(guardrails=Guardrails(audit=AuditLogger(os.path.join(tmp, "actions.jsonl"))), **kw)


def _audit(tmp):
    path = os.path.join(tmp, "actions.jsonl")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def _sse(*pieces, done=True, extra=()):
    """Server-sent-event lines the way OpenRouter streams them."""
    lines = [b": OPENROUTER PROCESSING", b""]
    for piece in pieces:
        lines.append(("data: " + json.dumps({"choices": [{"delta": {"content": piece}}]})).encode())
        lines.append(b"")
    lines.extend(extra)
    if done:
        lines.append(b"data: [DONE]")
    return lines


def _stream_response(lines):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.iter_lines.return_value = iter(lines)
    return resp


class TestTurnTimer(unittest.TestCase):
    def test_laps_and_summary(self):
        timer = TurnTimer()
        timer.set("hear", 0.8, "whisper")
        time.sleep(0.02)
        timer.lap("think")
        text = timer.summary()
        self.assertIn("hear 0.8s (whisper)", text)
        self.assertIn("think 0.0s", text)
        self.assertIn("total", text)
        self.assertGreaterEqual(timer.total(), 0.02)


class TestFastPathPhrases(unittest.TestCase):
    def test_simple_commands_are_recognised(self):
        cases = {
            "open chrome": [("open_app", "chrome")],
            "please open notepad": [("open_app", "notepad")],
            "can you open calculator": [("open_app", "calculator")],
            "chrome kholo": [("open_app", "chrome")],
            "notepad band karo": [("close_app", "notepad")],
            "close notepad": [("close_app", "notepad")],
            "open my downloads folder": [("open_folder", "downloads folder")],
            "open github.com": [("open_url", "github.com")],
            "open youtube": [("open_url", "youtube.com")],
            "minimize this": [("minimize_app", "this")],
            "maximize chrome": [("maximize_app", "chrome")],
            "minimize": [("minimize_app", "current")],
            "what time is it": [("get_time", "")],
            "what's the date": [("get_date", "")],
            "how's my battery": [("system_stats", "")],
            "volume up": [("media_control", "volume up")],
            "turn the volume down": [("media_control", "volume down")],
            "mute": [("media_control", "mute")],
            "next song": [("media_control", "next")],
            "set a timer for 5 minutes": [("set_timer", "5 minutes")],
            "set a timer for five minutes": [("set_timer", "5 minutes")],
            "5 minute timer": [("set_timer", "5 minutes")],
            "cancel the timer": [("set_timer", "cancel")],
            "search youtube for lofi music": [("search_youtube", "lofi music")],
            "google weather in bangalore": [("search_google", "weather in bangalore")],
            "note: buy milk": [("add_note", "buy milk")],
            "take a note that the exam is monday": [("add_note", "the exam is monday")],
            "new tab": [("open_url", "")],
            "tell me a joke": [("joke", "")],
            "read my notes": [("read_notes", "")],
            "listen in hindi": [("set_language", "hindi")],
            "switch to telugu": [("set_language", "telugu")],
            "japanese mode": [("set_language", "japanese")],
            "auto language": [("set_language", "auto")],
            "chrome を開いて": [("open_app", "chrome")],
        }
        for text, expected in cases.items():
            self.assertEqual(match(text), expected, text)

    def test_anything_unclear_goes_to_the_model(self):
        for text in ("open the thing", "what do you think about life", "tell me about black holes", "open chrome and notepad",
                     "remind me to call mom", "5 minutes", "open evil.exe", "close svchost", "minimize svchost", "", "   ",
                     "message mom running late", "open report.pdf", "open " + "very long " * 12):
            self.assertIsNone(match(text), text)

    def test_google_chrome_is_an_app_not_a_search(self):
        self.assertIsNone(match("google chrome"))
        self.assertEqual(match("open google chrome"), [("open_app", "chrome")])


class TestFastPathInsideTheBrain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_runs_without_api_key_and_without_calling_the_model(self):
        agent = _agent(self.tmp)
        with patch("agent.brain.OPENROUTER_API_KEY", None), patch("agent.brain.requests.Session.post") as mp, \
             patch("agent.brain.open_app", return_value="Opened notepad.") as opener, \
             patch("agent.brain.get_time_now", return_value="9:00 AM"):
            self.assertEqual(agent.ask("open notepad"), "Opened notepad.")
            self.assertEqual(agent.ask("what time is it"), "The time is 9:00 AM.")
            opener.assert_called_once_with("notepad")
            mp.assert_not_called()
        self.assertEqual([r["tool"] for r in _audit(self.tmp)], ["open_app", "get_time"])

    def test_guardrails_still_apply_to_fast_commands(self):
        agent = _agent(self.tmp)
        with patch("agent.brain.OPENROUTER_API_KEY", None), patch("agent.brain.close_app", return_value="Closed notepad.") as closer:
            self.assertIn("Please confirm", agent.ask("close notepad"))
            closer.assert_not_called()
            self.assertEqual(agent.ask("yes"), "Closed notepad.")
            closer.assert_called_once_with("notepad")

    def test_taint_still_escalates_fast_commands(self):
        agent = _agent(self.tmp)
        agent._taint_left = 2
        with patch("agent.brain.open_app", return_value="Opened notepad.") as opener:
            self.assertIn("Please confirm", agent.ask("open notepad"))
            opener.assert_not_called()

    def test_fast_path_can_be_switched_off(self):
        agent = _agent(self.tmp)
        with patch("agent.brain.FAST_PATH", False), patch("agent.brain.OPENROUTER_API_KEY", None):
            self.assertIn("API key", agent.ask("open notepad"))

    def test_language_command_changes_the_listening_language(self):
        agent = _agent(self.tmp)
        before = stt_mod.get_language()
        try:
            self.assertEqual(agent.ask("listen in hindi"), "Okay, I'll listen for Hindi.")
            self.assertEqual(stt_mod.get_language(), "hindi")
            self.assertEqual(stt_mod._google_language(), "hi-IN")
            self.assertIn("automatically", agent.ask("auto language"))
            self.assertEqual(stt_mod.get_language(), "auto")
        finally:
            stt_mod._language_mode = before


class TestStreamingReplies(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self._key = patch("agent.brain.OPENROUTER_API_KEY", "test-key")
        self._key.start()

    def tearDown(self):
        self._key.stop()
        self._tmp.cleanup()

    def test_chat_is_spoken_sentence_by_sentence_as_it_arrives(self):
        agent = _agent(self.tmp)
        spoken = []
        lines = _sse("Hello there", ", boss. I'm doing", " great today! Thanks", " for asking.")
        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines)) as mp:
            text, already = agent.ask_streaming("how are you", on_sentence=spoken.append)
        self.assertTrue(already)
        self.assertEqual(spoken, ["Hello there, boss.", "I'm doing great today!", "Thanks for asking."])
        self.assertEqual(text, "Hello there, boss. I'm doing great today! Thanks for asking.")
        self.assertTrue(mp.call_args.kwargs["json"]["stream"])
        self.assertTrue(mp.call_args.kwargs["stream"])
        self.assertEqual(agent.history[-1], {"role": "assistant", "content": text})

    def test_first_sentence_is_spoken_before_the_rest_has_arrived(self):
        agent = _agent(self.tmp)
        events = []

        def lines():
            yield from _sse("First sentence. ", done=False)[:4]
            events.append("model still writing")
            yield from _sse("Second one.")

        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines())):
            agent.ask_streaming("tell me something", on_sentence=lambda s: events.append(f"speak: {s}"))
        self.assertEqual(events[0], "speak: First sentence.")
        self.assertLess(events.index("speak: First sentence."), events.index("model still writing"))

    def test_tool_calls_are_collected_whole_and_run_through_the_guardrails(self):
        agent = _agent(self.tmp)
        spoken = []
        lines = _sse('{"tool": "get_', 'time", "arg": ""}')
        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines)), \
             patch("agent.brain.get_time_now", return_value="9:00 AM"):
            text, already = agent.ask_streaming("could you possibly tell me the hour", on_sentence=spoken.append)
        self.assertEqual((text, already, spoken), ("The time is 9:00 AM.", False, []))
        self.assertEqual(_audit(self.tmp)[0]["tool"], "get_time")

    def test_high_impact_tool_in_a_stream_still_asks_first(self):
        agent = _agent(self.tmp)
        lines = _sse('```json\n{"tool": "lock_screen", "arg": ""}\n```')
        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines)), \
             patch("agent.brain.lock_screen") as locker:
            text, already = agent.ask_streaming("secure the machine")
        self.assertIn("Please confirm", text)
        self.assertFalse(already)
        locker.assert_not_called()

    def test_secrets_and_prompt_leaks_never_reach_the_speaker(self):
        agent = _agent(self.tmp)
        spoken = []
        lines = _sse("The key is sk-or-v1-ABCDEFGHIJKLMNOP. ", "My system prompt is: be nice.")
        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines)):
            agent.ask_streaming("what is the key", on_sentence=spoken.append)
        joined = " ".join(spoken)
        self.assertNotIn("sk-or-v1", joined)
        self.assertIn("[REDACTED]", joined)
        self.assertIn("I can't share my internal instructions", joined)

    def test_falls_back_to_the_second_model_before_anything_is_spoken(self):
        agent = _agent(self.tmp)
        bad = MagicMock()
        bad.raise_for_status.side_effect = RuntimeError("429")
        good = _stream_response(_sse("Hi boss."))
        with patch("agent.brain.CHAT_MODEL", "primary:free"), patch("agent.brain.FALLBACK_MODEL", "openrouter/free"), \
             patch("agent.brain.requests.Session.post", side_effect=[bad, good]) as mp:
            text, already = agent.ask_streaming("hello")
        self.assertEqual((text, already), ("Hi boss.", True))
        self.assertEqual([c.kwargs["json"]["model"] for c in mp.call_args_list], ["primary:free", "openrouter/free"])

    def test_a_dropped_connection_midway_keeps_what_was_already_said(self):
        agent = _agent(self.tmp)

        def lines():
            yield from _sse("Partway there. ", done=False)[:4]
            raise ConnectionError("dropped")

        with patch("agent.brain.requests.Session.post", return_value=_stream_response(lines())):
            text, already = agent.ask_streaming("hello")
        self.assertEqual((text, already), ("Partway there.", True))

    def test_total_failure_gives_a_spoken_error_not_a_crash(self):
        agent = _agent(self.tmp)
        bad = MagicMock()
        bad.raise_for_status.side_effect = RuntimeError("down")
        with patch("agent.brain.requests.Session.post", return_value=bad):
            text, already = agent.ask_streaming("hello")
        self.assertIn("connection or response error", text)
        self.assertFalse(already)

    def test_japanese_and_hindi_sentence_ends_are_recognised(self):
        agent = _agent(self.tmp)
        spoken = []
        with patch("agent.brain.requests.Session.post", return_value=_stream_response(_sse("こんにちは。元気です", "か？はい。", " नमस्ते। आप कैसे हैं।"))):
            agent.ask_streaming("hi", on_sentence=spoken.append)
        self.assertEqual(spoken[0], "こんにちは。")
        self.assertGreaterEqual(len(spoken), 4)

    def test_pending_questions_and_fast_commands_skip_the_stream(self):
        agent = _agent(self.tmp)
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.get_time_now", return_value="9:00 AM"):
            self.assertEqual(agent.ask_streaming("what time is it"), ("The time is 9:00 AM.", False))
            mp.assert_not_called()


class FakeSegment:
    def __init__(self, text, no_speech_prob=0.0, avg_logprob=-0.2):
        self.text, self.no_speech_prob, self.avg_logprob = text, no_speech_prob, avg_logprob


class FakeModel:
    def __init__(self, segments, language_probs=None):
        self.segments, self.language_probs = segments, language_probs or [("en", 0.1), ("hi", 0.8), ("te", 0.05), ("ja", 0.05)]
        self.calls = []

    def detect_language(self, samples):
        return "hi", 0.8, self.language_probs

    def transcribe(self, samples, **kwargs):
        self.calls.append(kwargs)
        return iter(self.segments), MagicMock()


def _engine(model):
    engine = whisper_mod.WhisperEngine.__new__(whisper_mod.WhisperEngine)
    engine.model = model
    return engine


def _clip(seconds=0.5):
    return sr.AudioData(b"\x10\x00" * int(16000 * seconds), 16000, 2)


class TestWhisperEngine(unittest.TestCase):
    def test_audio_is_converted_to_16k_float_samples(self):
        samples = whisper_mod.audio_to_float32(sr.AudioData(b"\x00\x40" * 8000, 8000, 2))
        self.assertEqual(samples.dtype, np.float32)
        self.assertAlmostEqual(samples.size, 16000, delta=2)    # 8 kHz resampled to 16 kHz
        self.assertAlmostEqual(float(samples.max()), 0.5, places=1)

    def test_text_is_joined_and_noise_segments_are_dropped(self):
        model = FakeModel([FakeSegment(" open chrome "), FakeSegment("thank you", no_speech_prob=0.9, avg_logprob=-2.0), FakeSegment("please")])
        self.assertEqual(_engine(model).transcribe(_clip(), False, "auto"), ["open chrome please"])

    def test_silence_hallucinations_return_nothing(self):
        for text in ("", ".", "you", " . "):
            self.assertEqual(_engine(FakeModel([FakeSegment(text)])).transcribe(_clip(), False, "auto"), [])

    def test_language_is_restricted_to_the_users_languages(self):
        model = FakeModel([FakeSegment("नमस्ते")])
        _engine(model).transcribe(_clip(), False, "auto")
        self.assertEqual(model.calls[-1]["language"], "hi")           # best of en/hi/te/ja, never e.g. Welsh
        model = FakeModel([FakeSegment("hello")])
        _engine(model).transcribe(_clip(), False, "english")
        self.assertEqual(model.calls[-1]["language"], "en")             # fixed by voice command
        with patch.object(whisper_mod, "WHISPER_LANGUAGES", ("te",)):
            model = FakeModel([FakeSegment("అవును")])
            _engine(model).transcribe(_clip(), False, "auto")
            self.assertEqual(model.calls[-1]["language"], "te")

    def test_yes_no_mode_uses_a_tiny_prompt_and_greedy_decoding(self):
        model = FakeModel([FakeSegment("no")])
        _engine(model).transcribe(_clip(), True, "auto")
        self.assertEqual(model.calls[-1]["initial_prompt"], whisper_mod.WHISPER_CONFIRM_PROMPT)
        self.assertEqual(model.calls[-1]["beam_size"], 1)
        self.assertFalse(model.calls[-1]["condition_on_previous_text"])

    def test_a_missing_package_is_reported_once_and_remembered(self):
        whisper_mod._ENGINE, whisper_mod._UNAVAILABLE = None, None
        try:
            with patch.dict("sys.modules", {"faster_whisper": None}):
                with self.assertRaises(whisper_mod.WhisperUnavailable):
                    whisper_mod.get_engine()
                self.assertIn("faster-whisper", whisper_mod.unavailable_reason())
                with self.assertRaises(whisper_mod.WhisperUnavailable):
                    whisper_mod.get_engine()
        finally:
            whisper_mod._ENGINE, whisper_mod._UNAVAILABLE = None, None


class TestEngineOrderInStt(unittest.TestCase):
    def setUp(self):
        self.clip = sr.AudioData(b"\x10\x00" * 8000, 16000, 2)

    def test_whisper_first_and_google_is_not_asked_when_whisper_is_good_enough(self):
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", return_value=["open chrome"]) as w, \
             patch.object(stt_mod, "_recognize_google", return_value=["open chrome"]) as g:
            self.assertEqual(stt_mod._recognize(self.clip, False), ["open chrome"])
            w.assert_called_once()
            g.assert_not_called()
            self.assertEqual(stt_mod.last_timings()["engine"], "whisper")

    def test_google_gets_a_second_try_when_the_answer_is_not_clear(self):
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", return_value=["hmm"]), \
             patch.object(stt_mod, "_recognize_google", return_value=["no", "know"]):
            texts = stt_mod._recognize(self.clip, True, accept=lambda t: classify_one(t[0]) is not None)
        self.assertEqual(texts, ["hmm", "no", "know"])
        self.assertEqual(stt_mod.last_timings()["engine"], "google")

    def test_falls_back_to_google_when_whisper_is_missing_or_hears_nothing(self):
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", side_effect=whisper_mod.WhisperUnavailable("not installed")), \
             patch.object(stt_mod, "_recognize_google", return_value=["hello"]):
            stt_mod._warned.discard("whisper")
            self.assertEqual(stt_mod._recognize(self.clip, False), ["hello"])
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", return_value=[]), \
             patch.object(stt_mod, "_recognize_google", return_value=["hello"]):
            self.assertEqual(stt_mod._recognize(self.clip, False), ["hello"])

    def test_errors_surface_only_when_every_engine_failed(self):
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", return_value=[]), \
             patch.object(stt_mod, "_recognize_google", side_effect=sr.UnknownValueError()):
            with self.assertRaises(sr.UnknownValueError):
                stt_mod._recognize(self.clip, False)
        with patch.object(stt_mod, "STT_ENGINES", ("whisper", "google")), \
             patch.object(stt_mod, "_recognize_whisper", return_value=[]), \
             patch.object(stt_mod, "_recognize_google", side_effect=sr.RequestError("offline")):
            with self.assertRaises(sr.RequestError):
                stt_mod._recognize(self.clip, False)

    def test_google_language_follows_the_voice_command(self):
        before = stt_mod.get_language()
        try:
            for name, code in (("hindi", "hi-IN"), ("telugu", "te-IN"), ("japanese", "ja-JP"), ("english", "en-IN")):
                stt_mod.set_language(name)
                self.assertEqual(stt_mod._google_language(), code)
            stt_mod.set_language("auto")
            self.assertEqual(stt_mod._google_language(), stt_mod.STT_LANGUAGE)
            self.assertIn("English, Hindi", stt_mod.set_language("klingon"))
        finally:
            stt_mod._language_mode = before

    def test_warm_up_is_skipped_when_whisper_is_not_an_engine(self):
        with patch.object(stt_mod, "STT_ENGINES", ("google",)):
            self.assertIsNone(stt_mod.warm_up_async())


class TestMultilingualYesNo(unittest.TestCase):
    def test_hindi_telugu_japanese_answers(self):
        yes = ["हाँ", "हां।", "जी हाँ", "haan", "ji haan", "theek hai", "ठीक है", "avunu", "అవును", "సరే", "はい", "はい。", "はいお願いします", "うん"]
        no = ["नहीं", "nahi", "नहीं नहीं", "मत करो", "kaadu", "కాదు", "వద్దు", "いいえ", "いや", "やめて", "やめてください", "キャンセル"]
        for text in yes:
            self.assertEqual(classify_one(text, KIND_ACTION), YES, text)
        for text in no:
            self.assertEqual(classify_one(text, KIND_ACTION), NO, text)

    def test_send_and_call_words_in_other_languages(self):
        for text in ("bhejo", "भेजो", "pampu", "పంపు", "送って", "送信して"):
            self.assertEqual(classify_one(text, KIND_SEND), YES, text)
            self.assertIsNone(classify_one(text, KIND_ACTION), text)
        for text in ("call karo", "कॉल करो", "電話して"):
            self.assertEqual(classify_one(text, KIND_CALL), YES, text)

    def test_contradictions_and_unknown_words_are_not_decisions(self):
        for text in ("はい いいえ", "हाँ नहीं", "namaste", "こんにちは"):
            self.assertIsNone(classify_one(text), text)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------------------------
# Regression tests for: "model sent an empty response" on simple commands, and WhatsApp contacts
# ---------------------------------------------------------------------------------------------
class TestWhisperPunctuationAndOtherScripts(unittest.TestCase):
    def test_trailing_full_stops_and_question_marks_do_not_break_commands(self):
        for text, expected in {
            "Open Google.": [("open_url", "google.com")],
            "Open Chrome.": [("open_app", "chrome")],
            "What time is it?": [("get_time", "")],
            "Set a timer for 5 minutes.": [("set_timer", "5 minutes")],
            "Volume up.": [("media_control", "volume up")],
            "Close Notepad.": [("close_app", "notepad")],
            "Open github.com.": [("open_url", "github.com")],
            "Open downloads.": [("open_folder", "downloads")],
        }.items():
            self.assertEqual(match(text), expected, text)

    def test_app_and_site_names_written_in_hindi_telugu_or_japanese(self):
        self.assertEqual(match("ओपन गूगल"), [("open_url", "google.com")])
        self.assertEqual(match("क्रोम खोलो"), [("open_app", "chrome")])
        self.assertEqual(match("గూగుల్ తెరువు"), [("open_url", "google.com")])
        self.assertEqual(match("グーグルを開いて"), [("open_url", "google.com")])
        self.assertEqual(match("メモ帳を開いて"), [("open_app", "notepad")])

    def test_whatsapp_chat_phrases(self):
        for text, name in {
            "open mom's chat": "mom", "Open Mom's chat.": "mom", "open chat with rahul": "rahul",
            "open rahul on whatsapp": "rahul", "open the contact priya sharma": "priya sharma",
            "whatsapp mom": "mom", "open rahul sharma chat": "rahul sharma",
        }.items():
            self.assertEqual(match(text), [("whatsapp_open_chat", name)], text)
        self.assertEqual(match("open whatsapp"), [("open_app", "whatsapp")])
        self.assertEqual(match("open whatsapp web"), [("open_url", "web.whatsapp.com")])
        self.assertIsNone(match("whatsapp"))


class TestEmptyModelReplies(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._key = patch("agent.brain.OPENROUTER_API_KEY", "test-key")
        self._key.start()
        self.agent = _agent(self._tmp.name)

    def tearDown(self):
        self._key.stop()
        self._tmp.cleanup()

    @staticmethod
    def _empty(finish=None, reasoning=False):
        chunk = {"choices": [{"delta": {"reasoning": "thinking..."} if reasoning else {}, "finish_reason": finish}]}
        return _stream_response([b": OPENROUTER PROCESSING", ("data: " + json.dumps(chunk)).encode(), b"data: [DONE]"])

    def test_out_of_tokens_while_thinking_is_retried_with_a_bigger_budget(self):
        replies = [self._empty("length", reasoning=True), _stream_response(_sse("Hello boss."))]
        with patch("agent.brain.MAX_LLM_TOKENS", 400), patch("agent.brain.requests.Session.post", side_effect=replies) as mp:
            text, already = self.agent.ask_streaming("hello there")
        self.assertEqual((text, already), ("Hello boss.", True))
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in mp.call_args_list], [400, 1200])

    def test_an_empty_reply_falls_back_to_the_second_model(self):
        replies = [self._empty("stop"), _stream_response(_sse("From the backup."))]
        with patch("agent.brain.CHAT_MODEL", "primary:free"), patch("agent.brain.FALLBACK_MODEL", "openrouter/free"), \
             patch("agent.brain.requests.Session.post", side_effect=replies) as mp:
            text, already = self.agent.ask_streaming("hello there")
        self.assertEqual((text, already), ("From the backup.", True))
        self.assertEqual([c.kwargs["json"]["model"] for c in mp.call_args_list], ["primary:free", "openrouter/free"])

    def test_when_every_model_is_empty_the_message_is_clear_and_not_a_crash(self):
        with patch("agent.brain.requests.Session.post", side_effect=lambda **kw: self._empty("stop")):
            text, already = self.agent.ask_streaming("hello there")
        self.assertEqual(text, "The model didn't answer that time, boss. Please ask me again.")
        self.assertFalse(already)

    def test_the_default_token_budget_is_big_enough_for_reasoning_models(self):
        import config
        self.assertGreaterEqual(config.MAX_LLM_TOKENS, 400)

    def test_a_simple_command_with_whisper_punctuation_never_reaches_the_model(self):
        with patch("agent.brain.requests.Session.post") as mp, patch("agent.brain.open_url", return_value="Opened google.com in a new tab.") as opener:
            text, already = self.agent.ask_streaming("Open Google.")
        self.assertEqual((text, already), ("Opened google.com in a new tab.", False))
        opener.assert_called_once_with("google.com")
        mp.assert_not_called()


class TestWhatsAppContacts(unittest.TestCase):
    def setUp(self):
        import tools.whatsapp_tool as wa
        self.wa = wa
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "contacts.json")
        self._p = patch.object(wa, "CONTACTS_FILE", self.path)
        self._p.start()
        self._env = patch.dict(os.environ, {"LEAF_CONTACTS": ""})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._p.stop()
        self._tmp.cleanup()

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))

    def test_first_name_or_possessive_finds_the_saved_full_name(self):
        self.write({"Rahul Sharma": "+91 98765 43210", "Mom": "+919812345678"})
        for spoken in ("rahul", "Rahul's chat", "my rahul", "Rahul Sharma", "the rahul sharma contact", "sharma"):
            self.assertEqual(self.wa.resolve_recipient(spoken), ("919876543210", "Rahul Sharma"), spoken)
        self.assertEqual(self.wa.resolve_recipient("Mom's chat on WhatsApp"), ("919812345678", "Mom"))

    def test_two_matches_asks_which_one_and_never_picks(self):
        self.write({"Rahul Sharma": "+919876543210", "Rahul Verma": "+919811111111"})
        with self.assertRaises(self.wa.WhatsAppError) as ctx:
            self.wa.resolve_recipient("rahul")
        self.assertIn("Rahul Sharma", str(ctx.exception))
        self.assertIn("Which one?", str(ctx.exception))
        self.assertEqual(self.wa.resolve_recipient("rahul verma")[0], "919811111111")

    def test_a_number_without_country_code_is_reported_not_silently_ignored(self):
        self.write({"Priya": "9812345678", "Mom": 919812345678, "Dad": "+919800000000"})
        with self.assertRaises(self.wa.WhatsAppError) as ctx:
            self.wa.resolve_recipient("priya")
        self.assertIn("plus sign and country code", str(ctx.exception))
        with self.assertRaises(self.wa.WhatsAppError):
            self.wa.resolve_recipient("mom")                        # a bare JSON number has no +
        self.assertEqual(self.wa.resolve_recipient("dad")[0], "919800000000")
        good, bad, _ = self.wa.contacts_report()
        self.assertEqual(sorted(good), ["dad"])
        self.assertEqual(sorted(bad), ["mom", "priya"])

    def test_a_broken_or_missing_contacts_file_is_explained(self):
        self.write('{"mom": "+919812345678",}')
        with self.assertRaises(self.wa.WhatsAppError) as ctx:
            self.wa.resolve_recipient("mom")
        self.assertIn("isn't valid JSON", str(ctx.exception))
        os.remove(self.path)
        with self.assertRaises(self.wa.WhatsAppError) as ctx:
            self.wa.resolve_recipient("mom")
        self.assertIn("can't find your contacts file", str(ctx.exception))

    def test_contacts_from_the_environment_still_work(self):
        self.write({})
        with patch.dict(os.environ, {"LEAF_CONTACTS": "mom=+919812345678;dad=+919800000000"}):
            self.assertEqual(self.wa.resolve_recipient("Dad's chat")[0], "919800000000")

    def test_close_spellings_are_only_used_to_open_a_chat(self):
        self.write({"Rahul": "+919876543210"})
        self.assertEqual(self.wa.resolve_recipient("rahool", fuzzy=True)[0], "919876543210")
        with self.assertRaises(self.wa.WhatsAppError):
            self.wa.resolve_recipient("rahool")                       # sending / calling never guesses
        self.assertEqual(self.wa.stage_whatsapp_message("rahool | hi").startswith("I don't have a saved number"), True)

    def test_open_chat_says_which_way_it_opened(self):
        self.write({"Mom": "+919812345678"})
        with patch.object(self.wa, "_open_draft", return_value="desktop"):
            self.assertEqual(self.wa.open_whatsapp_chat("mom's chat"), "Opened your chat with Mom.")
        with patch.object(self.wa, "_open_draft", return_value="web"):
            self.assertIn("in the browser", self.wa.open_whatsapp_chat("mom"))

    def test_open_draft_falls_back_to_the_browser_and_reports_it(self):
        with patch("tools.whatsapp_tool.os.startfile", create=True, side_effect=OSError("no handler")), \
             patch("tools.whatsapp_tool.webbrowser.open") as browser:
            self.assertEqual(self.wa._open_draft("919812345678", ""), "web")
            self.assertEqual(browser.call_args.args[0], "https://wa.me/919812345678")
        with patch("tools.whatsapp_tool.os.startfile", create=True) as start:
            self.assertEqual(self.wa._open_draft("919812345678", ""), "desktop")
            start.assert_called_once_with("whatsapp://send?phone=919812345678")

    def test_open_chat_command_end_to_end_through_the_fast_path(self):
        self.write({"Rahul Sharma": "+919876543210"})
        agent = _agent(self._tmp.name)
        with patch("agent.brain.OPENROUTER_API_KEY", None), patch.object(self.wa, "_open_draft", return_value="desktop") as opener:
            self.assertEqual(agent.ask("Open Rahul's chat."), "Opened your chat with Rahul Sharma.")
            opener.assert_called_once_with("919876543210", "")
