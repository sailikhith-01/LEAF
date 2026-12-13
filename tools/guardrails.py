"""Central policy + audit gate. Every LEAF tool call is evaluated here before it runs.

 

What lives here:

- risk tiers for every tool (READ_ONLY / LOW_RISK_UI / HIGH_IMPACT)

- explicit allow-lists: apps, key combos, macros, URL rules

- the protected Windows process list that may never be closed or targeted

- per-turn step cap and "untrusted content" taint escalation

- the JSONL audit logger (secrets redacted, private text masked)

"""

import ipaddress

import json

import os

import re

import threading

from dataclasses import dataclass

from datetime import datetime, timezone

from enum import Enum

from urllib.parse import urlparse

 

from security import (

    is_safe_path_component,

    mask_phone_numbers,

    redact_secrets,

    resolve_within,

    sanitize_text,

)

import config as _config

from config import (

    AUDIT_LOG_FILE,

    AUDIT_LOG_MAX_BYTES,

    CONFIRM_EXTRA_TOOLS,

    FILE_FOLDER_NAMES,

    MAX_ROUTINE_STEPS,

    MAX_TOOL_STEPS_PER_TURN,

)

 

 

class RiskTier(str, Enum):

    READ_ONLY = "read_only"

    LOW_RISK_UI = "low_risk_ui"

    HIGH_IMPACT = "high_impact"

 

 

TOOL_TIERS: dict[str, RiskTier] = {

    # READ_ONLY: looks at things, changes nothing

    "get_time": RiskTier.READ_ONLY,

    "get_date": RiskTier.READ_ONLY,

    "system_stats": RiskTier.READ_ONLY,

    "read_screen": RiskTier.READ_ONLY,

    "read_selection": RiskTier.READ_ONLY,

    "read_clipboard": RiskTier.READ_ONLY,

    "read_notes": RiskTier.READ_ONLY,

    "list_desktop": RiskTier.READ_ONLY,

    "wikipedia": RiskTier.READ_ONLY,

    "calculate": RiskTier.READ_ONLY,

    "joke": RiskTier.READ_ONLY,

    "find_files": RiskTier.READ_ONLY,

    "list_folder": RiskTier.READ_ONLY,

    "read_file": RiskTier.READ_ONLY,

    "summarize_file": RiskTier.READ_ONLY,

    "list_reminders": RiskTier.READ_ONLY,

    "list_routines": RiskTier.READ_ONLY,

    # LOW_RISK_UI: reversible window/browser/notes actions on allow-listed targets

    "open_app": RiskTier.LOW_RISK_UI,

    "minimize_app": RiskTier.LOW_RISK_UI,

    "maximize_app": RiskTier.LOW_RISK_UI,

    "restore_app": RiskTier.LOW_RISK_UI,

    "open_url": RiskTier.LOW_RISK_UI,

    "search_google": RiskTier.LOW_RISK_UI,

    "search_youtube": RiskTier.LOW_RISK_UI,

    "add_note": RiskTier.LOW_RISK_UI,

    "set_timer": RiskTier.LOW_RISK_UI,

    "media_control": RiskTier.LOW_RISK_UI,

    "take_screenshot": RiskTier.LOW_RISK_UI,

    "open_file": RiskTier.LOW_RISK_UI,

    "open_folder": RiskTier.LOW_RISK_UI,

    "create_folder": RiskTier.LOW_RISK_UI,

    "set_reminder": RiskTier.LOW_RISK_UI,

    "whatsapp_open_chat": RiskTier.LOW_RISK_UI,

    # HIGH_IMPACT: can destroy work, act as you, or reach other people. Always confirmed.

    "close_app": RiskTier.HIGH_IMPACT,

    "type_text": RiskTier.HIGH_IMPACT,

    "press_key": RiskTier.HIGH_IMPACT,

    "reopen_closed_tab": RiskTier.HIGH_IMPACT,

    "lock_screen": RiskTier.HIGH_IMPACT,

    "run_macro": RiskTier.HIGH_IMPACT,

    "whatsapp_stage": RiskTier.HIGH_IMPACT,

    "whatsapp_call": RiskTier.HIGH_IMPACT,

    "phone_call": RiskTier.HIGH_IMPACT,

    # internal only: reachable solely after staging + an explicit "send" / "call"

    "whatsapp_send": RiskTier.HIGH_IMPACT,

    "whatsapp_call_start": RiskTier.HIGH_IMPACT,

}

 

