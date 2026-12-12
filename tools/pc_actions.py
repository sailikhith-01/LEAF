"""Windows PC actions for JARVIS.

Security notes:
- No shell is ever used; apps come from a fixed allow-list and are resolved to real paths.
- Keyboard input is limited to printable text and an allow-list of safe key combos.
- Calculator uses an AST whitelist (no eval/exec).
- Everything returned is plain text that the caller sanitizes/redacts before speaking.
"""
import ast
import ctypes
import ctypes.wintypes as wintypes
import datetime
import operator
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
import winreg
from collections import deque
from urllib.parse import quote_plus, urlparse

import pyjokes
import requests

from security import sanitize_text
from config import (
    MAX_ACTIVE_TIMERS,
    MAX_SELECTION_CHARS,
    MAX_TIMER_SEC,
    SELECTION_COPY_TIMEOUT_SEC,
    TYPE_FOCUS_DELAY_SEC,
)

# --------------------------------------------------------------------------------------
# Safe app catalogue
# --------------------------------------------------------------------------------------
SAFE_APP_SPECS = {
    "notepad": {"exe": "notepad.exe", "close_exes": {"notepad.exe"}},
    "calculator": {"exe": "calc.exe", "close_exes": {"calculatorapp.exe", "calc.exe", "win32calc.exe"}, "title_hint": "calculator"},
    "paint": {"exe": "mspaint.exe", "close_exes": {"mspaint.exe"}},
    "snipping tool": {"exe": "SnippingTool.exe", "close_exes": {"snippingtool.exe", "screenclippinghost.exe"}, "title_hint": "snipping"},
    "explorer": {"exe": "explorer.exe", "close_exes": {"explorer.exe"}, "window_classes": {"CabinetWClass"}, "allow_taskkill": False},
    "chrome": {
        "exe": "chrome.exe",
        "close_exes": {"chrome.exe"},
        "extra_paths": [
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ],
    },
    "edge": {
        "exe": "msedge.exe",
        "close_exes": {"msedge.exe"},
        "extra_paths": [
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ],
    },
    "firefox": {
        "exe": "firefox.exe",
        "close_exes": {"firefox.exe"},
        "extra_paths": [
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
        ],
    },
    "brave": {
        "exe": "brave.exe",
        "close_exes": {"brave.exe"},
        "extra_paths": [
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ],
    },
    "spotify": {
        "exe": "spotify.exe",
        "close_exes": {"spotify.exe"},
        "extra_paths": [
            r"%APPDATA%\Spotify\Spotify.exe",
            r"%LOCALAPPDATA%\Microsoft\WindowsApps\Spotify.exe",
        ],
    },
    "vs code": {
        "exe": "code.exe",
        "close_exes": {"code.exe"},
        "extra_paths": [
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
            r"%ProgramFiles(x86)%\Microsoft VS Code\Code.exe",
        ],
    },
    "word": {"exe": "winword.exe", "close_exes": {"winword.exe"}},
    "excel": {"exe": "excel.exe", "close_exes": {"excel.exe"}},
    "powerpoint": {"exe": "powerpnt.exe", "close_exes": {"powerpnt.exe"}},
    "settings": {"uri": "ms-settings:", "close_exes": {"systemsettings.exe"}, "title_hint": "settings"},
    "camera": {"uri": "microsoft.windows.camera:", "close_exes": {"windowscamera.exe"}, "title_hint": "camera"},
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
    "brave browser": "brave",
    "brave-browser": "brave",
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
}

_CURRENT_WINDOW_ALIASES = {"", "current", "this", "it", "this window", "current window", "active window", "active"}
_IGNORED_WINDOW_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}

_PREFIXES = ("open ", "launch ", "start ", "close ", "quit ", "exit ", "minimize ", "maximize ", "restore ")

