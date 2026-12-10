import datetime
import os
import subprocess
import webbrowser
import pyjokes
import wikipedia

SAFE_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "explorer": "explorer.exe",
    "vs code": "code",
}


def open_app(app_name: str) -> str:
    key = app_name.lower().strip()
    cmd = SAFE_APPS.get(key)
    if not cmd:
        return f"Opening '{app_name}' is not in the safe app list."
    try:
        subprocess.Popen(cmd, shell=True)
        return f"Opened {app_name}."
    except Exception as e:
        return f"Failed to open {app_name}: {e}"


def web_search(query: str, engine: str = "google") -> str:
    q = query.replace(" ", "+")
    if engine.lower() == "youtube":
        url = f"https://www.youtube.com/results?search_query={q}"
    else:
        url = f"https://www.google.com/search?q={q}"
    webbrowser.open(url)
    return f"Opened {engine} search for {query}."


def get_time_now() -> str:
    return datetime.datetime.now().strftime("%I:%M %p")


def get_wiki_summary(topic: str) -> str:
    try:
        return wikipedia.summary(topic, sentences=2)
    except Exception:
        return f"Couldn't find a Wikipedia summary for {topic}."


def tell_joke() -> str:
    return pyjokes.get_joke()


def list_desktop_files() -> str:
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.exists(desktop):
        return "Desktop folder not found."
    items = os.listdir(desktop)
    if not items:
        return "Your Desktop is empty."
    return "On your Desktop, you have: " + ", ".join(items[:10])