INTERNAL_ONLY_TOOLS = frozenset({"whatsapp_send", "whatsapp_call_start"})

LLM_CALLABLE_TOOLS = frozenset(TOOL_TIERS) - INTERNAL_ONLY_TOOLS

 

# Output comes from outside the assistant (screen, other people's text, web, files): treat as data only

UNTRUSTED_OUTPUT_TOOLS = frozenset({

    "read_screen", "read_selection", "read_clipboard", "read_notes", "wikipedia", "list_desktop",

    "find_files", "list_folder", "read_file", "summarize_file", "list_reminders",

})

NO_ARG_TOOLS = frozenset({

    "get_time", "get_date", "system_stats", "read_selection", "read_clipboard",

    "list_desktop", "joke", "take_screenshot", "lock_screen", "whatsapp_send", "whatsapp_call_start",

    "list_reminders", "list_routines",

})

# Private text: the audit log stores only its length

MASKED_ARG_TOOLS = frozenset({"type_text", "whatsapp_stage", "add_note", "set_reminder"})

PHONE_TOOLS = frozenset({"whatsapp_call", "phone_call", "whatsapp_open_chat"})

MASKED_RESULT_TOOLS = UNTRUSTED_OUTPUT_TOOLS | {"whatsapp_stage"}

 

# --------------------------------------------------------------------------------------

# Allow-listed apps

# --------------------------------------------------------------------------------------

SAFE_APP_SPECS = {

    "notepad": {"exe": "notepad.exe", "close_exes": {"notepad.exe"}},

    "calculator": {"exe": "calc.exe", "close_exes": {"calculatorapp.exe", "calc.exe", "win32calc.exe"}, "title_hint": "calculator"},

    "paint": {"exe": "mspaint.exe", "close_exes": {"mspaint.exe"}},

    "snipping tool": {"exe": "SnippingTool.exe", "close_exes": {"snippingtool.exe", "screenclippinghost.exe"}, "title_hint": "snipping"},

    "explorer": {"exe": "explorer.exe", "close_exes": {"explorer.exe"}, "window_classes": {"CabinetWClass"}, "allow_taskkill": False},

    "chrome": {"exe": "chrome.exe", "close_exes": {"chrome.exe"}},

    "edge": {"exe": "msedge.exe", "close_exes": {"msedge.exe"}},

    "firefox": {"exe": "firefox.exe", "close_exes": {"firefox.exe"}},

    "spotify": {"exe": "spotify.exe", "close_exes": {"spotify.exe"}},

    "vs code": {"exe": "code.exe", "close_exes": {"code.exe"}},

    "word": {"exe": "winword.exe", "close_exes": {"winword.exe"}},

    "excel": {"exe": "excel.exe", "close_exes": {"excel.exe"}},

    "powerpoint": {"exe": "powerpnt.exe", "close_exes": {"powerpnt.exe"}},

    "settings": {"uri": "ms-settings:", "close_exes": {"systemsettings.exe"}, "title_hint": "settings"},

    "camera": {"uri": "microsoft.windows.camera:", "close_exes": {"windowscamera.exe"}, "title_hint": "camera"},

    "whatsapp": {"uri": "whatsapp:", "close_exes": {"whatsapp.exe", "whatsapp.root.exe"}, "title_hint": "whatsapp"},

}

 

APP_ALIASES = {

    "calc": "calculator",

    "calculator app": "calculator",

    "notepad app": "notepad",

    "microsoft paint": "paint",

    "ms paint": "paint",

    "snipping": "snipping tool",

    "screenshot tool": "snipping tool",

    "file explorer": "explorer",

    "files": "explorer",

    "google chrome": "chrome",

    "browser": "chrome",

    "microsoft edge": "edge",

    "mozilla firefox": "firefox",

    "vscode": "vs code",

    "visual studio code": "vs code",

    "code": "vs code",

    "microsoft word": "word",

    "microsoft excel": "excel",

    "microsoft powerpoint": "powerpoint",

    "ppt": "powerpoint",

    "windows settings": "settings",

    "system settings": "settings",

    "whats app": "whatsapp",

}

 

