# JARVIS on Windows

This copy runs on Windows with the same features as on a Mac, and adds a
free voice. Everything Mac-specific still works exactly as before on a Mac.

## What changed from the original

| Feature | Mac (original) | Windows (this copy) |
|---|---|---|
| Voice | Fish Audio, paid key required | **Free** Microsoft neural voice (British "Ryan") by default; Fish Audio still used if you add a key — on Mac too |
| Open a terminal / run a command | Terminal.app via AppleScript | New console window (Windows Terminal if it is your default) |
| Open a page | Chrome or Firefox via AppleScript | Chrome, Firefox or Edge, launched directly |
| Open code in an editor | VS Code, else default app | VS Code, else default app / Explorer |
| "Look at my screen" | `screencapture` | Built-in Windows screen capture, same size and blank-screen check |
| "What windows are open" | System Events | Built-in Windows window list |
| Notifications when no tab is open | Notification Center | Windows toast notifications |
| Answer a session's permission prompt by voice | Terminal.app tabs only | **Any** console: Windows Terminal, VS Code, or classic console |
| Login health check | macOS Keychain | Claude Code's `.credentials.json` |

Bugs fixed that would have broken Windows:
- The "is this process alive?" check would have sent **Ctrl+C** to other
  programs (signal 0 means Ctrl+C on Windows).
- Windows paths to `claude` lost their backslashes, so the brain could not start.
- With the npm-installed `claude.cmd`, spoken prompts containing `&` or `|`
  could be split into separate commands by cmd.exe. JARVIS now runs Claude
  Code's script with Node directly.
- Restarting JARVIS crashed on Windows-only file-permission calls.

## Install (once)

1. Install **Python 3.11+** (python.org — tick *Add python.exe to PATH*),
   **Node.js 18+** (nodejs.org), **Git for Windows** (git-scm.com) and
   **Google Chrome**.
2. In PowerShell, install Claude Code and log in (needs a Claude Pro or Max plan):
   ```
   npm install -g @anthropic-ai/claude-code
   claude
   ```
   Log in, then type `/exit`. Check `claude --version` shows 2.1.224 or newer.
3. In this folder:
   ```
   pip install -r requirements.txt
   python -m playwright install chromium
   ```

## Run

Double-click **start-jarvis.bat**. Chrome opens; click the page once, allow
the microphone, and speak. The dashboard is at http://localhost:5173/dashboard.html

## Voice options (`.env`)

- `EDGE_VOICE=en-GB-RyanNeural` — any voice from `edge-tts --list-voices`
- `EDGE_RATE=+10%` — speak faster or slower
- `FISH_API_KEY=...` — use Fish Audio instead (paid)
- `JARVIS_TTS=edge` or `fish` — force one engine

## Limits worth knowing

- The free voice uses Microsoft's online speech service: it needs internet,
  like Fish Audio does.
- A Claude Code session running **as Administrator** can only have its
  permission prompts answered if JARVIS is also running as Administrator
  (Windows blocks it otherwise, and JARVIS says so).
- The Terminal colour flash when JARVIS opens a terminal is Mac-only.
