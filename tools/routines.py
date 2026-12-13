"""Personal routines. Built-ins plus your own routines.json (git-ignored); every step is re-validated at run time.

 

routines.json example:

{"morning": [{"open_app": "chrome"}, {"open_url": "https://mail.google.com"}, {"open_folder": "downloads"}]}

"""

import time

 

from tools.guardrails import load_routines, resolve_macro

from tools.file_tools import open_file, open_folder

from tools.pc_actions import open_app, open_url, reopen_closed_tab

 

 

def run_macro(name: str) -> str:

    key = resolve_macro(name)

    if not key:

        return "That routine isn't on my list."

    opened, sent, failed = [], [], []

    for kind, value in load_routines()[key]:

        if kind == "open_app":

            result = open_app(value)

        elif kind == "open_url":

            result = open_url(value)

        elif kind == "open_folder":

            result = open_folder(value)

        elif kind == "open_file":

            result = open_file(value)

        elif kind == "reopen_closed_tab":

            result = reopen_closed_tab(value)

        else:

            continue

        if result.startswith("Opened"):
            opened.append(value.split("//")[-1][:30])
        elif result.startswith("Sent") and kind == "reopen_closed_tab":
            sent.append("Ctrl+Shift+T to Chrome")
        else:
            failed.append(value.split("//")[-1][:30])
        time.sleep(0.4)

    text = f"Started your {key} routine"

    if opened:
        text += ": opened " + ", ".join(opened)
    if sent:
        text += ("; " if opened else ": ") + "sent " + ", ".join(sent)
    if failed:

        text += f". I couldn't open {', '.join(failed)}"

    return text + "."

 

 

def list_routines() -> str:

    return "Your routines: " + ", ".join(sorted(load_routines())) + "."

 