CURRENT_WINDOW_ALIASES = frozenset({"", "current", "this", "it", "this window", "current window", "active window", "active"})

APP_NAME_PREFIXES = ("open ", "launch ", "start ", "close ", "quit ", "exit ", "minimize ", "maximize ", "restore ")

 

# Never closed and never targeted by window commands. (Explorer *folder windows* may be closed

# politely with WM_CLOSE, but the explorer.exe process itself is never killed.)

PROTECTED_PROCESSES = frozenset({

    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",

    "lsass.exe", "lsm.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe",

    "ctfmon.exe", "taskhostw.exe", "runtimebroker.exe", "searchhost.exe", "searchapp.exe",

    "startmenuexperiencehost.exe", "shellexperiencehost.exe",

    "securityhealthservice.exe", "securityhealthsystray.exe", "msmpeng.exe", "nissrv.exe",

    "taskmgr.exe", "conhost.exe", "audiodg.exe", "spoolsv.exe", "wuauserv.exe", "trustedinstaller.exe",

    "python.exe", "pythonw.exe", "py.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "regedit.exe", "mmc.exe",

})

 

 

def is_protected_process(image_name: str) -> bool:

    return (image_name or "").strip().lower() in PROTECTED_PROCESSES

 

 

def normalize_app_key(app_name: str) -> str:

    key = sanitize_text(app_name if isinstance(app_name, str) else "", max_length=64).lower().strip()

    for prefix in APP_NAME_PREFIXES:

        if key.startswith(prefix):

            key = key[len(prefix):].strip()

    if key.endswith(" app"):

        key = key[:-4].strip()

    return APP_ALIASES.get(key, key)

 

 

def resolve_app_key(app_name: str) -> str | None:

    key = normalize_app_key(app_name)

    return key if key in SAFE_APP_SPECS else None

 

 

def can_close_app(key: str) -> bool:

    """Only allow-listed apps, and never one whose real process is protected (explorer windows excepted)."""

    spec = SAFE_APP_SPECS.get(key)

    if not spec:

        return False

    if spec.get("window_classes"):  # window-class-scoped close (Explorer folders): WM_CLOSE only

        return True

    return not any(is_protected_process(exe) for exe in spec.get("close_exes", ()))

 

 

# --------------------------------------------------------------------------------------

# Allow-listed keys, macros, URLs

# --------------------------------------------------------------------------------------

_VK_CONTROL = 0x11

# Deliberately small: no Alt+F4, no Windows-key combos, no Ctrl+Alt+Del.

ALLOWED_KEY_COMBOS: dict[str, tuple[int, ...]] = {

    "enter": (0x0D,), "escape": (0x1B,), "tab": (0x09,), "space": (0x20,), "backspace": (0x08,),

    "delete": (0x2E,), "up": (0x26,), "down": (0x28,), "left": (0x25,), "right": (0x27,),

    "home": (0x24,), "end": (0x23,), "page up": (0x21,), "page down": (0x22,), "f5": (0x74,),

}

for _letter in "acvxzysf":

    ALLOWED_KEY_COMBOS[f"ctrl+{_letter}"] = (_VK_CONTROL, ord(_letter.upper()))

 

KEY_ALIASES = {

    "return": "enter", "esc": "escape", "space bar": "space", "spacebar": "space", "del": "delete",

    "pgup": "page up", "pgdn": "page down", "arrow up": "up", "arrow down": "down",

    "arrow left": "left", "arrow right": "right", "refresh": "f5", "copy": "ctrl+c", "paste": "ctrl+v",

    "cut": "ctrl+x", "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s", "select all": "ctrl+a",

    "find": "ctrl+f",

}

 

 

def normalize_key_name(name: str) -> str:

    cleaned = sanitize_text(name if isinstance(name, str) else "", max_length=40).lower()

    cleaned = cleaned.replace("control", "ctrl")

    cleaned = re.sub(r"\bkey\b", "", cleaned)

    cleaned = re.sub(r"\s*(\+|plus)\s*", "+", cleaned)

    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    return KEY_ALIASES.get(cleaned, cleaned)

 

 

