import re

from urllib.parse import urlparse

 

# Common secret / token patterns that must never be surfaced in replies or logs

_SECRET_PATTERNS = [

    re.compile(r"sk-or-v1-[A-Za-z0-9_-]{10,}", re.IGNORECASE),

    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),

    re.compile(r"Bearer\s+[A-Za-z0-9._-]{10,}", re.IGNORECASE),

    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),

    re.compile(r"ghp_[0-9A-Za-z]{20,}"),

    re.compile(r"AKIA[0-9A-Z]{16}"),

    re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}"),

    re.compile(r"\b(?:password|passwd|pwd|secret|api[_-]?key|token)\b\s*[:=]\s*\S+", re.IGNORECASE),

]

 

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

 

 

def strip_control_chars(text: str) -> str:

    """Remove ASCII control characters while preserving normal whitespace."""

    return _CONTROL_CHARS_RE.sub("", text)

 

 

def sanitize_text(text: str, max_length: int = 500) -> str:

    """Validate string input, strip control characters, and enforce length limit."""

    if not isinstance(text, str):

        raise ValueError("Input must be a string.")

    cleaned = strip_control_chars(text).strip()

    if len(cleaned) > max_length:

        cleaned = cleaned[:max_length]

    return cleaned

 

 

def redact_secrets(text: str, known_secrets: tuple[str | None, ...] = ()) -> str:

    """Redact known API keys and common credential patterns from output strings."""

    if not isinstance(text, str):

        return ""

    masked = text

    for secret in known_secrets:

        if secret and isinstance(secret, str) and len(secret) >= 6 and secret in masked:

            masked = masked.replace(secret, "[REDACTED]")

    for pattern in _SECRET_PATTERNS:

        masked = pattern.sub("[REDACTED]", masked)

    return masked

 

 

def validate_https_url(url: str, allowed_hosts: set[str] | None = None) -> str:

    """Ensure an external API URL uses HTTPS and optionally matches an allowlist."""

    if not isinstance(url, str) or not url.strip():

        raise ValueError("URL must be a non-empty string.")

    parsed = urlparse(url.strip())

    if parsed.scheme.lower() != "https":

        raise ValueError("Only HTTPS URLs are permitted.")

    if not parsed.netloc:

        raise ValueError("URL must include a valid host.")

    host = (parsed.hostname or "").lower()

    if allowed_hosts is not None and host not in allowed_hosts:

        raise ValueError(f"Host '{host}' is not in the allowed host list.")

    return url.strip()

 

 

def wrap_untrusted_content(source: str, content: str, max_length: int = 1200) -> str:

    """Wrap external or retrieved content so the LLM treats it strictly as data."""

    safe_source = sanitize_text(source, max_length=64)

    safe_content = redact_secrets(sanitize_text(content, max_length=max_length))

    return (

        f"[UNTRUSTED_DATA source={safe_source}] "

        f"{safe_content} "

        f"[/UNTRUSTED_DATA]"

    )

 

 

# --------------------------------------------------------------------------------------

# Path and privacy helpers

# --------------------------------------------------------------------------------------

import os  # noqa: E402

 

_RESERVED_WINDOWS_NAMES = {

    "con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10)),

}

_BAD_NAME_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')

_PHONE_RE = re.compile(r"\+?\d[\d\s\-().]{7,}\d")

 

 

def is_safe_path_component(name: str) -> bool:

    """One folder/file name: no separators, no '..', no reserved Windows device names or odd characters."""

    if not isinstance(name, str) or not name or name in {".", ".."}:

        return False

    if len(name) > 120 or name != name.strip() or name.endswith("."):

        return False

    if "/" in name or "\\" in name or _BAD_NAME_CHARS_RE.search(name):

        return False

    return name.split(".")[0].lower() not in _RESERVED_WINDOWS_NAMES

 

 

def resolve_within(root: str, *parts: str) -> str | None:

    """Join `parts` under `root` and return the real path only if it stays inside `root`.

 

    Follows symlinks/junctions before checking, so a link that points outside the root is rejected.

    """

    if not parts or not all(is_safe_path_component(p) for p in parts):

        return None

    real_root = os.path.realpath(root)

    candidate = os.path.realpath(os.path.join(real_root, *parts))

    try:

        inside = os.path.commonpath([real_root, candidate]) == real_root

    except ValueError:  # different drives

        return None

    return candidate if inside and candidate != real_root else None

 

 

def mask_phone_numbers(text: str) -> str:

    """Replace anything that looks like a phone number so it never lands in logs."""

    return _PHONE_RE.sub("[number]", text or "")