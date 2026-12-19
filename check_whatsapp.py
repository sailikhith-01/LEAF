"""Find out why a WhatsApp chat won't open.   Run:  python check_whatsapp.py mom

It shows which contacts LEAF can use (and which it ignored and why), who your words resolve to, whether Windows has a
handler for whatsapp:// links, and then tries to open the chat. Nothing is ever sent.
"""
import os
import sys

from config import CONTACTS_FILE, WHATSAPP_MODE
from tools import whatsapp_tool as wa


def protocol_registered() -> str:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "whatsapp"))
        return "yes"
    except FileNotFoundError:
        return "NO - the WhatsApp desktop app is not installed (or not registered)"
    except Exception:
        return "unknown"


def main() -> None:
    name = " ".join(sys.argv[1:]).strip() or input("Contact name (or +countrycode number): ").strip()
    print(f"\nContacts file: {CONTACTS_FILE}  ({'found' if os.path.isfile(CONTACTS_FILE) else 'NOT FOUND'})")
    good, bad, problem = wa.contacts_report()
    print(f"Contacts LEAF can use: {', '.join(sorted(good)) or 'none'}")
    for contact, why in bad.items():
        print(f"  IGNORED '{contact}': {why}")
    if problem:
        print(f"Problem: {problem}")
    try:
        digits, label = wa.resolve_recipient(name, fuzzy=True)
    except wa.WhatsAppError as exc:
        print(f"\nCould not resolve '{name}': {exc}")
        return
    print(f"\n'{name}' resolves to: {label} (number ending {digits[-4:]})")
    print(f"WHATSAPP_MODE = {WHATSAPP_MODE}")
    print(f"whatsapp:// handler registered in Windows: {protocol_registered()}")
    input("\nPress Enter to try opening the chat (nothing will be sent)... ")
    channel = wa._open_draft(digits, "")
    print(f"Opened through: {channel}")
    print("\nIf the right chat did not appear:")
    print("  - Make sure the WhatsApp desktop app is installed, signed in and up to date.")
    print("  - Or set WHATSAPP_MODE=web in .env to use the browser link instead.")
    print("  - Check the contact's number in contacts.json starts with + and the country code.")


if __name__ == "__main__":
    main()
