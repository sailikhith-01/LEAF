"""Everyday file and folder helpers, scoped to Downloads, Documents, Desktop and Pictures.

 

Nothing here deletes, moves, renames or runs anything. Text/code files are opened in Notepad (never executed),

other files only if they are plain documents, pictures, music or video. Policy lives in tools/guardrails.py.

"""

import os

import re

import subprocess

import threading

import time

 

from security import is_safe_path_component, sanitize_text

from config import (

    FILE_FOLDER_NAMES,

    MAX_FILE_READ_BYTES,

    MAX_FILE_SEARCH_DEPTH,

    MAX_FILE_SEARCH_SCANNED,

    MAX_FILE_SEARCH_SECONDS,

    MAX_SELECTION_CHARS,

)

from tools.guardrails import (

    OPEN_EXTENSIONS,

    TEXT_EXTENSIONS,

    check_file_extension,

    folder_roots,

    is_sensitive_filename,

    parse_path_ref,

    resolve_allowed_path,

)

 

_SKIP_DIRS = {"node_modules", ".git", "__pycache__", "venv", ".venv", "appdata", "$recycle.bin", "system volume information"}

_ORDINALS = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3,

             "fourth": 4, "4th": 4, "four": 4, "fifth": 5, "5th": 5, "five": 5}

 

_lock = threading.Lock()

_last_results: list[str] = []

 

 

def _alias_of(path: str) -> str | None:

    """Which allow-listed folder (downloads/documents/...) a real path sits in, or None."""

    real = os.path.realpath(path)

    for alias in (n.lower() for n in FILE_FOLDER_NAMES):

        for root in folder_roots(alias):

            try:

                if os.path.commonpath([root, real]) == root:

                    return alias

            except ValueError:  # different drive

                continue

    return None

 

 

def _label(path: str) -> str:

    """'report.pdf in Downloads' - full paths are never spoken."""

    alias = _alias_of(path)

    return f"{os.path.basename(path)} in {alias.title()}" if alias else os.path.basename(path)

 

 

def _is_hidden_or_link(path: str) -> bool:

    """Skip symlinks, junctions and hidden/system files (OneDrive placeholders are fine)."""

    try:

        if os.path.islink(path):

            return True

        is_junction = getattr(os.path, "isjunction", None)

        if is_junction and is_junction(path):

            return True

        if os.name == "nt" and os.stat(path).st_file_attributes & 0x6:  # type: ignore[attr-defined]

            return True

    except (OSError, AttributeError):

        pass

    return False

 

 

def _walk_files(query: str):

    """Yield (path, mtime) for allow-listed files whose name contains `query`, bounded by depth/count/time."""

    needle = query.lower()

    scanned = 0

    deadline = time.monotonic() + MAX_FILE_SEARCH_SECONDS

    seen_roots: set[str] = set()

    for alias in (n.lower() for n in FILE_FOLDER_NAMES):

        for root in folder_roots(alias):

            if root in seen_roots:

                continue

            seen_roots.add(root)

            base_depth = root.rstrip(os.sep).count(os.sep)

            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):

                if time.monotonic() > deadline or scanned > MAX_FILE_SEARCH_SCANNED:

                    return

                depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth

                dirnames[:] = [

                    d for d in dirnames

                    if not d.startswith(".") and d.lower() not in _SKIP_DIRS

                    and depth < MAX_FILE_SEARCH_DEPTH and not _is_hidden_or_link(os.path.join(dirpath, d))

                ]

                for name in filenames:

                    scanned += 1

                    if needle in name.lower() and not is_sensitive_filename(name):

                        full = os.path.join(dirpath, name)

                        if _is_hidden_or_link(full):

                            continue

                        try:

                            yield full, os.path.getmtime(full)

                        except OSError:

                            continue

 

 

def find_files(query: str) -> str:

    q = " ".join(sanitize_text(query if isinstance(query, str) else "", max_length=60).split())

    if not q or any(c in q for c in "/\\:") or ".." in q:

        return "Tell me a file name or part of one to look for."

    hits = sorted(_walk_files(q), key=lambda item: item[1], reverse=True)[:5]

    with _lock:

        _last_results[:] = [path for path, _ in hits]

    if not hits:

        return f"I couldn't find a file with {q} in its name in Downloads, Documents, Desktop or Pictures."

    names = "; ".join(f"{i}. {_label(p)}" for i, (p, _) in enumerate(hits, 1))

    return f"I found {len(hits)}: {names}. Say open, read or summarize with the number."

 

 