# --------------------------------------------------------------------------------------

# Allow-listed folders and files (Downloads, Documents, Desktop, Pictures only)

# --------------------------------------------------------------------------------------

TEXT_EXTENSIONS = frozenset({

    ".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".log", ".ini", ".cfg", ".yaml", ".yml", ".html",

    ".css", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".sql", ".xml", ".toml", ".tex",

})

# Opened with the default app. Text/code files are always opened in Notepad instead (never "run").

OPEN_EXTENSIONS = frozenset({

    ".pdf", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".png", ".jpg", ".jpeg", ".gif", ".bmp",

    ".webp", ".mp3", ".wav", ".mp4", ".mkv", ".mov",

})

BLOCKED_EXTENSIONS = frozenset({

    ".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".psm1", ".vbs", ".vbe", ".wsf", ".hta", ".lnk", ".scr",

    ".dll", ".sys", ".reg", ".jar", ".msc", ".pif", ".cpl", ".appx", ".msix", ".iso", ".docm", ".xlsm",

    ".pptm", ".xll", ".url", ".gadget", ".application",

})

SENSITIVE_NAME_PARTS = (

    ".env", ".pem", ".key", ".pfx", ".p12", ".ppk", ".kdbx", ".keystore", "id_rsa", "id_ed25519",

    "password", "passwd", "secret", "credential", "token", "wallet", "seed phrase", "recovery code",

    "private key", "passport", "aadhaar", "aadhar",

)

_ROOT_PREFIX_RE = re.compile(r"^(?:my|the)\s+")

_ROOT_SUFFIX_RE = re.compile(r"\s+(?:folder|directory)$")

 

 

def is_sensitive_filename(name: str) -> bool:

    lowered = (name or "").lower()

    return lowered.startswith(".") or any(part in lowered for part in SENSITIVE_NAME_PARTS)

 

 

def folder_roots(alias: str) -> list[str]:

    """Real paths for an allow-listed folder alias (also OneDrive-redirected copies)."""

    wanted = {n.lower(): n for n in FILE_FOLDER_NAMES}.get((alias or "").lower())

    if not wanted:

        return []

    bases = [os.path.expanduser("~")] + [

        os.environ.get(v) for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")

    ]

    roots: list[str] = []

    for base in bases:

        if base:

            path = os.path.realpath(os.path.join(base, wanted))

            if os.path.isdir(path) and path not in roots:

                roots.append(path)

    return roots

 

 

def parse_path_ref(ref: str) -> tuple[str, tuple[str, ...]] | None:

    """'downloads/reports/a.pdf' -> ('downloads', ('reports', 'a.pdf')). None if not an allow-listed reference."""

    text = sanitize_text(ref if isinstance(ref, str) else "", max_length=200).replace("\\", "/").strip().strip("/")

    pieces = [p.strip() for p in text.split("/")]

    if not pieces or not pieces[0]:

        return None

    first = _ROOT_SUFFIX_RE.sub("", _ROOT_PREFIX_RE.sub("", pieces[0].lower()))

    if first not in {n.lower() for n in FILE_FOLDER_NAMES}:

        return None

    rest = tuple(p for p in pieces[1:] if p)

    if not all(is_safe_path_component(p) for p in rest):

        return None

    return first, rest

 

 

def resolve_allowed_path(ref: str, must_exist: bool = True) -> str | None:

    """Real path inside an allow-listed folder, or None. Symlinks/junctions that leave the folder are rejected."""

    parsed = parse_path_ref(ref)

    if not parsed:

        return None

    alias, parts = parsed

    for root in folder_roots(alias):

        path = root if not parts else resolve_within(root, *parts)

        if path and (not must_exist or os.path.exists(path)):

            return path

    return None

 

 

