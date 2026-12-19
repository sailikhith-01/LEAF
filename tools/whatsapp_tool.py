"""Safe, staged WhatsApp messaging.

Flow: resolve a trusted recipient -> open a pre-filled draft (NEVER auto-sent) -> read it back ->
only after an explicit "send" does LEAF press Enter, and only if WhatsApp is the front window.
Numbers are never guessed: recipients come from your contacts file/env or an explicit +country-code number.
"""
import difflib
import json
import os
import re
import threading
import time
import webbrowser
from dataclasses import dataclass
from urllib.parse import quote

from security import sanitize_text
import config as _config
from config import (
    CONTACTS_FILE,
    WHATSAPP_FOCUS_TIMEOUT_SEC,
    WHATSAPP_MAX_MESSAGE_CHARS,
    WHATSAPP_MODE,
    WHATSAPP_STAGE_TTL_SEC,
)
from tools import pc_actions


class WhatsAppError(Exception):
    """Raised with a message that is safe to speak aloud."""


@dataclass
class StagedMessage:
    label: str
    digits: str
    message: str
    created_at: float


_staged: StagedMessage | None = None
_lock = threading.Lock()


def normalize_phone(raw: str) -> str | None:
    """Return E.164 digits only if the number carries an explicit country code (+ or 00 prefix)."""
    text = re.sub(r"[\s\-().]", "", raw or "")
    if text.startswith("+"):
        digits = text[1:]
    elif text.startswith("00"):
        digits = text[2:]
    else:
        return None
    if not digits.isdigit() or not (8 <= len(digits) <= 15) or digits[0] == "0":
        return None
    return digits


_NO_CONTACTS_HELP = "Create contacts.json next to main.py, like {\"mom\": \"+919876543210\"}."


