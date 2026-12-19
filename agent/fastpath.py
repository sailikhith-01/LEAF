"""Instant commands: recognise simple requests locally and skip the language model.

"open chrome", "volume up", "what time is it", "set a timer for 5 minutes" ... run in a fraction of a second
and even work offline. Anything that is not a clear, short command returns None and goes to the model as usual.

Safety is unchanged: the result is a list of (tool, arg) steps that still goes through the guardrails, so
confirmations, allow-lists, the step cap and the audit log all apply exactly as for model-chosen tools.

Edit the tables below to add your own phrases. Hindi/Telugu/Japanese words are a starter list.
"""
import re

from config import SPEECH_LANGUAGES
from tools.guardrails import (
    BLOCKED_EXTENSIONS,
    CURRENT_WINDOW_ALIASES,
    OPEN_EXTENSIONS,
    TEXT_EXTENSIONS,
    TOOL_TIERS,
    parse_path_ref,
    resolve_app_key,
)

Step = tuple[str, str]

_PUNCT_RE = re.compile(r"[\"“”!?,;।。、！？…]+")
_LEAD_RE = re.compile(
    r"^(?:(?:hey|hi|ok|okay)\s+)?(?:leaf\s*,?\s+)?(?:(?:please|pls|plz|kindly)\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+)?(?:(?:please|pls|plz|kindly)\s+)?(?:go\s+ahead\s+and\s+)?"
)
_TRAIL_RE = re.compile(r"(?:\s+(?:please|pls|plz|now|for me|karo|kar do|kardo|kijiye|kijiyega|do|na|ok))+$")
_ARTICLE_RE = re.compile(r"^(?:the|my|a|an)\s+")

OPEN_VERBS = ("open", "launch", "start", "kholo", "khol do", "khol", "kholiye", "खोलो", "खोलिए", "खोल", "ओपन", "तेरवु",
              "తెరువు", "తెరవండి", "開いて", "開けて", "開く")
CLOSE_VERBS = ("close", "quit", "exit", "band", "बंद", "बन्द", "మూసివేయి", "మూసివేయండి", "閉じて", "閉じる", "終了して")
MINIMIZE_VERBS = ("minimize", "minimise")
MAXIMIZE_VERBS = ("maximize", "maximise")
RESTORE_VERBS = ("restore", "unminimize", "unminimise")

_WEBSITES = {
    "youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com", "github": "github.com",
    "chatgpt": "chatgpt.com", "whatsapp web": "web.whatsapp.com", "maps": "maps.google.com",
}
_NATIVE_TARGETS = {  # how Whisper often writes app and site names in Hindi / Telugu / Japanese
    "गूगल": "google", "गूगल क्रोम": "chrome", "क्रोम": "chrome", "नोटपैड": "notepad", "यूट्यूब": "youtube",
    "जीमेल": "gmail", "व्हाट्सएप": "whatsapp", "वॉट्सऐप": "whatsapp", "व्हाट्सऐप": "whatsapp", "कैलकुलेटर": "calculator",
    "सेटिंग्स": "settings", "स्पॉटिफाई": "spotify", "गिटहब": "github", "पेंट": "paint", "एज": "edge",
    "గూగుల్": "google", "క్రోమ్": "chrome", "యూట్యూబ్": "youtube", "నోట్‌ప్యాడ్": "notepad", "వాట్సాప్": "whatsapp",
    "グーグル": "google", "クローム": "chrome", "ユーチューブ": "youtube", "メモ帳": "notepad", "電卓": "calculator",
    "設定": "settings", "ラインズ": "settings", "ワッツアップ": "whatsapp",
}
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
    "fifty": 50, "sixty": 60, "ninety": 90, "a": 1, "an": 1, "half an": 0.5,
}
_UNIT_WORDS = {"second": "seconds", "seconds": "seconds", "sec": "seconds", "secs": "seconds", "minute": "minutes",
               "minutes": "minutes", "min": "minutes", "mins": "minutes", "hour": "hours", "hours": "hours",
               "hr": "hours", "hrs": "hours"}
_LANG_NAMES = "|".join(SPEECH_LANGUAGES)