# --------------------------------------------------------------------------------------
# Low-level input (SendInput)
# --------------------------------------------------------------------------------------
_INPUT_KEYBOARD = 1
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}
_VK_CONTROL = 0x11


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def _send_unicode_text(text: str) -> None:
    """Type text into the foreground window using Unicode SendInput events."""
    events = []
    for ch in text:
        code = ord(ch)
        events.append((code, _KEYEVENTF_UNICODE))
        events.append((code, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
    inputs = (_INPUT * len(events))()
    for i, (code, flags) in enumerate(events):
        inputs[i].type = _INPUT_KEYBOARD
        inputs[i].union.ki = _KEYBDINPUT(0, code, flags, 0, 0)
    sent = ctypes.windll.user32.SendInput(len(inputs), inputs, ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise OSError("SendInput did not deliver every keystroke.")


def _send_key_combo(vks: list[int]) -> None:
    """Press the given virtual keys in order, then release them in reverse order."""
    events = [(vk, 0) for vk in vks] + [(vk, _KEYEVENTF_KEYUP) for vk in reversed(vks)]
    inputs = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        if vk in _EXTENDED_VKS:
            flags |= _KEYEVENTF_EXTENDEDKEY
        inputs[i].type = _INPUT_KEYBOARD
        inputs[i].union.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
    sent = ctypes.windll.user32.SendInput(len(inputs), inputs, ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise OSError("SendInput did not deliver every key event.")


# --------------------------------------------------------------------------------------
# App launching / closing
# --------------------------------------------------------------------------------------
def _normalize_app_key(app_name: str) -> str:
    key = sanitize_text(app_name, max_length=64).lower().strip()
    for prefix in _PREFIXES:
        if key.startswith(prefix):
            key = key[len(prefix):].strip()
    if key.endswith(" app"):
        key = key[:-4].strip()
    return APP_ALIASES.get(key, key)


def _lookup_app_paths_registry(exe_name: str) -> str | None:
    """Read Windows App Paths registry key for an allowlisted executable."""
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if isinstance(value, str):
                    candidate = value.strip().strip('"')
                    if candidate and os.path.isabs(candidate) and os.path.isfile(candidate):
                        return candidate
        except OSError:
            continue
    return None


def _resolve_safe_executable(exe_name: str, extra_paths: list[str] | None = None) -> str | None:
    """Resolve an allow-listed executable to an absolute path inside trusted Windows folders."""
    windir = os.environ.get("SystemRoot", r"C:\Windows")
    candidates = [
        os.path.join(windir, "System32", exe_name),
        os.path.join(windir, exe_name),
    ]
    for pattern in extra_paths or []:
        expanded = os.path.expandvars(pattern)
        if "%" not in expanded:
            candidates.append(expanded)
    for path in candidates:
        if os.path.isfile(path):
            return path
    reg_path = _lookup_app_paths_registry(exe_name)
    if reg_path:
        return reg_path
    raw_path = os.environ.get("PATH", "")
    safe_dirs = [p for p in raw_path.split(os.pathsep) if p and p not in {".", ".\\"}]
    found = shutil.which(exe_name, path=os.pathsep.join(safe_dirs))
    return found if found and os.path.isabs(found) else None


def open_app(app_name: str) -> str:
    key = _normalize_app_key(app_name)
    spec = SAFE_APP_SPECS.get(key)
    if not spec:
        return f"'{key[:40]}' is not in the safe app list."
    try:
        if "uri" in spec:
            os.startfile(spec["uri"])
            return f"Opened {key}."
        exe_path = _resolve_safe_executable(spec["exe"], spec.get("extra_paths"))
        if not exe_path:
            return f"I couldn't find {key} on this PC."
        subprocess.Popen([exe_path], shell=False)
        return f"Opened {key}."
    except Exception:
        return f"I couldn't open {key}."


def _get_process_image_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _window_pid(hwnd) -> int:
    try:
        import win32process
        return int(win32process.GetWindowThreadProcessId(hwnd)[1])
    except Exception:
        return 0


def _is_cloaked(hwnd) -> bool:
    """Hidden UWP windows report as visible but are 'cloaked' by DWM."""
    try:
        cloaked = ctypes.c_int(0)
        res = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), wintypes.DWORD(13), ctypes.byref(cloaked), wintypes.DWORD(4)
        )
        return res == 0 and cloaked.value != 0
    except Exception:
        return False


def _is_usable_window(hwnd) -> bool:
    """A real, visible, titled app window that does not belong to JARVIS itself."""
    import win32gui
    try:
        if not (hwnd and win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd)):
            return False
        if win32gui.GetClassName(hwnd) in _IGNORED_WINDOW_CLASSES:
            return False
        if not win32gui.GetWindowText(hwnd).strip():
            return False
        if _is_cloaked(hwnd):
            return False
        return _window_pid(hwnd) != os.getpid()
    except Exception:
        return False


def _previous_app_window() -> int | None:
    """Foreground window if it isn't ours, otherwise the next usable window in z-order."""
    import win32con
    import win32gui
    hwnd = win32gui.GetForegroundWindow()
    if _is_usable_window(hwnd):
        return hwnd
    hwnd = win32gui.GetTopWindow(0)
    for _ in range(500):
        if not hwnd:
            break
        if _is_usable_window(hwnd):
            return hwnd
        hwnd = win32gui.GetWindow(hwnd, win32con.GW_HWNDNEXT)
    return None


def _focus_previous_app_if_needed() -> None:
    """If JARVIS's own window has focus (after clicking Start), hand focus back to your app."""
    try:
        import win32con
        import win32gui
        fg = win32gui.GetForegroundWindow()
        if fg and _window_pid(fg) != os.getpid():
            return
        target = _previous_app_window()
        if target:
            if win32gui.IsIconic(target):
                win32gui.ShowWindow(target, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(target)
            time.sleep(0.15)
    except Exception:
        pass


def _close_matching_windows(spec: dict) -> int:
    """Politely close matching top-level windows with WM_CLOSE. Returns how many were signalled."""
    import win32con
    import win32gui

    close_exes = {name.lower() for name in spec.get("close_exes", set())}
    classes = spec.get("window_classes")
    hint = spec.get("title_hint")
    hwnds = []

    def _cb(hwnd, _):
        if not _is_usable_window(hwnd):
            return True
        if classes and win32gui.GetClassName(hwnd) not in classes:
            return True
        proc = _get_process_image_name(_window_pid(hwnd))
        title = win32gui.GetWindowText(hwnd).lower()
        if proc in close_exes or (hint and hint in title):
            hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(_cb, None)
    for hwnd in hwnds:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return len(hwnds)


def close_app(app_name: str) -> str:
    key = _normalize_app_key(app_name)
    spec = SAFE_APP_SPECS.get(key)
    if not spec:
        if len(key) < 3:
            return f"Please name the application to close."
        spec = {
            "close_exes": set(),
            "title_hint": key,
            "allow_taskkill": False,
        }
    try:
        if _close_matching_windows(spec) > 0:
            return f"Closed {key}."
    except Exception:
        pass
    if spec.get("allow_taskkill", True):
        exes = sorted(spec.get("close_exes", set()))
        taskkill = _resolve_safe_executable("taskkill.exe")
        if exes and taskkill:
            try:
                result = subprocess.run(
                    [taskkill, "/IM", exes[0]],
                    shell=False,
                    capture_output=True,
                    timeout=8,
                )
                if result.returncode == 0:
                    return f"Closed {key}."
            except Exception:
                pass
    return f"No open {key} windows found."


# --------------------------------------------------------------------------------------
# Minimize / maximize / restore
# --------------------------------------------------------------------------------------
def _find_target_windows(app_name: str) -> tuple[list[int], str]:
    import win32gui

    raw = sanitize_text(app_name if isinstance(app_name, str) else "", max_length=64).lower().strip()
    for prefix in _PREFIXES:
        if raw.startswith(prefix):
            raw = raw[len(prefix):].strip()

    if raw in _CURRENT_WINDOW_ALIASES:
        hwnd = _previous_app_window()
        return ([hwnd] if hwnd else []), "the current window"

    key = _normalize_app_key(raw)
    spec = SAFE_APP_SPECS.get(key)
    if not spec and len(raw) < 3:
        return [], raw

    close_exes = {n.lower() for n in spec.get("close_exes", set())} if spec else set()
    classes = spec.get("window_classes") if spec else None
    hint = spec.get("title_hint") if spec else None
    matched: list[int] = []

    def _cb(hwnd, _):
        if not _is_usable_window(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd).lower()
        if spec:
            if classes and win32gui.GetClassName(hwnd) not in classes:
                return True
            proc = _get_process_image_name(_window_pid(hwnd))
            if proc in close_exes or (hint and hint in title):
                matched.append(hwnd)
        elif raw in title:
            matched.append(hwnd)
        return True

    win32gui.EnumWindows(_cb, None)
    if not spec:
        matched = matched[:1]  # unknown names: only touch the first match
    return matched, (key if spec else raw)


def _apply_window_state(app_name: str, show_cmd: int, past_verb: str) -> str:
    import win32gui

    try:
        hwnds, label = _find_target_windows(app_name)
    except Exception:
        return "I couldn't look up your windows right now."
    if not hwnds:
        return f"Couldn't find an open window for {label or 'that app'}."
    for hwnd in hwnds:
        try:
            win32gui.ShowWindow(hwnd, show_cmd)
        except Exception:
            pass
    return f"{past_verb} {label}."


def minimize_app(app_name: str = "") -> str:
    import win32con
    return _apply_window_state(app_name, win32con.SW_MINIMIZE, "Minimized")


def maximize_app(app_name: str = "") -> str:
    import win32con
    return _apply_window_state(app_name, win32con.SW_MAXIMIZE, "Maximized")


def restore_app(app_name: str = "") -> str:
    import win32con
    return _apply_window_state(app_name, win32con.SW_RESTORE, "Restored")


# --------------------------------------------------------------------------------------
# Typing and keys
# --------------------------------------------------------------------------------------
def type_text(text: str, delay_sec: float | None = None) -> str:
    cleaned = "".join(ch for ch in sanitize_text(text, max_length=300) if ch >= " " and ch != "\x7f")
    if not cleaned:
        return "No printable text provided to type."
    safe_delay = TYPE_FOCUS_DELAY_SEC if delay_sec is None else max(0.0, min(float(delay_sec), 3.0))
    _focus_previous_app_if_needed()
    if safe_delay > 0:
        time.sleep(safe_delay)
    try:
        _send_unicode_text(cleaned)
    except Exception:
        return "I couldn't type into that window."
    return "Typed the text into the active window."


_KEY_ALIASES = {
    "return": "enter",
    "esc": "escape",
    "space bar": "space",
    "spacebar": "space",
    "del": "delete",
    "pgup": "page up",
    "pgdn": "page down",
    "arrow up": "up",
    "arrow down": "down",
    "arrow left": "left",
    "arrow right": "right",
    "refresh": "f5",
    "copy": "ctrl+c",
    "paste": "ctrl+v",
    "cut": "ctrl+x",
    "undo": "ctrl+z",
    "redo": "ctrl+y",
    "save": "ctrl+s",
    "select all": "ctrl+a",
    "find": "ctrl+f",
    "new tab": "ctrl+t",
}

# Deliberately small: no Alt+F4, no Windows-key combos, no Ctrl+Alt+Del.
_ALLOWED_KEYS: dict[str, list[int]] = {
    "enter": [0x0D],
    "escape": [0x1B],
    "tab": [0x09],
    "space": [0x20],
    "backspace": [0x08],
    "delete": [0x2E],
    "up": [0x26],
    "down": [0x28],
    "left": [0x25],
    "right": [0x27],
    "home": [0x24],
    "end": [0x23],
    "page up": [0x21],
    "page down": [0x22],
    "f5": [0x74],
}
for _letter in "acvxzysft":
    _ALLOWED_KEYS[f"ctrl+{_letter}"] = [_VK_CONTROL, ord(_letter.upper())]


def _normalize_key_name(name: str) -> str:
    cleaned = sanitize_text(name if isinstance(name, str) else "", max_length=40).lower()
    cleaned = cleaned.replace("control", "ctrl")
    cleaned = re.sub(r"\bkey\b", "", cleaned)
    cleaned = re.sub(r"\s*(\+|plus)\s*", "+", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _KEY_ALIASES.get(cleaned, cleaned)


def press_key(key_name: str) -> str:
    key = _normalize_key_name(key_name)
    vks = _ALLOWED_KEYS.get(key)
    if not vks:
        return f"The key '{key[:20]}' isn't on my allowed list."
    _focus_previous_app_if_needed()
    try:
        _send_key_combo(vks)
    except Exception:
        return "I couldn't press that key."
    return f"Pressed {key}."


# --------------------------------------------------------------------------------------
# Media / volume
# --------------------------------------------------------------------------------------
_MEDIA_ACTIONS = {
    "volume up": (0xAF, 5, "Turned the volume up."),
    "louder": (0xAF, 5, "Turned the volume up."),
    "volume down": (0xAE, 5, "Turned the volume down."),
    "quieter": (0xAE, 5, "Turned the volume down."),
    "mute": (0xAD, 1, "Toggled mute."),
    "unmute": (0xAD, 1, "Toggled mute."),
    "play": (0xB3, 1, "Toggled play and pause."),
    "pause": (0xB3, 1, "Toggled play and pause."),
    "play pause": (0xB3, 1, "Toggled play and pause."),
    "resume": (0xB3, 1, "Toggled play and pause."),
    "next": (0xB0, 1, "Skipped to the next track."),
    "skip": (0xB0, 1, "Skipped to the next track."),
    "previous": (0xB1, 1, "Went back to the previous track."),
    "back": (0xB1, 1, "Went back to the previous track."),
}


def media_control(action: str) -> str:
    key = sanitize_text(action if isinstance(action, str) else "", max_length=32).lower().strip()
    spec = _MEDIA_ACTIONS.get(key)
    if not spec:
        return "I can't do that media action."
    vk, repeat, message = spec
    try:
        for _ in range(repeat):
            _send_key_combo([vk])
    except Exception:
        return "I couldn't send that media key."
    return message


# --------------------------------------------------------------------------------------
# Selected text (clipboard round-trip) - for "read my selected message"
# --------------------------------------------------------------------------------------
def _clipboard_seq() -> int:
    try:
        return int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def _open_clipboard(retries: int = 6) -> bool:
    import win32clipboard
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.03)
    return False


def _get_clipboard_text() -> str | None:
    """Return clipboard text, '' if the clipboard holds non-text, None if unreadable."""
    import win32clipboard
    import win32con
    if not _open_clipboard():
        return None
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return data if isinstance(data, str) else ""
        return ""
    except Exception:
        return None
    finally:
        win32clipboard.CloseClipboard()


def _set_clipboard_text(text: str) -> None:
    import win32clipboard
    import win32con
    if not _open_clipboard():
        return
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    except Exception:
        pass
    finally:
        win32clipboard.CloseClipboard()


def read_selected_text() -> str:
    """Copy whatever text is highlighted in the active app, then restore the old clipboard text."""
    _focus_previous_app_if_needed()
    seq_before = _clipboard_seq()
    original = _get_clipboard_text()
    try:
        _send_key_combo([_VK_CONTROL, ord("C")])
    except Exception:
        return "I couldn't copy the selection."

    deadline = time.monotonic() + SELECTION_COPY_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if _clipboard_seq() != seq_before:
            break
        time.sleep(0.03)
    else:
        return "I don't see any selected text, boss."

    time.sleep(0.03)
    copied = _get_clipboard_text()
    if original:
        _set_clipboard_text(original)
    if not copied:
        return "The selection looks empty."
    flat = " ".join(sanitize_text(copied, max_length=MAX_SELECTION_CHARS).split())
    return flat or "The selection looks empty."


# --------------------------------------------------------------------------------------
# Time, date, battery, lock
# --------------------------------------------------------------------------------------
def get_time_now() -> str:
    return datetime.datetime.now().strftime("%I:%M %p").lstrip("0")


def get_date_now() -> str:
    return datetime.datetime.now().strftime("%A, %B %d, %Y")


def get_battery_status() -> str:
    status = _SYSTEM_POWER_STATUS()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return "I couldn't read the battery status."
    except Exception:
        return "I couldn't read the battery status."
    if status.BatteryFlag == 128:
        return "This PC doesn't have a battery."
    pct = status.BatteryLifePercent
    if pct > 100:
        return "The battery level is unknown."
    if status.BatteryFlag & 8:
        return f"The battery is at {pct} percent and charging."
    if status.ACLineStatus == 1:
        return f"The battery is at {pct} percent and plugged in."
    return f"The battery is at {pct} percent on battery power."


def lock_screen() -> str:
    try:
        if ctypes.windll.user32.LockWorkStation():
            return "Locking your screen now."
    except Exception:
        pass
    return "I couldn't lock the screen."


# --------------------------------------------------------------------------------------
# Calculator (AST whitelist, no eval)
# --------------------------------------------------------------------------------------
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_CALC_WORDS = [
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
    (r"\b(?:times|multiplied by|x)\b", "*"),
    (r"\b(?:divided by|over)\b", "/"),
    (r"\bto the power of\b", "**"),
    (r"\bmod(?:ulo)?\b", "%"),
]


def _eval_node(node, depth: int = 0):
    if depth > 20:
        raise ValueError("too deep")
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_node(node.operand, depth + 1)
        return +val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left, depth + 1)
        right = _eval_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1_000_000):
            raise ValueError("power too large")
        return _BIN_OPS[type(node.op)](left, right)
    raise ValueError("unsupported expression")