def contacts_report() -> tuple[dict[str, str], dict[str, str], str | None]:
    """(good, bad, file_problem). good: name -> digits. bad: name -> why it was ignored. Nothing is silently dropped."""
    good: dict[str, str] = {}
    bad: dict[str, str] = {}
    file_problem: str | None = None
    try:
        with open(CONTACTS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        data, file_problem = {}, f"I can't find your contacts file. {_NO_CONTACTS_HELP}"
    except ValueError as exc:
        data = {}
        where = f" near line {exc.lineno}" if hasattr(exc, "lineno") else ""
        file_problem = f"Your contacts.json isn't valid JSON{where}. Check commas and quotes."
    except OSError:
        data, file_problem = {}, "I couldn't read your contacts file."
    if not isinstance(data, dict):
        data, file_problem = {}, f"contacts.json should be a list of names and numbers. {_NO_CONTACTS_HELP}"
    entries = list(data.items())
    for pair in (os.getenv("LEAF_CONTACTS") or "").split(";"):
        if "=" in pair:
            entries.append(tuple(pair.split("=", 1)))
    for name, number in entries:
        key = " ".join(str(name).strip().lower().split())
        if not key:
            continue
        digits = normalize_phone(str(number))
        if digits:
            good[key] = digits
        else:
            bad[key] = f"The saved number for {key} needs a plus sign and country code, like plus 91 98765 43210."
    if good:
        file_problem = None
    return good, bad, file_problem


def load_contacts() -> dict[str, str]:
    """name -> digits, from contacts.json and/or LEAF_CONTACTS="mom=+91...;dad=+91..." (env wins)."""
    return contacts_report()[0]


_NAME_SUFFIX_RE = re.compile(r"\s+(?:on|in|via)\s+whatsapp$|\s+(?:chat|contact|messages?)$")


def normalize_name(text: str) -> str:
    """'My Mom's chat' -> 'mom'. Only removes filler words; it never changes which person was named."""
    clean = " ".join(sanitize_text(text or "", max_length=64).lower().replace("\u2019", "'").split())
    clean = re.sub(r"^(?:my|the)\s+", "", clean)
    for _ in range(2):
        clean = _NAME_SUFFIX_RE.sub("", clean).strip()
    clean = re.sub(r"'s\b|'$", "", clean).strip()
    return clean


def resolve_recipient(text: str, fuzzy: bool = False) -> tuple[str, str]:
    """Return (digits, spoken_label) from a SAVED contact or an explicit +country-code number. Never invents one.

    Matching order: exact name -> explicit number -> one saved name that contains every word you said
    ("Rahul" -> "Rahul Sharma"; several matches means it asks which) -> (open-chat only) a close spelling.
    """
    clean = normalize_name(text)
    contacts = load_contacts()
    if clean in contacts:
        return contacts[clean], clean.title()
    digits = normalize_phone(clean)
    if digits:
        return digits, f"the number ending in {digits[-4:]}"
    words = set(clean.split())
    if words:
        matches = [name for name in contacts if words <= set(name.split())]
        if len(matches) == 1:
            return contacts[matches[0]], matches[0].title()
        if len(matches) > 1:
            raise WhatsAppError(f"I have several contacts matching {clean}: {', '.join(m.title() for m in matches[:4])}. Which one?")
    if fuzzy and contacts:
        close = difflib.get_close_matches(clean, list(contacts), n=1, cutoff=0.7)
        if close:
            return contacts[close[0]], close[0].title()
    _, bad, file_problem = contacts_report()
    for name, reason in bad.items():
        if clean == name or (words and words <= set(name.split())):
            raise WhatsAppError(reason)
    unknown = f"I don't have a saved number for {clean[:30] or 'that person'}."
    if file_problem:
        raise WhatsAppError(f"{unknown} {file_problem}")
    raise WhatsAppError(f"{unknown} Add them to contacts.json, or give me the full number with the country code.")


def parse_request(arg: str) -> tuple[str, str]:
    if "|" not in (arg or ""):
        raise WhatsAppError("I need a recipient and a message.")
    recipient, message = arg.split("|", 1)
    message = " ".join(sanitize_text(message, max_length=WHATSAPP_MAX_MESSAGE_CHARS).split())
    if not recipient.strip() or not message:
        raise WhatsAppError("I need both a recipient and a message.")
    return recipient.strip(), message


def build_url(digits: str, message: str = "", mode: str | None = None) -> str:
    """Chat link. Without a message it just opens the chat; the text is always URL-encoded."""
    text = quote(message, safe="")
    if (mode or WHATSAPP_MODE) == "web":
        return f"https://wa.me/{digits}" + (f"?text={text}" if message else "")
    return f"whatsapp://send?phone={digits}" + (f"&text={text}" if message else "")


def _open_draft(digits: str, message: str) -> str:
    """Open WhatsApp on a chat. Returns "desktop" (the app) or "web" (the browser link, used as a fallback)."""
    if WHATSAPP_MODE != "web":
        try:
            os.startfile(build_url(digits, message, "desktop"))  # type: ignore[attr-defined]
            return "desktop"
        except (OSError, AttributeError):
            pass  # WhatsApp desktop isn't installed: fall back to the web link
    webbrowser.open(build_url(digits, message, "web"), new=2)
    return "web"


def has_staged_message() -> bool:
    with _lock:
        if _staged and time.monotonic() - _staged.created_at > WHATSAPP_STAGE_TTL_SEC:
            clear_staged()
        return _staged is not None


def clear_staged() -> None:
    global _staged
    _staged = None


def describe_request(arg: str) -> str:
    """Spoken summary used in the confirmation question (no number is read out)."""
    try:
        recipient, message = parse_request(arg)
        _, label = resolve_recipient(recipient)
        return f"to {label}: {message}"
    except WhatsAppError:
        return "(invalid request)"


def stage_whatsapp_message(arg: str) -> str:
    """Open a pre-filled draft and read it back. Never presses Enter."""
    global _staged
    try:
        recipient, message = parse_request(arg)
        digits, label = resolve_recipient(recipient)
    except WhatsAppError as exc:
        return str(exc)
    try:
        _open_draft(digits, message)
    except Exception:
        return "I couldn't open WhatsApp."
    with _lock:
        _staged = StagedMessage(label, digits, message, time.monotonic())
    extra = " If you see a Continue to chat button, click it first." if WHATSAPP_MODE == "web" else ""
    return f"The draft to {label} is ready, and I haven't sent it. It says: {message}.{extra} Say send to send it, or cancel."


def send_staged_message() -> str:
    """Press Enter in WhatsApp for the staged draft, only if WhatsApp is really the front window."""
    if not has_staged_message():
        return "There's no staged message to send."
    with _lock:
        staged = _staged
    if not pc_actions.focus_window_by_title("whatsapp", WHATSAPP_FOCUS_TIMEOUT_SEC):
        return "I can't see WhatsApp in front, so I did not send anything."
    if "whatsapp" not in pc_actions.foreground_window_title().lower():
        return "WhatsApp isn't the front window, so I did not send anything."
    try:
        pc_actions.send_enter_key()
    except Exception:
        return "I couldn't press Enter, so nothing was sent."
    with _lock:
        clear_staged()
    return f"I pressed Enter to send your message to {staged.label}."


def cancel_staged_message() -> None:
    with _lock:
        clear_staged()


# --------------------------------------------------------------------------------------
# Open a chat (no message) and calls
# --------------------------------------------------------------------------------------
@dataclass
class StagedCall:
    label: str
    kind: str          # "voice" | "video"
    created_at: float


_staged_call: StagedCall | None = None
_BROWSER_PROCESSES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "iexplore.exe"}
_WHATSAPP_PROCESSES = {"whatsapp.exe", "whatsapp.root.exe"}
_MODIFIER_VKS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12}


