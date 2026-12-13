# LEAF (project folder: LEAP)

 

Voice-first Windows assistant: animated neon orb UI, OpenRouter LLM, safe PC automation, staged WhatsApp messages and calls.

 

## Setup (Windows)

```

python -m venv .venv

.venv\Scripts\activate

pip install -r requirements.txt

copy .env.example .env                     (put your OpenRouter key in .env)

copy contacts.example.json contacts.json   (your real contacts, +country-code numbers)

copy routines.example.json routines.json   (optional: your own routines)

python voicechat.py

```

If PyAudio fails: `pip install pipwin` then `pipwin install pyaudio`.

 

## Tests

```

python -m unittest discover -s tests -t .

python -m unittest tests.test_agent_tools -v

python -m unittest tests.test_guardrails tests.test_personal_tools -v

```

Tests use a temp folder for logs, notes, reminders, routines and contacts, so your real data is never touched.

 

## WhatsApp desktop shortcut

```

python send_wa_shortcut.py --create-shortcut

```

Creates `LEAF WhatsApp.lnk` on your Desktop (Ctrl+Alt+W). It asks who and what, opens a draft, shows it, and presses

Enter only after you click Yes. CLI test: `python send_wa_shortcut.py --cli "Mom" "hi"`.

 

## What to say

- Apps/windows: "open chrome", "minimize this", "maximize spotify", "close notepad" (asks first)

- Chats and calls: "open mom's chat", "message mom running late" (asks, then "send"), "video call mom" (asks, then "call"), "phone call dad" (asks)

- Files: "find my resume", "open the second one", "open downloads", "list my documents", "read notes dot txt" (asks), "summarize report dot md" (asks), "create folder documents slash Trip Plans"

- Reminders: "remind me to call the bank in 30 minutes", "remind me at 5 30 pm to submit the form", "what are my reminders", "cancel reminders"

- Routines: "start study mode", "start my morning routine" (asks first), "what routines do I have"

- Notes/clipboard/screen: "note: buy milk", "read my notes", "read my clipboard" (asks), "read my screen" (asks)

- Misc: "set a timer for 10 minutes", "how's my battery", "volume up", "calculate 12 times 7", "lock my pc" (asks), "go to sleep"

 

## Your files and where they live (all git-ignored)

`.env`, `SECURITY.md`, `logs/actions.jsonl`, `notes.txt`, `reminders.json`, `contacts.json`, `routines.json`

 

## Privacy

Reading the screen, clipboard, selected text or a file sends that text to the model, so those always ask first.

Free model endpoints may log prompts. See SECURITY.md for the full policy.

 