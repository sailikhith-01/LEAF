"""Standalone, safe WhatsApp sender for a Windows desktop / hotkey shortcut.

 

  python send_wa_shortcut.py                       -> asks who + what in small dialogs

  python send_wa_shortcut.py "Mom" "Running late"  -> uses those values

  python send_wa_shortcut.py --create-shortcut     -> puts "LEAF WhatsApp.lnk" on your Desktop (Ctrl+Alt+W)

 

It ALWAYS stages a draft first, shows you the recipient and message, and only presses Enter after you

click Yes (or type SEND in --cli mode). Every attempt is written to logs/actions.jsonl.

"""

import argparse

import os

import sys

 

ROOT = os.path.dirname(os.path.abspath(__file__))

if ROOT not in sys.path:

    sys.path.insert(0, ROOT)

 

from tools.guardrails import Guardrails, RiskTier  # noqa: E402

from tools import whatsapp_tool as wa  # noqa: E402

 

SHORTCUT_NAME = "LEAF WhatsApp.lnk"

 

 

def create_shortcut(hotkey: str = "CTRL+ALT+W") -> str:

    import win32com.client

 

    shell = win32com.client.Dispatch("WScript.Shell")

    lnk_path = os.path.join(shell.SpecialFolders("Desktop"), SHORTCUT_NAME)

    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")

    shortcut = shell.CreateShortCut(lnk_path)

    shortcut.TargetPath = pythonw if os.path.isfile(pythonw) else sys.executable

    shortcut.Arguments = f'"{os.path.join(ROOT, "send_wa_shortcut.py")}"'

    shortcut.WorkingDirectory = ROOT

    shortcut.Hotkey = hotkey

    shortcut.Description = "Stage a WhatsApp message with LEAF (never sends without your OK)"

    shortcut.IconLocation = r"%SystemRoot%\System32\shell32.dll,220"

    shortcut.save()

    return lnk_path

 

 

def _ask_gui(recipient: str | None, message: str | None):

    import tkinter as tk

    from tkinter import messagebox, simpledialog

 

    root = tk.Tk()

    root.withdraw()

    root.attributes("-topmost", True)

    if not recipient:

        recipient = simpledialog.askstring("LEAF WhatsApp", "Who is it for? (saved contact or +countrycode number)", parent=root)

    if recipient and not message:

        message = simpledialog.askstring("LEAF WhatsApp", f"Message for {recipient}:", parent=root)

    return root, messagebox, recipient, message

 

 

def main() -> int:

    parser = argparse.ArgumentParser(description="Safely stage (and, after your OK, send) a WhatsApp message.")

    parser.add_argument("recipient", nargs="?", help="saved contact name or +countrycode number")

    parser.add_argument("message", nargs="?", help="message text")

    parser.add_argument("--cli", action="store_true", help="use the console instead of dialogs")

    parser.add_argument("--create-shortcut", action="store_true", help="create the Desktop shortcut and exit")

    parser.add_argument("--hotkey", default="CTRL+ALT+W", help="shortcut hotkey (default CTRL+ALT+W)")

    args = parser.parse_args()

 

    if args.create_shortcut:

        print(f"Created: {create_shortcut(args.hotkey)}  (hotkey {args.hotkey})")

        return 0

 

    guard = Guardrails()

    root = messagebox = None

    recipient, message = args.recipient, args.message

    if args.cli:

        recipient = recipient or input("Recipient (contact or +countrycode number): ").strip()

        message = message or input("Message: ").strip()

    else:

        root, messagebox, recipient, message = _ask_gui(recipient, message)

 

    def tell(text: str, error: bool = False) -> None:

        if args.cli:

            print(text)

        elif error:

            messagebox.showerror("LEAF WhatsApp", text, parent=root)

        else:

            messagebox.showinfo("LEAF WhatsApp", text, parent=root)

 

    if not recipient or not message:

        tell("Cancelled: I need a recipient and a message.", error=True)

        return 1

 

    request = f"{recipient} | {message}"

    guard.record("whatsapp_stage", request, RiskTier.HIGH_IMPACT, "needed", "pending", "shortcut", 0)

    readback = wa.stage_whatsapp_message(request)

    if not wa.has_staged_message():

        guard.record("whatsapp_stage", request, RiskTier.HIGH_IMPACT, "n/a", "blocked", readback, 0)

        tell(readback, error=True)

        return 1

    guard.record("whatsapp_stage", request, RiskTier.HIGH_IMPACT, "not_required", "ok", readback, 0)

 

    question = f"A draft is open in WhatsApp.\n\nMessage: {message}\n\nPress Enter to SEND it now?"

    if args.cli:

        print(question)

        approved = input("Type SEND to send, anything else to cancel: ").strip().lower() == "send"

    else:

        approved = bool(messagebox.askyesno("Send this WhatsApp message?", question, parent=root))

 

    if not approved:

        wa.cancel_staged_message()

        guard.record("whatsapp_send", "", RiskTier.HIGH_IMPACT, "denied", "cancelled", "user declined", 0)

        tell("Okay, nothing was sent. The draft is still open in WhatsApp if you want to edit it.")

        return 0

 

    result = wa.send_staged_message()

    guard.record("whatsapp_send", "", RiskTier.HIGH_IMPACT, "confirmed", "ok", result, 0)

    tell(result)

    return 0

 

 

if __name__ == "__main__":

    sys.exit(main())

 