def parse_call_keys(spec: str) -> list[int] | None:
    """'ctrl+shift+c' -> virtual-key list. Only ctrl/shift/alt plus ONE letter or digit; anything else disables it."""
    tokens = [t.strip().lower() for t in (spec or "").split("+") if t.strip()]
    if len(tokens) < 2:
        return None
    *mods, key = tokens
    if not mods or any(m not in _MODIFIER_VKS for m in mods) or len(set(mods)) != len(mods):
        return None
    if "ctrl" not in mods and "alt" not in mods:
        return None
    if len(key) != 1 or not key.isalnum():
        return None
    return [_MODIFIER_VKS[m] for m in mods] + [ord(key.upper())]


def open_whatsapp_chat(arg: str) -> str:
    """Open an existing chat (no text, nothing is sent)."""
    try:
        digits, label = resolve_recipient(arg, fuzzy=True)
    except WhatsAppError as exc:
        return str(exc)
    try:
        channel = _open_draft(digits, "")
    except Exception:
        return "I couldn't open WhatsApp."
    if channel == "web":
        return f"Opened your chat with {label} in the browser, because the WhatsApp app didn't respond. Click Continue to chat if you see it."
    return f"Opened your chat with {label}."


def has_staged_call() -> bool:
    global _staged_call
    with _lock:
        if _staged_call and time.monotonic() - _staged_call.created_at > WHATSAPP_STAGE_TTL_SEC:
            _staged_call = None
        return _staged_call is not None


def cancel_staged_call() -> None:
    global _staged_call
    with _lock:
        _staged_call = None


def cancel_staged() -> None:
    """Forget any staged message AND staged call."""
    cancel_staged_message()
    cancel_staged_call()


def _parse_call_request(arg: str) -> tuple[str, str]:
    recipient, _, kind = (arg or "").partition("|")
    kind = kind.strip().lower() or "voice"
    if not recipient.strip() or kind not in {"voice", "video"}:
        raise WhatsAppError("I need a recipient and either voice or video.")
    return recipient.strip(), kind


def describe_call(arg: str) -> str:
    try:
        recipient, kind = _parse_call_request(arg)
        return f"a {kind} call with {resolve_recipient(recipient)[1]}"
    except WhatsAppError:
        return "(invalid request)"


def stage_whatsapp_call(arg: str) -> str:
    """Open the chat and get ready to call. The call is NOT started until the user says 'call'."""
    global _staged_call
    try:
        recipient, kind = _parse_call_request(arg)
        digits, label = resolve_recipient(recipient)
    except WhatsAppError as exc:
        return str(exc)
    try:
        _open_draft(digits, "")
    except Exception:
        return "I couldn't open WhatsApp."
    keys = _config.WHATSAPP_VOICE_CALL_KEYS if kind == "voice" else _config.WHATSAPP_VIDEO_CALL_KEYS
    if parse_call_keys(keys) is None:
        return (f"I opened your chat with {label}. I'm not set up to press the {kind} call button, "
                f"so please click it yourself.")
    with _lock:
        _staged_call = StagedCall(label, kind, time.monotonic())
    return f"Your chat with {label} is open and I haven't called yet. Say call to start the {kind} call, or cancel."


def start_staged_call() -> str:
    """Press WhatsApp Desktop's call shortcut, only if the desktop app (not a browser) is in front."""
    if not has_staged_call():
        return "There's no staged call to start."
    with _lock:
        staged = _staged_call
    keys = parse_call_keys(_config.WHATSAPP_VOICE_CALL_KEYS if staged.kind == "voice" else _config.WHATSAPP_VIDEO_CALL_KEYS)
    if keys is None:
        return "I'm not set up to press the call button, so nothing was started."
    if not pc_actions.focus_window_by_title("whatsapp", WHATSAPP_FOCUS_TIMEOUT_SEC):
        return "I can't see WhatsApp in front, so I did not call anyone."
    process = pc_actions.foreground_process_name()
    if process in _BROWSER_PROCESSES or process not in _WHATSAPP_PROCESSES:
        return "The call shortcut only works in the WhatsApp desktop app, so I did not call anyone."
    try:
        pc_actions.send_key_combo(keys)
    except Exception:
        return "I couldn't press the call shortcut, so nothing was started."
    cancel_staged_call()
    return f"Starting the {staged.kind} call with {staged.label}."


def phone_call(arg: str) -> str:
    """Hand a number to your default calling app via tel:. Needs prior spoken confirmation (brain enforces it)."""
    try:
        digits, label = resolve_recipient(arg)
    except WhatsAppError as exc:
        return str(exc)
    try:
        os.startfile(f"tel:+{digits}")  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return "I couldn't find a calling app on this PC."
    return f"I opened your calling app with {label}. You may still need to press call."