def calculate(expression: str) -> str:
    expr = sanitize_text(expression if isinstance(expression, str) else "", max_length=100).lower()
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    for pattern, repl in _CALC_WORDS:
        expr = re.sub(pattern, repl, expr)
    expr = expr.strip()
    if not expr or not re.fullmatch(r"[0-9+\-*/().%\s]+", expr):
        return "I can't calculate that, boss."
    try:
        value = _eval_node(ast.parse(expr, mode="eval"))
        if isinstance(value, float):
            value = round(value, 6)
            if value == int(value):
                value = int(value)
    except ZeroDivisionError:
        return "I can't divide by zero, boss."
    except OverflowError:
        return "That number is too large for me."
    except (ValueError, SyntaxError, TypeError, RecursionError, MemoryError):
        return "I can't calculate that, boss."
    return f"The answer is {value}."


# --------------------------------------------------------------------------------------
# Timers (background threads, announced by the voice loop)
# --------------------------------------------------------------------------------------
_notifications: deque[str] = deque()
_notif_lock = threading.Lock()
_timers: list = []
_timers_lock = threading.Lock()
_TIMER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b")
_UNIT_SECONDS = {
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
}


def _parse_duration(text: str) -> int | None:
    total = 0.0
    for amount, unit in _TIMER_RE.findall(text.lower()):
        total += float(amount) * _UNIT_SECONDS[unit]
    return int(total) if total > 0 else None


