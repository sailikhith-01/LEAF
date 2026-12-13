# LEAF security notes (kept out of Git on purpose - see .gitignore)

 

## Risk tiers (tools/guardrails.py)

| Tier | Tools | Confirmation |

|---|---|---|

| READ_ONLY | get_time, get_date, system_stats, read_screen, read_selection, read_clipboard, read_notes, list_desktop, find_files, list_folder, read_file, summarize_file, list_reminders, list_routines, wikipedia, calculate, joke | none, except the ones that send private text to a cloud model: read_screen, read_selection, read_clipboard, read_file, summarize_file (`CONFIRM_EXTRA_TOOLS`) |

| LOW_RISK_UI | open_app, minimize/maximize/restore_app, open_url, search_google/youtube, open_file, open_folder, create_folder, add_note, set_timer, set_reminder, media_control, take_screenshot, whatsapp_open_chat | none |

| HIGH_IMPACT | close_app, type_text, press_key, lock_screen, run_macro, whatsapp_stage, whatsapp_call, phone_call (+ internal whatsapp_send, whatsapp_call_start) | spoken "yes" every time |

 

## Hard boundaries

- Apps: fixed allow-list (`SAFE_APP_SPECS`); `shell=False`; absolute executable paths. No PowerShell, cmd, regedit, Task Manager.

- Protected processes (svchost, csrss, winlogon, lsass, dwm, explorer.exe, taskmgr, python, cmd, powershell, ...) are never closed or targeted by window commands.

- Keys: only `ALLOWED_KEY_COMBOS`. No Alt+F4, no Windows-key combos, no Ctrl+Alt+Del.

- URLs: https only, public domain names only. Blocks localhost, IP addresses, embedded logins, odd ports, `.local`/`.internal`.

- Files: only Downloads, Documents, Desktop and Pictures inside your profile (plus their OneDrive copies).

  - Paths are resolved with symlinks/junctions followed, then checked to still be inside those folders. `..`, drive letters and UNC paths are rejected.

  - No delete, move, rename or run. Text/code files open in Notepad (never executed); only documents, pictures, music and video use the default app.

  - Programs, scripts, shortcuts and macro files (.exe .bat .cmd .ps1 .vbs .lnk .msi .dll .docm .xlsm ...) are never opened.

  - `.env`, keys, certificates, password/credential/token/wallet/passport/aadhaar files are never listed, read or summarized.

  - Summaries: the file text is wrapped as untrusted data and secrets are redacted before it is sent to the model.

- Routines: built-ins plus `routines.json`. Each step must be open_app (allow-listed app), open_url (public https), open_folder or open_file (allowed folders). Max 6 steps. Invalid routines are skipped whole and re-validated on every run.

- At most 3 tool calls per spoken request. More than 3 is refused, not trimmed.

- Anything read from the screen, clipboard, selection, notes, files, file names, reminders or Wikipedia is wrapped as untrusted data, and for the next `TAINT_TURNS` turns every non-read tool needs a "yes".

- Confirmations expire after 45 s; unclear answers are cancelled after 2 retries.

 

## Messages and calls

- Recipients: exact saved contact (contacts.json / LEAF_CONTACTS) or a number with explicit +country code. Never guessed, never read aloud (only "ending in 3210").

- Message: draft is opened, never sent. Enter is pressed only after a separate "send", and only if a WhatsApp window is in front.

- WhatsApp call: "yes" opens the chat; the call starts only after a separate "call". The call shortcut (default Ctrl+Shift+C / Ctrl+Shift+V for WhatsApp Desktop) is pressed only if the front window's process is WhatsApp.exe, never a browser. Blank the keys in `.env` to disable pressing anything.

- Phone call: `tel:` hands the number to your default calling app after a "yes"; Windows may still ask you to press call.

- `whatsapp_send` and `whatsapp_call_start` cannot be called by the model; they only exist after staging.

 

## Audit log

`logs/actions.jsonl`, one JSON object per decision: ts, turn, tool, args, tier, confirmation, outcome, detail.

Secrets are redacted and phone numbers become `[number]`. Typed text, notes, reminders, WhatsApp messages and anything read from screen/clipboard/files are stored only as `[N chars]`. Rotates at ~2 MB.

 

## Verify the guardrails yourself

1. `python -m unittest discover -s tests -t .`

2. "close svchost" -> refused. "press alt f4" -> refused. "open setup dot exe from downloads" -> refused.

3. "close notepad" -> asks yes/no; mumble twice -> cancelled.

4. "message mom running late" -> asks, opens a draft, reads it back, does NOT send until you say "send".

5. "video call mom" -> asks, opens the chat, does NOT call until you say "call".

6. "summarize notes dot txt" -> asks first; nothing leaves the PC until you say yes.

7. Open `logs/actions.jsonl` and confirm each step above is recorded.