# (compiled full-match pattern, tool, argument). First match wins. Patterns are matched on the cleaned text.
_SIMPLE: list[tuple[re.Pattern, str, str]] = [
    (re.compile(p, re.IGNORECASE), tool, arg)
    for p, tool, arg in [
        (r"(?:what(?:'s| is)? (?:the )?(?:current )?time(?: is it)?(?: now)?|what time is it(?: now)?|(?:tell me )?(?:the )?(?:current )?time"
         r"|time kya (?:hai|hua|ho raha hai)|samay kya hai|abhi kya time hai|समय क्या है|टाइम क्या है|今何時|何時ですか)", "get_time", ""),
        (r"(?:what(?:'s| is)? (?:the |today's )?date(?: today)?|what day is (?:it|today)|today's date|(?:tell me )?(?:the )?date"
         r"|aaj kya date hai|aaj ki date|आज की तारीख|今日は何日)", "get_date", ""),
        (r"(?:(?:my |the )?battery(?: level| status| percentage| percent)?|how(?:'s| is) my battery|how much battery(?: is left| do i have)?"
         r"|battery kitni hai|system stats?|how(?:'s| is) my (?:cpu|pc|computer|system|laptop)(?: and (?:battery|memory|ram))?"
         r"|(?:cpu|ram|memory) usage)", "system_stats", ""),
        (r"(?:volume up|turn (?:the )?volume up|turn it up|increase (?:the )?volume|raise (?:the )?volume|louder|volume badhao|awaaz badhao"
         r"|आवाज़ बढ़ाओ|वॉल्यूम बढ़ाओ|音量を上げて)", "media_control", "volume up"),
        (r"(?:volume down|turn (?:the )?volume down|turn it down|decrease (?:the )?volume|lower (?:the )?volume|reduce (?:the )?volume"
         r"|quieter|volume kam(?: karo)?|awaaz kam(?: karo)?|आवाज़ कम करो|वॉल्यूम कम करो|音量を下げて)", "media_control", "volume down"),
        (r"(?:mute|unmute|mute (?:the )?(?:sound|volume|audio)|silence)", "media_control", "mute"),
        (r"(?:pause|pause (?:the )?(?:music|song|video|track)|stop (?:the )?music)", "media_control", "pause"),
        (r"(?:play|resume|resume (?:the )?(?:music|song|video|track)|play (?:the )?music)", "media_control", "play"),
        (r"(?:next|next (?:track|song|video)|skip|skip (?:this )?(?:song|track)|skip it)", "media_control", "next"),
        (r"(?:previous|previous (?:track|song|video)|last song|go back (?:a )?(?:song|track))", "media_control", "previous"),
        (r"(?:tell me (?:a )?joke|joke|another joke|make me laugh|say something funny)", "joke", ""),
        (r"(?:read (?:my |the )?(?:latest |last |recent )?notes?|what (?:are|were) my notes|show (?:my )?notes)", "read_notes", ""),
        (r"(?:new tab|open (?:a )?new tab|open (?:a )?blank tab)", "open_url", ""),
        (r"(?:take (?:a )?screenshot|screenshot|capture (?:the )?screen)", "take_screenshot", ""),
        (r"(?:lock (?:my |the )?(?:pc|computer|laptop|screen)|lock it)", "lock_screen", ""),
        (r"(?:cancel (?:all |the |my )?timers?|stop (?:the )?timers?)", "set_timer", "cancel"),
        (r"(?:what(?:'s| is| are) (?:on )?my reminders?|list (?:my )?reminders?|show (?:my )?reminders?|my reminders?)", "list_reminders", ""),
        (r"(?:what(?:'s| are) my routines?|list (?:my )?routines?)", "list_routines", ""),
    ]
]
_YOUTUBE_RE = re.compile(r"^(?:search )?youtube (?:for )?(.+)$|^(?:search|find|play) (.+?) on youtube$|^youtube search (.+)$", re.IGNORECASE)
_GOOGLE_RE = re.compile(r"^(?:search (?:google )?for|google search|google|search|look up) (.+?)(?: on google)?$", re.IGNORECASE)
_NOTE_RE = re.compile(r"^(?:take a note|make a note|add a note|note down|write down|note)\s*(?:that|:)?\s+(.+)$", re.IGNORECASE)
_TIMER_FULL_RE = re.compile(
    r"^(?:set |start )?(?:an? )?(?:timer (?:for |of )?)?(\d+(?:\.\d+)?|[a-z]+(?: [a-z]+)?) ?(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs)(?: timer)?$",
    re.IGNORECASE,
)
_LANG_RE = re.compile(
    rf"^(?:(?:listen|speak|talk|understand)(?: to me)? in|switch to|change language to|use) ({_LANG_NAMES})$|^({_LANG_NAMES}) mode$"
    r"|^(auto(?:matic)?(?: language)?|detect (?:my )?language)$",
    re.IGNORECASE,
)
_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.[a-z]{2,}$")
# "open report.pdf" or "open evil.exe" is a file, not a website: leave those to the model and the file tools
_FILE_LIKE = {e.lstrip(".") for e in BLOCKED_EXTENSIONS | TEXT_EXTENSIONS | OPEN_EXTENSIONS} - {"com"}


def _clean(text: str) -> str:
    out = (text or "").casefold().strip()
    out = re.sub(r"\.+(?=\s|$)", " ", out)  # "open google." -> "open google" (but "github.com" keeps its dot)
    out = _PUNCT_RE.sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip()
    out = _LEAD_RE.sub("", out).strip()
    out = _TRAIL_RE.sub("", out).strip()
    return out