def _format_duration(seconds: int) -> str:
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " and ".join(parts) or "0 seconds"


def _timer_done(label: str) -> None:
    with _notif_lock:
        _notifications.append(f"Boss, your {label} timer is done.")
    try:
        import winsound
        winsound.MessageBeep()
    except Exception:
        pass


def pop_notifications() -> list[str]:
    with _notif_lock:
        items = list(_notifications)
        _notifications.clear()
    return items


def set_timer(arg: str) -> str:
    clean = sanitize_text(arg if isinstance(arg, str) else "", max_length=64).lower().strip()
    if clean.startswith(("cancel", "stop", "clear")):
        with _timers_lock:
            count = len(_timers)
            for t in _timers:
                t.cancel()
            _timers.clear()
        return "Cancelled all timers." if count else "You have no active timers."
    seconds = _parse_duration(clean)
    if not seconds:
        return "I couldn't understand that duration. Try something like 5 minutes."
    if seconds > MAX_TIMER_SEC:
        return "That's longer than I can time. The limit is 24 hours."
    with _timers_lock:
        _timers[:] = [t for t in _timers if t.is_alive()]
        if len(_timers) >= MAX_ACTIVE_TIMERS:
            return "You already have the maximum number of timers running."
        label = _format_duration(seconds)
        timer = threading.Timer(seconds, _timer_done, args=(label,))
        timer.daemon = True
        timer.start()
        _timers.append(timer)
    return f"Timer set for {label}."