def check_file_extension(tool: str, name: str) -> str | None:

    """Reason string if this tool must not touch a file with this name, else None."""

    ext = os.path.splitext(name)[1].lower()

    if tool in {"read_file", "summarize_file"} and is_sensitive_filename(name):

        return "That file looks sensitive, so I won't read it."

    if not ext:

        return None

    if ext in BLOCKED_EXTENSIONS:

        return "I never open programs, scripts, shortcuts or macro files."

    if tool in {"read_file", "summarize_file"}:

        return None if ext in TEXT_EXTENSIONS else "I can only read plain text and code files."

    if tool == "open_file" and ext not in TEXT_EXTENSIONS | OPEN_EXTENSIONS:

        return "I only open documents, pictures, music, video and text files."

    return None

 

 

# --------------------------------------------------------------------------------------

# Routines / macros: built-ins plus your own routines.json, every step re-validated each run

# --------------------------------------------------------------------------------------

ROUTINE_STEP_KINDS = ("open_app", "open_url", "open_folder", "open_file", "reopen_closed_tab")
BUILTIN_ROUTINES: dict[str, list[tuple[str, str]]] = {

    "coding": [("open_app", "vs code"), ("open_app", "chrome")],

    "study": [("open_app", "notepad"), ("open_app", "chrome")],

    "reopen_chrome_tab": [("reopen_closed_tab", "chrome")],

}

MACRO_ALIASES = {

    "coding workspace": "coding", "code": "coding", "dev": "coding", "coding mode": "coding",

    "study workspace": "study", "study mode": "study", "studying": "study",

    "reopen closed tab": "reopen_chrome_tab",
    "reopen recently closed tab": "reopen_chrome_tab",
    "reopen chrome tab": "reopen_chrome_tab",
    "restore closed chrome tab": "reopen_chrome_tab",

}

 

 

def validate_routine_steps(raw_steps) -> list[tuple[str, str]]:

    """Return clean (kind, value) steps or raise ValueError. Only allow-listed step kinds and targets pass."""

    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= MAX_ROUTINE_STEPS:

        raise ValueError(f"A routine needs 1 to {MAX_ROUTINE_STEPS} steps.")

    steps: list[tuple[str, str]] = []

    for item in raw_steps:

        if not isinstance(item, dict) or len(item) != 1:

            raise ValueError("Each step must have exactly one action.")

        kind, value = next(iter(item.items()))

        if kind not in ROUTINE_STEP_KINDS or not isinstance(value, str) or not value.strip():

            raise ValueError("Unsupported routine step.")

        value = sanitize_text(value, max_length=200).strip()

        if kind == "open_app":

            key = resolve_app_key(value)

            if not key:

                raise ValueError("App not on the allowed list.")

            value = key

        elif kind == "open_url":

            value = validate_public_url(value)

        elif kind == "open_folder":

            if parse_path_ref(value) is None:

                raise ValueError("Folder not on the allowed list.")

        elif kind == "open_file":

            parsed = parse_path_ref(value)

            if not parsed or not parsed[1] or check_file_extension("open_file", parsed[1][-1]):

                raise ValueError("File not allowed.")

        elif kind == "reopen_closed_tab":

            if resolve_app_key(value) != "chrome":

                raise ValueError("Recently closed tabs can only be reopened in Chrome.")

            value = "chrome"

        steps.append((kind, value))

    return steps

 

 

def load_routines() -> dict[str, list[tuple[str, str]]]:

    """Built-in routines + valid ones from routines.json. Invalid routines are skipped, never half-run."""

    routines = {name: list(steps) for name, steps in BUILTIN_ROUTINES.items()}

    try:

        with open(_config.ROUTINES_FILE, "r", encoding="utf-8") as fh:

            data = json.load(fh)

    except (OSError, ValueError):

        return routines

    if isinstance(data, dict):

        for name, raw_steps in data.items():

            if not isinstance(name, str) or not name.strip():

                continue

            try:

                routines[name.strip().lower()] = validate_routine_steps(raw_steps)

            except ValueError:

                continue

    return routines

 

 

def resolve_macro(name: str) -> str | None:

    key = sanitize_text(name if isinstance(name, str) else "", max_length=40).lower().strip()

    key = MACRO_ALIASES.get(key, key)

    for suffix in (" routine", " workspace", " mode"):

        if key.endswith(suffix):

            key = key[: -len(suffix)].strip()

    return key if key in load_routines() else None

 

 

_HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".lan", ".localdomain", ".home", ".corp", ".intranet")

 

 

def validate_public_url(raw: str) -> str:

    """Return a safe https URL or raise ValueError. Blocks localhost, IPs, credentials, odd ports."""

    text = sanitize_text(raw if isinstance(raw, str) else "", max_length=300).strip()

    if not text:

        raise ValueError("No link given.")

    if re.search(r"[\s\"'<>\\^`{|}]", text):

        raise ValueError("That link has characters I won't open.")

    if "://" not in text:

        text = "https://" + text

    parsed = urlparse(text)

    if parsed.scheme.lower() != "https":

        raise ValueError("I only open https links.")

    if parsed.username or parsed.password:

        raise ValueError("Links with embedded logins are blocked.")

    host = (parsed.hostname or "").lower()

    if not host:

        raise ValueError("That link has no website name.")

    literal = None

    try:

        literal = ipaddress.ip_address(host)

    except ValueError:

        pass

    if literal is not None:

        raise ValueError("I don't open raw IP addresses.")

    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES) or not _HOST_RE.match(host):

        raise ValueError("That website name isn't allowed.")

    try:

        port = parsed.port

    except ValueError:

        raise ValueError("That link has an invalid port.")

    if port not in (None, 443):

        raise ValueError("Only the standard https port is allowed.")

    return text

 

 

# --------------------------------------------------------------------------------------

# Audit log

# --------------------------------------------------------------------------------------

class AuditLogger:

    """Append-only JSONL log: one line per tool decision. Secrets redacted, private text masked."""

 

    def __init__(self, path: str | None = None, max_bytes: int | None = None):

        self.path = path or AUDIT_LOG_FILE

        self.max_bytes = max_bytes or AUDIT_LOG_MAX_BYTES

        self._lock = threading.Lock()

 

    @staticmethod

    def _safe_arg(tool: str, arg: str) -> str:

        if tool in MASKED_ARG_TOOLS:

            return f"[{len(arg or '')} chars]"

        text = redact_secrets(sanitize_text(arg or "", max_length=200))

        return mask_phone_numbers(text) if tool in PHONE_TOOLS else text

 

    @staticmethod

    def _safe_detail(tool: str, detail: str) -> str:

        if tool in MASKED_RESULT_TOOLS:

            return f"[{len(detail or '')} chars]"

        return mask_phone_numbers(redact_secrets(sanitize_text(detail or "", max_length=200)))

 

    def log(self, *, tool: str, arg: str, tier: RiskTier | None, confirmation: str,

            outcome: str, detail: str = "", turn_id: int = 0) -> None:

        entry = {

            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),

            "turn": turn_id,

            "tool": tool,

            "args": self._safe_arg(tool, arg),

            "tier": tier.value if tier else "unknown",

            "confirmation": confirmation,   # not_required | confirmed | denied | expired | needed

            "outcome": outcome,             # ok | error | blocked | cancelled | pending

            "detail": self._safe_detail(tool, detail),

        }

        line = json.dumps(entry, ensure_ascii=False)

        try:

            with self._lock:

                os.makedirs(os.path.dirname(self.path), exist_ok=True)

                if os.path.isfile(self.path) and os.path.getsize(self.path) > self.max_bytes:

                    os.replace(self.path, self.path + ".1")

                with open(self.path, "a", encoding="utf-8") as fh:

                    fh.write(line + "\n")

        except OSError:

            pass  # logging must never crash the assistant

 

 

# --------------------------------------------------------------------------------------

# Policy

# --------------------------------------------------------------------------------------

@dataclass(frozen=True)

class Decision:

    allowed: bool

    tier: RiskTier | None

    needs_confirmation: bool

    reason: str = ""

 

 