def _split_verb(text: str, verbs: tuple[str, ...]) -> str | None:
    """'open chrome' / 'chrome kholo' / 'chromeを開いて' -> 'chrome'. None if the verb isn't there."""
    for verb in sorted(verbs, key=len, reverse=True):
        if text.startswith(verb + " "):
            return text[len(verb):].strip()
        if text.endswith(" " + verb):
            return text[: -len(verb)].strip()
        if not verb.isascii() and text.endswith(verb) and len(text) > len(verb):
            return text[: -len(verb)].rstrip("をにはが ").strip()
    return None


def _duration(amount: str, unit: str) -> str | None:
    unit_name = _UNIT_WORDS.get(unit.lower())
    if not unit_name:
        return None
    amount = amount.strip().lower()
    try:
        value = float(amount)
    except ValueError:
        value = _NUMBER_WORDS.get(amount)
    if not value or value <= 0:
        return None
    text = f"{value:g}"
    return f"{text} {unit_name}"


def _target(text: str) -> str:
    text = _ARTICLE_RE.sub("", text.strip()).strip()
    return _NATIVE_TARGETS.get(text, text)


def _window_steps(tool: str, target: str) -> list[Step] | None:
    target = _target(target)
    if target in CURRENT_WINDOW_ALIASES:
        return [(tool, target)]
    key = resolve_app_key(target)
    return [(tool, key)] if key else None


_CHAT_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"^(?:open|show|go to|start) (?:my |the )?(?:whatsapp )?chat (?:with|of|for) (.+?)(?: on whatsapp)?$",
        r"^(?:open|show|go to) (.+?)(?:'s|s'|\u2019s)? (?:whatsapp )?(?:chat|contact)(?: on whatsapp)?$",
        r"^(?:open|show|go to) (?:the )?(?:whatsapp )?contact (.+?)(?: on whatsapp)?$",
        r"^(?:open|show|go to) (.+?) on whatsapp$",
        r"^whatsapp (?!web$)(.+)$",
    )
]


def _chat_target(cleaned: str) -> str | None:
    for pattern in _CHAT_PATTERNS:
        m = pattern.match(cleaned)
        if m:
            name = m.group(1).strip()
            if name and not resolve_app_key(name) and name not in {"web", "app", "desktop"}:
                return name
    return None


def match(text: str) -> list[Step] | None:
    """Return the steps for a clear, short command, or None to let the language model handle it."""
    cleaned = _clean(text)
    if not cleaned or len(cleaned) > 80 or len(cleaned.split()) > 9:
        return None

    for pattern, tool, arg in _SIMPLE:
        if pattern.fullmatch(cleaned) and tool in TOOL_TIERS:
            return [(tool, arg)]

    m = _LANG_RE.match(cleaned)
    if m and "set_language" in TOOL_TIERS:
        return [("set_language", next(g for g in m.groups() if g).split()[0].replace("automatic", "auto"))]

    m = _TIMER_FULL_RE.match(cleaned)
    if m and "timer" in cleaned:  # the word "timer" is required so a bare "5 minutes" is never guessed at
        duration = _duration(m.group(1), m.group(2))
        if duration:
            return [("set_timer", duration)]

    m = _NOTE_RE.match(text.strip())
    if m:
        return [("add_note", m.group(1).strip())]

    m = _YOUTUBE_RE.match(cleaned)
    if m:
        return [("search_youtube", next(g for g in m.groups() if g).strip())]
    m = _GOOGLE_RE.match(cleaned)
    if m and not cleaned.startswith("search for files") and not resolve_app_key(m.group(1)):
        return [("search_google", m.group(1).strip())]

    chat = _chat_target(cleaned)
    if chat and "whatsapp_open_chat" in TOOL_TIERS:
        return [("whatsapp_open_chat", chat)]

    for verbs, tool in ((OPEN_VERBS, "open"), (CLOSE_VERBS, "close")):
        target = _split_verb(cleaned, verbs)
        if target is None:
            continue
        target = _target(target)
        if not target:
            return None
        if tool == "open":
            if parse_path_ref(target) is not None:
                return [("open_folder", target)]
            if resolve_app_key(target):
                return [("open_app", resolve_app_key(target))]
            if target in _WEBSITES:
                return [("open_url", _WEBSITES[target])]
            domain = target.replace(" dot ", ".")
            if _DOMAIN_RE.match(domain) and domain.rsplit(".", 1)[-1] not in _FILE_LIKE:
                return [("open_url", domain)]
            return None
        key = resolve_app_key(target)
        return [("close_app", key)] if key else None

    for verbs, tool in ((MINIMIZE_VERBS, "minimize_app"), (MAXIMIZE_VERBS, "maximize_app"), (RESTORE_VERBS, "restore_app")):
        target = _split_verb(cleaned, verbs)
        if target is not None:
            return _window_steps(tool, target)
        if cleaned in verbs:
            return [(tool, "current")]
    return None
