# Running JARVIS on Windows (free voice)

This copy has two changes from the original:

1. **Free voice.** No Fish Audio key needed. Without `FISH_API_KEY`, JARVIS
   speaks with Microsoft's free neural voice (`en-GB-RyanNeural`, British male)
   via `edge-tts`. Change it with `EDGE_VOICE=` in `.env`
   (list voices: `edge-tts --list-voices`). Add a Fish key later if you want.
2. **Windows start-up fix.** The token file no longer uses Unix-only calls.

## Install (once)
1. Install **Python 3.11+** (python.org, tick "Add python.exe to PATH"),
   **Node.js 18+** (nodejs.org) and **Google Chrome**.
2. Open PowerShell and install Claude Code, then log in:
   `npm install -g @anthropic-ai/claude-code` then `claude` (log in, then `/exit`).
3. In this folder:
   `pip install -r requirements.txt cryptography`
   `python -m playwright install chromium`
   `cd frontend; npm install; cd ..`

## Run
Double-click **start-jarvis.bat**. Click the Chrome page once, allow the
microphone, and speak.

## What does NOT work on Windows
These features use macOS AppleScript and simply fail/skip on Windows:
screenshots/"look at my screen", window listing, desktop notifications,
pressing keys in Terminal to answer another session's permission prompt,
and the Mac-only "open app/terminal" actions. Talking, brainstorming,
memory, builds, the dashboard and the voice all work.