def cancel_all_timers() -> None:
    """Cancel any active background timers on shutdown."""
    with _timers_lock:
        for t in _timers:
            t.cancel()
        _timers.clear()


# --------------------------------------------------------------------------------------
# Web, Chrome tabs, Wikipedia, jokes, desktop listing
# --------------------------------------------------------------------------------------
_BLANK_TAB_WORDS = {"", "blank", "new tab", "chrome", "google chrome", "empty"}


def _validate_tab_target(target: str) -> str | None:
    """Return 'chrome://newtab', a validated http/https URL, or None if unsafe."""
    raw = sanitize_text(target if isinstance(target, str) else "", max_length=300).strip()
    lowered = raw.lower()
    for prefix in ("in chrome", "on chrome", "in google chrome"):
        if lowered.endswith(prefix):
            raw = raw[: -len(prefix)].strip()
            lowered = raw.lower()
    if lowered in _BLANK_TAB_WORDS:
        return "chrome://newtab"

    # Reject any non-http/https URI scheme (e.g. javascript:, file:, data:, vbscript:)
    parsed_raw = urlparse(raw)
    if parsed_raw.scheme:
        if parsed_raw.scheme.lower() not in {"http", "https"} or not parsed_raw.netloc:
            return None
        return raw

    # Bare domain like 'github.com' or 'youtube.com/watch?v=...'
    if " " not in raw and "." in raw and ":" not in raw:
        candidate = f"https://{raw}"
        parsed = urlparse(candidate)
        if parsed.netloc and "." in parsed.netloc:
            return candidate

    # Plain phrase -> safe Google search in a new tab
    return f"https://www.google.com/search?q={quote_plus(raw, safe='')}"


