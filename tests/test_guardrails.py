import json

import os

import tempfile

import unittest

 

from tools.guardrails import (

    AuditLogger,

    Guardrails,

    RiskTier,

    can_close_app,

    is_protected_process,

    resolve_app_key,

    validate_public_url,

)

 

 

def _guard(tmpdir, **kw):

    return Guardrails(audit=AuditLogger(os.path.join(tmpdir, "actions.jsonl")), **kw)

 

 

class TestTiersAndAllowlists(unittest.TestCase):

    def setUp(self):

        self._tmp = tempfile.TemporaryDirectory()

        self.g = _guard(self._tmp.name)

 

    def tearDown(self):

        self._tmp.cleanup()

 

    def test_tiers(self):

        self.assertIs(self.g.tier_of("get_time"), RiskTier.READ_ONLY)

        self.assertIs(self.g.tier_of("read_screen"), RiskTier.READ_ONLY)

        self.assertIs(self.g.tier_of("open_app"), RiskTier.LOW_RISK_UI)

        self.assertIs(self.g.tier_of("add_note"), RiskTier.LOW_RISK_UI)

        for tool in ("close_app", "type_text", "run_macro", "whatsapp_stage", "reopen_closed_tab"):
            self.assertIs(self.g.tier_of(tool), RiskTier.HIGH_IMPACT)

 

    def test_confirmation_rules(self):

        self.assertFalse(self.g.evaluate("open_app", "notepad").needs_confirmation)

        self.assertTrue(self.g.evaluate("close_app", "notepad").needs_confirmation)
        self.assertTrue(self.g.evaluate("reopen_closed_tab", "chrome").needs_confirmation)
        self.assertFalse(self.g.evaluate("reopen_closed_tab", "edge").allowed)

        self.assertTrue(self.g.evaluate("type_text", "hi").needs_confirmation)

        self.assertTrue(self.g.evaluate("read_screen", "").needs_confirmation)  # privacy default

        self.assertFalse(self.g.evaluate("get_time").needs_confirmation)

 

    def test_taint_escalates_non_read_tools_only(self):

        self.assertTrue(self.g.evaluate("open_app", "notepad", tainted=True).needs_confirmation)

        self.assertTrue(self.g.evaluate("open_url", "github.com", tainted=True).needs_confirmation)

        self.assertFalse(self.g.evaluate("get_time", tainted=True).needs_confirmation)

 

    def test_unknown_tool_and_step_cap(self):

        self.assertFalse(self.g.evaluate("run_powershell", "whoami").allowed)

        self.assertTrue(self.g.evaluate("get_time", steps_used=2).allowed)

        capped = self.g.evaluate("get_time", steps_used=3)

        self.assertFalse(capped.allowed)

        self.assertIn("3 steps", capped.reason)

 

    def test_protected_processes_never_closed_or_targeted(self):

        for exe in ("svchost.exe", "csrss.exe", "winlogon.exe", "lsass.exe", "explorer.exe", "taskmgr.exe", "python.exe"):

            self.assertTrue(is_protected_process(exe), exe)

        for name in ("svchost", "task manager", "winlogon", "powershell", "cmd"):

            self.assertFalse(self.g.evaluate("close_app", name).allowed, name)

            self.assertFalse(self.g.evaluate("minimize_app", name).allowed, name)

        self.assertTrue(can_close_app("notepad"))

        self.assertTrue(can_close_app("explorer"))  # folder windows only (WM_CLOSE, never killed)

 

    def test_window_tools_accept_current_or_allowed_apps(self):

        self.assertTrue(self.g.evaluate("minimize_app", "this").allowed)

        self.assertTrue(self.g.evaluate("maximize_app", "").allowed)

        self.assertTrue(self.g.evaluate("restore_app", "chrome").allowed)

        self.assertEqual(resolve_app_key("open calc"), "calculator")

 

    def test_key_and_macro_allowlists(self):

        self.assertTrue(self.g.evaluate("press_key", "ctrl+c").allowed)

        for bad in ("alt+f4", "win+r", "ctrl+alt+delete"):

            self.assertFalse(self.g.evaluate("press_key", bad).allowed, bad)

        self.assertTrue(self.g.evaluate("run_macro", "coding workspace").allowed)

        self.assertFalse(self.g.evaluate("run_macro", "format disk").allowed)

 

    def test_whatsapp_needs_pipe_format(self):

        self.assertFalse(self.g.evaluate("whatsapp_stage", "mom hi").allowed)

        self.assertTrue(self.g.evaluate("whatsapp_stage", "mom | hi").allowed)

 

 

class TestUrlValidation(unittest.TestCase):

    def test_accepts_public_https(self):

        self.assertEqual(validate_public_url("github.com"), "https://github.com")

        self.assertEqual(validate_public_url("https://docs.python.org/3/"), "https://docs.python.org/3/")

 

    def test_blocks_dangerous_links(self):

        for bad in (

            "http://example.com", "javascript:alert(1)", "file:///C:/Windows", "https://localhost/admin",

            "https://127.0.0.1/", "https://192.168.1.1/", "https://user:pw@example.com", "https://example.com:8443/",

            "https://printer.local/", "https://exa mple.com", "ftp://example.com", "https://intranet/",

        ):

            with self.assertRaises(ValueError, msg=bad):

                validate_public_url(bad)

 

 

class TestAuditLog(unittest.TestCase):

    def test_jsonl_entries_are_redacted_and_masked(self):

        with tempfile.TemporaryDirectory() as tmp:

            g = _guard(tmp)

            path = os.path.join(tmp, "actions.jsonl")

            g.record("open_app", "notepad", RiskTier.LOW_RISK_UI, "not_required", "ok", "Opened notepad.", 1)

            g.record("type_text", "my secret sentence", RiskTier.HIGH_IMPACT, "confirmed", "ok", "Typed.", 1)

            g.record("calculate", "1+1 sk-or-v1-ABCDEFGHIJKLMNOP", RiskTier.READ_ONLY, "not_required", "ok", "Bearer abcdefghijklmnop", 2)

            g.record("read_screen", "", RiskTier.READ_ONLY, "confirmed", "ok", "private screen text", 2)

            with open(path, encoding="utf-8") as fh:

                rows = [json.loads(line) for line in fh]

            self.assertEqual(len(rows), 4)

            self.assertEqual(rows[0]["tool"], "open_app")

            self.assertEqual(rows[0]["tier"], "low_risk_ui")

            self.assertEqual(rows[0]["confirmation"], "not_required")

            self.assertEqual(rows[1]["args"], "[18 chars]")          # typed text never stored

            self.assertNotIn("sk-or-v1", rows[2]["args"])

            self.assertNotIn("abcdefghijklmnop", rows[2]["detail"])

            self.assertEqual(rows[3]["detail"], "[19 chars]")        # screen text never stored

            for row in rows:

                self.assertTrue({"ts", "turn", "tool", "args", "tier", "confirmation", "outcome", "detail"} <= set(row))

 

    def test_logging_never_raises(self):

        logger = AuditLogger("/proc/definitely/not/writable/actions.jsonl")

        logger.log(tool="get_time", arg="", tier=RiskTier.READ_ONLY, confirmation="not_required", outcome="ok")

 

 

if __name__ == "__main__":

    unittest.main()