class Guardrails:

    def __init__(self, audit: AuditLogger | None = None, max_steps: int | None = None,

                 extra_confirm: set[str] | None = None):

        self.audit = audit or AuditLogger()

        self.max_steps = max_steps or MAX_TOOL_STEPS_PER_TURN

        self.extra_confirm = set(CONFIRM_EXTRA_TOOLS if extra_confirm is None else extra_confirm)

 

    def tier_of(self, tool: str) -> RiskTier | None:

        return TOOL_TIERS.get(tool)

 

    def _check_arguments(self, tool: str, arg: str) -> str | None:

        """Return a reason string if the arguments break an allow-list, else None."""

        if tool in {"open_app", "close_app"}:

            key = resolve_app_key(arg)

            if not key:

                return "That app isn't on my allowed list."

            if tool == "close_app" and not can_close_app(key):

                return "That app is protected and can't be closed."

        elif tool in {"minimize_app", "maximize_app", "restore_app"}:

            if arg.strip().lower() not in CURRENT_WINDOW_ALIASES and not resolve_app_key(arg):

                return "I can only move allowed apps or the current window."

        elif tool == "open_url":

            if arg.strip():

                try:

                    validate_public_url(arg)

                except ValueError as exc:

                    return str(exc)

        elif tool == "run_macro":

            if not resolve_macro(arg):

                return "That routine isn't on my list."

        elif tool in {"open_file", "read_file", "summarize_file"}:

            return self._check_file_arg(tool, arg)

        elif tool in {"open_folder", "list_folder"}:

            if parse_path_ref(arg) is None:

                return "I can only use your Downloads, Documents, Desktop and Pictures folders."

        elif tool == "create_folder":

            parsed = parse_path_ref(arg)

            if not parsed or not parsed[1]:

                return "Tell me where, like Documents slash Project notes."

        elif tool == "find_files":

            query = arg.strip()

            if not query or len(query) > 60 or any(c in query for c in "/\\:") or ".." in query:

                return "Tell me a file name or part of one to look for."

        elif tool in {"whatsapp_open_chat", "phone_call"}:

            if not arg.strip():

                return "Who should I use?"

        elif tool == "whatsapp_call":

            recipient, _, kind = arg.partition("|")

            if not recipient.strip() or kind.strip().lower() not in {"", "voice", "video"}:

                return "I need a recipient and either voice or video."

        elif tool == "set_reminder":

            if "|" not in arg:

                return "I need the reminder and when."

        elif tool == "press_key":

            if normalize_key_name(arg) not in ALLOWED_KEY_COMBOS:

                return "That key isn't on my allowed list."

        elif tool == "reopen_closed_tab":

            if resolve_app_key(arg) != "chrome":

                return "Recently closed tabs can only be reopened in Chrome."

        elif tool == "type_text":

            if not arg.strip():

                return "There's no text to type."

        elif tool == "whatsapp_stage":

            if "|" not in arg:

                return "I need a recipient and a message."

        return None

 

    @staticmethod

    def _check_file_arg(tool: str, arg: str) -> str | None:

        text = arg.strip()

        if not text:

            return "Which file?"

        if parse_path_ref(text) is not None:

            parts = parse_path_ref(text)[1]

            if not parts:

                return "That's a folder, not a file."

            name = parts[-1]

        elif any(c in text for c in "/\\:") or ".." in text:

            return "I can only use files inside Downloads, Documents, Desktop and Pictures."

        else:

            name = text

        return check_file_extension(tool, name)

 

    def evaluate(self, tool: str, arg: str = "", steps_used: int = 0, tainted: bool = False) -> Decision:

        tier = self.tier_of(tool)

        if tier is None:

            return Decision(False, None, False, "That tool isn't on my list.")

        if steps_used >= self.max_steps:

            return Decision(False, tier, False, f"That's more than {self.max_steps} steps in one go.")

        problem = self._check_arguments(tool, arg or "")

        if problem:

            return Decision(False, tier, False, problem)

        needs_confirm = (

            tier is RiskTier.HIGH_IMPACT

            or tool in self.extra_confirm

            or (tainted and tier is not RiskTier.READ_ONLY)

        )

        return Decision(True, tier, needs_confirm, "")

 

    def record(self, tool: str, arg: str, tier: RiskTier | None, confirmation: str,

               outcome: str, detail: str = "", turn_id: int = 0) -> None:

        self.audit.log(tool=tool, arg=arg, tier=tier, confirmation=confirmation,

                       outcome=outcome, detail=detail, turn_id=turn_id)