def open_new_tab(target: str = "") -> str:
    """Open a new tab in Google Chrome (blank new tab or validated http/https URL)."""
    tab_url = _validate_tab_target(target)
    if tab_url is None:
        return "I can only open blank tabs or safe web URLs in Chrome."

    chrome_spec = SAFE_APP_SPECS["chrome"]
    chrome_exe = _resolve_safe_executable(chrome_spec["exe"], chrome_spec.get("extra_paths"))
    if chrome_exe:
        try:
            subprocess.Popen([chrome_exe, "--new-tab", tab_url], shell=False)
            return "Opened a new tab in Chrome."
        except OSError:
            pass

    # Fallback: focus running Chrome window and press Ctrl+T for blank tabs
    if tab_url == "chrome://newtab":
        try:
            import win32con
            import win32gui

            hwnds, _ = _find_target_windows("chrome")
            if hwnds:
                hwnd = hwnds[0]
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.12)
                _send_key_combo([_VK_CONTROL, ord("T")])
                return "Opened a new tab in Chrome."
        except Exception:
            pass
        return "I couldn't find Chrome to open a new tab."

    try:
        webbrowser.open_new_tab(tab_url)
        return "Opened a new browser tab."
    except Exception:
        return "I couldn't open a new tab."


def web_search(query: str, engine: str = "google") -> str:
    q = sanitize_text(query if isinstance(query, str) else "", max_length=200)
    if not q:
        return "What should I search for, boss?"
    if engine == "google":
        url = f"https://www.google.com/search?q={quote_plus(q, safe='')}"
        name = "google"
    elif engine == "youtube":
        url = f"https://www.youtube.com/results?search_query={quote_plus(q, safe='')}"
        name = "youtube"
    else:
        return "Unsupported search engine."
    webbrowser.open(url)
    return f"Opened {name} search for {q}."


