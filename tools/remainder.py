"""Persistent reminders (reminders.json, git-ignored). They survive restarts and are announced by voice."""

import datetime

import json

import os

import re

import threading

import uuid

 

from security import redact_secrets, sanitize_text

from config import MAX_REMINDER_DAYS, MAX_REMINDERS, REMINDERS_FILE

from tools import pc_actions

 

_lock = threading.Lock()

_timers: dict[str, threading.Timer] = {}

 

_CLOCK_RE = re.compile(r"(?:\bat\s*)?\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d:])", re.IGNORECASE)

 

 

def parse_when(text: str, now: datetime.datetime | None = None) -> datetime.datetime | None:

    """'in 30 minutes', '2 hours', 'at 5:30 pm', 'tomorrow at 9 am', '17:45'. None if unclear."""

    now = now or datetime.datetime.now()

    lowered = (text or "").lower().strip()

    if not lowered:

        return None

    wants_clock = bool(re.search(r"\bat\b|\d:\d\d|\b(?:a|p)\.?m\.?\b|tomorrow", lowered))

    if not wants_clock:

        seconds = pc_actions._parse_duration(lowered)

        return now + datetime.timedelta(seconds=seconds) if seconds else None

    match = _CLOCK_RE.search(lowered)

    if not match:

        return None

    hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), (match.group(3) or "").replace(".", "")

    if minute > 59 or hour > 23:

        return None

    if meridiem:

        if not 1 <= hour <= 12:

            return None

        hour = hour % 12 + (12 if meridiem == "pm" else 0)

    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if "tomorrow" in lowered:

        due += datetime.timedelta(days=1)

    elif due <= now:

        due += datetime.timedelta(days=1)

    return due

 

 

def _load() -> list[dict]:

    try:

        with open(REMINDERS_FILE, "r", encoding="utf-8") as fh:

            data = json.load(fh)

    except (OSError, ValueError):

        return []

    items = []

    for item in data if isinstance(data, list) else []:

        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("text"), str):

            try:

                datetime.datetime.fromisoformat(item["due"])

                items.append({"id": item["id"], "text": item["text"], "due": item["due"]})

            except (KeyError, TypeError, ValueError):

                continue

    return items

 

 

def _save(items: list[dict]) -> None:

    os.makedirs(os.path.dirname(REMINDERS_FILE) or ".", exist_ok=True)

    tmp = REMINDERS_FILE + ".tmp"

    with open(tmp, "w", encoding="utf-8") as fh:

        json.dump(items, fh, indent=2)

    os.replace(tmp, REMINDERS_FILE)

 

 

def _fire(reminder_id: str) -> None:

    with _lock:

        items = _load()

        hit = next((i for i in items if i["id"] == reminder_id), None)

        _timers.pop(reminder_id, None)

        if hit:

            _save([i for i in items if i["id"] != reminder_id])

    if hit:

        pc_actions.queue_notification(f"Reminder, boss: {hit['text']}.")

 

 

def _schedule(item: dict) -> None:

    delay = max(0.0, (datetime.datetime.fromisoformat(item["due"]) - datetime.datetime.now()).total_seconds())

    timer = threading.Timer(delay, _fire, args=(item["id"],))

    timer.daemon = True

    _timers[item["id"]] = timer

    timer.start()

 

 

def _spoken_when(due: datetime.datetime, now: datetime.datetime) -> str:

    clock = due.strftime("%I:%M %p").lstrip("0")

    if due.date() == now.date():

        return f"today at {clock}"

    if due.date() == (now + datetime.timedelta(days=1)).date():

        return f"tomorrow at {clock}"

    return f"on {due.strftime('%A %d %B')} at {clock}"

 

 

def set_reminder(arg: str) -> str:

    """arg = 'call the bank | in 30 minutes'  (or 'at 5:30 pm', 'tomorrow at 9 am', 'cancel')."""

    raw = arg if isinstance(arg, str) else ""

    if raw.strip().lower().startswith(("cancel", "clear")):

        with _lock:

            items = _load()

            for timer in _timers.values():

                timer.cancel()

            _timers.clear()

            _save([])

        return f"Cancelled {len(items)} reminder{'s' if len(items) != 1 else ''}." if items else "You have no reminders."

    text, _, when = raw.partition("|")

    text = " ".join(redact_secrets(sanitize_text(text, max_length=120)).split())

    now = datetime.datetime.now()

    due = parse_when(when, now)

    if not text:

        return "What should I remind you about?"

    if due is None:

        return "I couldn't understand when. Try in 30 minutes, or at 5 30 pm."

    if due - now > datetime.timedelta(days=MAX_REMINDER_DAYS):

        return f"I can only set reminders up to {MAX_REMINDER_DAYS} days ahead."

    with _lock:

        items = _load()

        if len(items) >= MAX_REMINDERS:

            return "You already have the maximum number of reminders."

        item = {"id": uuid.uuid4().hex[:8], "text": text, "due": due.isoformat(timespec="seconds")}

        items.append(item)

        _save(items)

        _schedule(item)

    return f"Okay, I'll remind you to {text} {_spoken_when(due, now)}."

 

 

def list_reminders() -> str:

    with _lock:

        items = sorted(_load(), key=lambda i: i["due"])

    if not items:

        return "You have no reminders."

    now = datetime.datetime.now()

    parts = [f"{i['text']} {_spoken_when(datetime.datetime.fromisoformat(i['due']), now)}" for i in items[:5]]

    return "Your reminders: " + "; ".join(parts) + "."

 

 

def restore_reminders() -> int:

    """Call once at startup: re-arm future reminders and announce the ones that came due while LEAF was off."""

    restored = 0

    now = datetime.datetime.now()

    with _lock:

        items = _load()

        keep = []

        for item in items:

            if datetime.datetime.fromisoformat(item["due"]) <= now:

                pc_actions.queue_notification(f"You missed a reminder, boss: {item['text']}.")

                continue

            keep.append(item)

            if item["id"] not in _timers:

                _schedule(item)

                restored += 1

        if len(keep) != len(items):

            _save(keep)

    return restored

 