def _resolve_file_arg(tool: str, arg: str) -> tuple[str | None, str]:

    """Turn 'downloads/a.pdf', '2', 'second' or a name into one safe real path. Returns (path, message)."""

    text = " ".join(sanitize_text(arg if isinstance(arg, str) else "", max_length=200).split())

    if not text:

        return None, "Which file, boss?"

    # 1) rooted reference

    if parse_path_ref(text) is not None:

        path = resolve_allowed_path(text)

        if path and os.path.isfile(path):

            return path, ""

        return None, "I couldn't find that file."

    # 2) number / ordinal from the last search

    word = text.lower().replace("number ", "").replace("the ", "").replace("file ", "").strip()

    index = int(word) if word.isdigit() else _ORDINALS.get(word)

    if index:

        with _lock:

            results = list(_last_results)

        if 1 <= index <= len(results) and os.path.isfile(results[index - 1]):

            return results[index - 1], ""

        return None, "I don't have that number from the last search."

    # 3) bare name: search; must be unambiguous

    if any(c in text for c in "/\\:") or ".." in text or not is_safe_path_component(text):

        return None, "I can only use files inside Downloads, Documents, Desktop and Pictures."

    hits = sorted(_walk_files(text), key=lambda item: item[1], reverse=True)

    exact = [p for p, _ in hits if os.path.basename(p).lower() == text.lower()]

    candidates = exact or [p for p, _ in hits]

    if not candidates:

        return None, f"I couldn't find a file called {text[:40]}."

    if len(candidates) > 1:

        with _lock:

            _last_results[:] = candidates[:5]

        names = "; ".join(f"{i}. {_label(p)}" for i, p in enumerate(candidates[:5], 1))

        return None, f"I found several: {names}. Which number?"

    return candidates[0], ""

 

 

def _checked_file(tool: str, arg: str) -> tuple[str | None, str]:

    path, message = _resolve_file_arg(tool, arg)

    if not path:

        return None, message

    if _alias_of(path) is None:  # final containment check after symlink resolution

        return None, "I can only use files inside Downloads, Documents, Desktop and Pictures."

    reason = check_file_extension(tool, os.path.basename(path))

    if reason:

        return None, reason

    return path, ""

 

 

def _notepad_path() -> str | None:

    windir = os.environ.get("SystemRoot", r"C:\Windows")

    for candidate in (os.path.join(windir, "System32", "notepad.exe"), os.path.join(windir, "notepad.exe")):

        if os.path.isfile(candidate):

            return candidate

    return None

 

 

def open_file(arg: str) -> str:

    path, message = _checked_file("open_file", arg)

    if not path:

        return message

    ext = os.path.splitext(path)[1].lower()

    try:

        if ext in TEXT_EXTENSIONS or ext not in OPEN_EXTENSIONS:

            notepad = _notepad_path()

            if not notepad:

                return "I couldn't find Notepad to open that."

            subprocess.Popen([notepad, path], shell=False)

        else:

            os.startfile(path)  # type: ignore[attr-defined]

    except Exception:

        return "I couldn't open that file."

    return f"Opened {_label(path)}."

 

 

def open_folder(arg: str) -> str:

    path = resolve_allowed_path(arg)

    if not path or not os.path.isdir(path):

        return "I can only open your Downloads, Documents, Desktop and Pictures folders, and that one isn't there."

    try:

        os.startfile(path)  # type: ignore[attr-defined]

    except Exception:

        return "I couldn't open that folder."

    return f"Opened {os.path.basename(path)}."

 

 

def list_folder(arg: str) -> str:

    path = resolve_allowed_path(arg)

    if not path or not os.path.isdir(path):

        return "I can only list your Downloads, Documents, Desktop and Pictures folders."

    try:

        entries = sorted(os.scandir(path), key=lambda e: e.name.lower())

    except OSError:

        return "I couldn't read that folder."

    names = [

        e.name + ("/" if e.is_dir(follow_symlinks=False) else "")

        for e in entries

        if not e.name.startswith(".") and e.name.lower() != "desktop.ini" and not is_sensitive_filename(e.name)

    ]

    if not names:

        return f"{os.path.basename(path)} has nothing I can list."

    shown = names[:15]

    extra = len(names) - len(shown)

    return f"In {os.path.basename(path)}: " + ", ".join(shown) + (f", and {extra} more." if extra > 0 else ".")

 

 

def create_folder(arg: str) -> str:

    parsed = parse_path_ref(arg)

    if not parsed or not parsed[1]:

        return "Tell me where, like Documents slash Project notes."

    alias, parts = parsed

    roots = folder_roots(alias)

    if not roots:

        return "I couldn't find that location."

    from security import resolve_within

    target = resolve_within(roots[0], *parts)

    if not target:

        return "I can't create a folder there."

    try:

        os.makedirs(target, exist_ok=False)

    except FileExistsError:

        return "That folder already exists."

    except OSError:

        return "I couldn't create that folder."

    return f"Created the folder {parts[-1]} in {alias.title()}."

 

 

def read_text_file(arg: str, max_chars: int = MAX_SELECTION_CHARS) -> tuple[str | None, str]:

    """(text, label) for an allow-listed plain-text/code file, or (None, spoken_reason)."""

    path, message = _checked_file("read_file", arg)

    if not path:

        return None, message

    try:

        if os.path.getsize(path) > MAX_FILE_READ_BYTES:

            return None, "That file is too big for me to read."

        with open(path, "rb") as fh:

            raw = fh.read(MAX_FILE_READ_BYTES)

    except OSError:

        return None, "I couldn't read that file."

    if b"\x00" in raw[:2048]:

        return None, "That doesn't look like a text file."

    text = raw.decode("utf-8", errors="replace")

    return sanitize_text(text, max_length=max_chars), _label(path)

 

 

def read_file(arg: str) -> str:

    text, label = read_text_file(arg, max_chars=MAX_SELECTION_CHARS)

    if text is None:

        return label

    flat = re.sub(r"\s+", " ", text).strip()

    return f"{label} says: {flat}" if flat else f"{label} is empty."