def get_wiki_summary(topic: str) -> str:
    t = sanitize_text(topic if isinstance(topic, str) else "", max_length=100)
    if not t:
        return "Which topic should I look up, boss?"
    try:
        resp = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
                "exsentences": 2,
                "redirects": 1,
                "titles": t,
            },
            headers={"User-Agent": "XIBOTIX-Jarvis/1.0"},
            timeout=10,
            allow_redirects=False,
        )
        resp.raise_for_status()
        pages = resp.json().get("query", {}).get("pages", {})
        for page in pages.values():
            extract = page.get("extract")
            if isinstance(extract, str) and extract.strip():
                return extract.strip()
    except Exception:
        return "I couldn't reach Wikipedia right now."
    return f"I couldn't find anything on {t}."


def tell_joke() -> str:
    try:
        return pyjokes.get_joke()
    except Exception:
        return "I'd tell you a joke, but my sense of humor is still compiling."


_SENSITIVE_NAME_PARTS = (".env", ".pem", ".key", ".pfx", ".p12", "id_rsa", "id_ed25519", "password", "secret", "credential", "token", "wallet")


def list_desktop_files() -> str:
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desktop):
        return "I couldn't find your Desktop folder."
    try:
        names = sorted(os.listdir(desktop))
    except OSError:
        return "I couldn't read your Desktop folder."
    safe = [
        n for n in names
        if not n.startswith(".")
        and n.lower() != "desktop.ini"
        and not any(part in n.lower() for part in _SENSITIVE_NAME_PARTS)
    ]
    if not safe:
        return "Your Desktop has no files I can list."
    shown = safe[:15]
    extra = len(safe) - len(shown)
    text = "On your Desktop: " + ", ".join(shown)
    return text + (f", and {extra} more." if extra > 0 else ".")