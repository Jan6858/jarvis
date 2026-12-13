"""winplat.py — the Windows half of everything that is AppleScript on a Mac.

Every macOS-only module (actions, notifier, screen, dialog, preflight,
session_watch, the `claude` launchers) checks `sys.platform == "win32"` and
hands over to a function here. The Mac paths are untouched.

Standard library only (ctypes + the PowerShell that ships with Windows):
no new dependency, same rule as the rest of the project.

The safety rules carry over from the macOS modules unchanged:

- Untrusted text (session titles, transcript lines, URLs from a model) is
  never formatted into script source. PowerShell gets it through environment
  variables; programs get it as their own argv entries.
- The permission-prompt keypress keeps dialog.py's three rules: target by
  identity, never by focus; a closed vocabulary; never raise.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

log = logging.getLogger("jarvis.winplat")

IS_WINDOWS = sys.platform == "win32"

CREATE_NEW_CONSOLE = 0x00000010
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def _hidden_flags() -> int:
    return CREATE_NO_WINDOW if IS_WINDOWS else 0


async def _run(*args: str, timeout: float, env: dict | None = None,
               creationflags: int | None = None) -> tuple[int, str, str]:
    """Run one program (argv list, never a shell string). Never raises."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            creationflags=_hidden_flags() if creationflags is None else creationflags,
        )
    except OSError as e:
        return -1, "", f"failed to spawn {args[0] if args else '?'}: {e}"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.communicate()
        except Exception:
            pass
        return -1, "", f"{args[0]} timed out after {timeout}s"
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _powershell() -> str:
    """Windows PowerShell 5.1: always installed, and the one with WinRT."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    exe = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(exe) if exe.exists() else (shutil.which("powershell") or "powershell.exe")


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


async def run_powershell(script: str, *, env_extra: dict[str, str] | None = None,
                         timeout: float = 10.0) -> tuple[int, str, str]:
    """Run a FIXED script. Data goes in `env_extra`, never into `script`."""
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return await _run(_powershell(), "-NoProfile", "-NonInteractive",
                      "-ExecutionPolicy", "Bypass", "-EncodedCommand", _encoded(script),
                      timeout=timeout, env=env)


# ── launching `claude` ──────────────────────────────────────────────────────

def claude_argv(path: str) -> list[str]:
    """The argv prefix that runs Claude Code, for brain.py and run_executor.py.

    `shlex.split` (what the Mac path uses) eats the backslashes of a Windows
    path, so it is never applied here. And an npm install puts `claude.cmd`
    on PATH: a .cmd is run through cmd.exe, which re-parses its arguments, so
    a spoken prompt containing `&` or `|` would be split into commands. When
    the .cmd's own node script can be found, node runs it directly instead.
    """
    p = path.strip().strip('"')
    if not p.lower().endswith((".cmd", ".bat")):
        found = shutil.which(p) if not os.path.isabs(p) else p
        p = found or p
    if p.lower().endswith((".cmd", ".bat")):
        cli = (Path(p).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js")
        node = shutil.which("node")
        if cli.exists() and node:
            return [node, str(cli)]
        log.warning("claude is a .cmd shim and its cli.js was not found; "
                    "prompts with & | < > ^ %% may be misread by cmd.exe. "
                    "Install Claude Code with the native Windows installer to avoid this.")
    return [p]


# ── process liveness ────────────────────────────────────────────────────────

def pid_alive(pid: int) -> bool:
    """`os.kill(pid, 0)` on Windows is NOT a probe: signal 0 is CTRL_C_EVENT,
    sent to a whole console process group. Ask the kernel instead."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        # Access denied still means the process exists.
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return True
        return code.value == 259                 # STILL_ACTIVE
    finally:
        k.CloseHandle(h)


# ── notifications ───────────────────────────────────────────────────────────

# Fixed script. Title/message/subtitle arrive as environment variables and are
# XML-escaped inside PowerShell: they are never PowerShell source.
_TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$esc = [System.Security.SecurityElement]
$t = $esc::Escape([string]$env:JARVIS_N_TITLE)
$m = $esc::Escape([string]$env:JARVIS_N_MESSAGE)
$s = $esc::Escape([string]$env:JARVIS_N_SUBTITLE)
$lines = "<text>$t</text>"
if ($s) { $lines += "<text>$s</text>" }
$lines += "<text>$m</text>"
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'>$lines</binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""

_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def toast_env(title: str, message: str, subtitle: str) -> dict[str, str]:
    clean = lambda s: _XML_BAD.sub(" ", s or "")
    return {"JARVIS_N_TITLE": clean(title), "JARVIS_N_MESSAGE": clean(message),
            "JARVIS_N_SUBTITLE": clean(subtitle)}


def notifications_available() -> bool:
    return IS_WINDOWS


async def notify(title: str, message: str, subtitle: str, timeout: float) -> bool:
    rc, _out, err = await run_powershell(_TOAST_SCRIPT, env_extra=toast_env(title, message, subtitle),
                                         timeout=timeout)
    if rc != 0:
        log.warning(f"notifier: toast failed ({rc}): {err.strip()[:200]}")
        return False
    return True


# ── terminal, browser, editor ───────────────────────────────────────────────

def split_cd_command(command: str) -> tuple[str | None, str]:
    """Callers build `cd <shlex-quoted path> && <cmd>` (or just `cd <path>`).
    Recover the directory and the command so neither goes through a shell
    string on Windows."""
    command = (command or "").strip()
    if not command.startswith("cd "):
        return None, command
    head, sep, rest = command.partition(" && ")
    try:
        parts = shlex.split(head)
    except ValueError:
        return None, command
    if len(parts) != 2:
        return None, command
    return parts[1], rest.strip() if sep else ""


def terminal_argv(command: str) -> tuple[list[str], str | None]:
    cwd, cmd = split_cd_command(command)
    if cwd and not os.path.isdir(cwd):
        cwd = None
    comspec = os.environ.get("ComSpec") or "cmd.exe"
    argv = [comspec, "/k", cmd] if cmd else [comspec]
    return argv, cwd


async def open_terminal(command: str = "") -> dict:
    """A new, visible console window (Windows Terminal if it is the default)."""
    argv, cwd = terminal_argv(command)
    try:
        subprocess.Popen(argv, cwd=cwd, creationflags=CREATE_NEW_CONSOLE,
                         close_fds=True)
        ok = True
    except OSError as e:
        log.error(f"open_terminal failed: {e}")
        ok = False
    return {"success": ok,
            "confirmation": "Terminal is open, sir." if ok else "I had trouble opening a terminal, sir."}


_SAFE_URL = re.compile(r"^(https?|file)://", re.IGNORECASE)


def _program_files_candidates(*rel: str) -> list[Path]:
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    return [Path(r, *rel) for r in roots if r]


def find_browser(browser: str) -> str | None:
    if browser == "firefox":
        cands = _program_files_candidates("Mozilla Firefox", "firefox.exe")
        name = "firefox"
    elif browser == "edge":
        cands = _program_files_candidates("Microsoft", "Edge", "Application", "msedge.exe")
        name = "msedge"
    else:
        cands = _program_files_candidates("Google", "Chrome", "Application", "chrome.exe")
        name = "chrome"
    for c in cands:
        if c.exists():
            return str(c)
    return shutil.which(name)


def browser_argv(exe: str, url: str, browser: str) -> list[str] | None:
    """`--` ends Chromium's switches, so a URL can never become a flag."""
    if not _SAFE_URL.match(url or "") or any(c in url for c in "\r\n\x00"):
        return None
    if browser == "firefox":
        return [exe, "-new-tab", url]
    return [exe, "--", url]


async def open_browser(url: str, browser: str = "chrome") -> dict:
    which = browser.lower()
    app_name = {"firefox": "Firefox", "edge": "Edge"}.get(which, "Chrome")
    exe = find_browser(which)
    argv = browser_argv(exe, url, which) if exe else None
    ok = False
    if argv:
        try:
            subprocess.Popen(argv, close_fds=True)
            ok = True
        except OSError as e:
            log.error(f"open_browser ({app_name}) failed: {e}")
    elif not exe:
        log.error(f"open_browser: {app_name} is not installed")
    else:
        log.error(f"open_browser: refusing URL {url[:80]!r}")
    return {"success": ok,
            "confirmation": f"Pulled that up in {app_name}, sir." if ok else f"{app_name} ran into a problem, sir."}


def find_vscode() -> str | None:
    for c in _program_files_candidates("Programs", "Microsoft VS Code", "Code.exe") + \
             _program_files_candidates("Microsoft VS Code", "Code.exe"):
        if c.exists():
            return str(c)
    shim = shutil.which("code")
    if shim:
        exe = Path(shim).resolve().parent.parent / "Code.exe"   # ...\bin\code.cmd
        if exe.exists():
            return str(exe)
    return None


async def open_in_editor(path: str) -> dict:
    code = find_vscode()
    editor = "VS Code" if code else "your editor"
    try:
        if code:
            subprocess.Popen([code, str(path)], close_fds=True)
        else:
            os.startfile(str(path))           # default app; Explorer for folders
        ok = True
    except OSError as e:
        log.error(f"open_in_editor failed: {e}")
        ok = False
    return {"success": ok, "editor": editor,
            "confirmation": f"Opened that in {editor}, sir." if ok else f"{editor} wouldn't open that, sir."}


async def get_chrome_tab_info() -> dict:
    """Title of the front Chrome window. Windows publishes no tab URL."""
    for w in list_windows_sync():
        if w[0].lower() == "chrome" and w[1].endswith(" - Google Chrome"):
            return {"title": w[1][: -len(" - Google Chrome")], "url": ""}
    return {}


# ── seeing the screen ───────────────────────────────────────────────────────

def png_encode(width: int, height: int, rgb: bytes) -> bytes:
    """A minimal PNG writer (zlib is stdlib): 8-bit RGB, filter 0."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def fit(width: int, height: int, max_edge: int) -> tuple[int, int]:
    if max(width, height) <= max_edge:
        return width, height
    s = max_edge / max(width, height)
    return max(1, round(width * s)), max(1, round(height * s))


def _user32_gdi32():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32", use_last_error=True)
    H = wintypes.HANDLE
    u.GetDC.restype = H; u.GetDC.argtypes = [wintypes.HWND]
    u.ReleaseDC.argtypes = [wintypes.HWND, H]
    g.CreateCompatibleDC.restype = H; g.CreateCompatibleDC.argtypes = [H]
    g.CreateCompatibleBitmap.restype = H
    g.CreateCompatibleBitmap.argtypes = [H, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype = H; g.SelectObject.argtypes = [H, H]
    g.DeleteObject.argtypes = [H]; g.DeleteDC.argtypes = [H]
    g.SetStretchBltMode.argtypes = [H, ctypes.c_int]
    g.SetBrushOrgEx.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    g.StretchBlt.argtypes = [H] + [ctypes.c_int] * 4 + [H] + [ctypes.c_int] * 4 + [wintypes.DWORD]
    g.GetDIBits.argtypes = [H, H, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
    return ctypes, wintypes, u, g


def _monitors(ctypes, wintypes, u) -> list[tuple[int, int, int, int, bool]]:
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    out = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _lp):
        mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
        if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out.append((r.left, r.top, r.right - r.left, r.bottom - r.top, bool(mi.dwFlags & 1)))
        return True
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    u.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, PROC, wintypes.LPARAM]
    u.EnumDisplayMonitors(None, None, PROC(cb), 0)
    return out


class _DpiAware:
    """Physical pixels for this thread only; the rest of the process is untouched."""
    def __enter__(self):
        import ctypes
        self.u = ctypes.WinDLL("user32")
        self.old = None
        try:
            f = self.u.SetThreadDpiAwarenessContext
            f.restype = ctypes.c_void_p; f.argtypes = [ctypes.c_void_p]
            self.old = f(ctypes.c_void_p(-4))          # PER_MONITOR_AWARE_V2
        except AttributeError:
            pass
        return self

    def __exit__(self, *exc):
        if self.old:
            import ctypes
            self.u.SetThreadDpiAwarenessContext(ctypes.c_void_p(self.old))


def capture_sync(display: int | None, max_edge: int) -> tuple[bytes, int, int, list]:
    """(png, w, h, sample_pixels). Raises RuntimeError with a speakable reason."""
    ctypes, wintypes, u, g = _user32_gdi32()
    with _DpiAware():
        mons = _monitors(ctypes, wintypes, u)
        if not mons:
            raise RuntimeError("I couldn't find a display, sir")
        if display:
            if display < 1 or display > len(mons):
                raise RuntimeError(f"I can only see {len(mons)} display{'s' if len(mons) != 1 else ''}, sir")
            left, top, w, h, _ = mons[display - 1]
        else:
            left, top, w, h, _ = next((m for m in mons if m[4]), mons[0])
        dw, dh = fit(w, h, max_edge)
        screen_dc = u.GetDC(None)
        mem = g.CreateCompatibleDC(screen_dc)
        bmp = g.CreateCompatibleBitmap(screen_dc, dw, dh)
        old = g.SelectObject(mem, bmp)
        try:
            g.SetStretchBltMode(mem, 4)                 # HALFTONE: a readable downscale
            g.SetBrushOrgEx(mem, 0, 0, None)
            if not g.StretchBlt(mem, 0, 0, dw, dh, screen_dc, left, top, w, h,
                                0x00CC0020 | 0x40000000):   # SRCCOPY | CAPTUREBLT
                raise RuntimeError("I couldn't get a picture of your screen, sir")

            class BIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                            ("biClrImportant", wintypes.DWORD)]
            bih = BIH(ctypes.sizeof(BIH), dw, -dh, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ctypes.create_string_buffer(dw * dh * 4)
            g.SelectObject(mem, old)
            if not g.GetDIBits(mem, bmp, 0, dh, buf, ctypes.byref(bih), 0):
                raise RuntimeError("I couldn't get a picture of your screen, sir")
            old = None
        finally:
            if old:
                g.SelectObject(mem, old)
            g.DeleteObject(bmp)
            g.DeleteDC(mem)
            u.ReleaseDC(None, screen_dc)
    bgra = buf.raw
    rgb = bytearray(dw * dh * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    sample = []
    step_x, step_y = max(1, dw // 32), max(1, dh // 32)
    for y in range(0, dh, step_y):
        for x in range(0, dw, step_x):
            i = (y * dw + x) * 3
            sample.append((rgb[i], rgb[i + 1], rgb[i + 2]))
    return png_encode(dw, dh, bytes(rgb)), dw, dh, sample


def list_windows_sync() -> list[tuple[str, str, bool]]:
    """(app, title, frontmost) for real top-level windows, front app first."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    k = ctypes.WinDLL("kernel32")
    H = wintypes.HWND
    u.GetForegroundWindow.restype = H
    u.GetAncestor.restype = H; u.GetAncestor.argtypes = [H, wintypes.UINT]
    u.GetWindow.restype = H; u.GetWindow.argtypes = [H, wintypes.UINT]
    u.IsWindowVisible.argtypes = [H]
    u.GetWindowTextLengthW.argtypes = [H]
    u.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowLongW.argtypes = [H, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(wintypes.DWORD)]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmGetWindowAttribute.argtypes = [H, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    except OSError:
        dwm = None
    fg = u.GetForegroundWindow()
    fg = u.GetAncestor(fg, 2) if fg else None
    names: dict[int, str] = {}

    def proc_name(pid: int) -> str:
        if pid in names:
            return names[pid]
        name = "?"
        h = k.OpenProcess(0x1000, False, pid)
        if h:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = Path(buf.value).stem
            k.CloseHandle(h)
        names[pid] = name
        return name

    found: list[tuple[str, str, bool]] = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)

    def cb(hwnd, _lp):
        if not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, 4):        # GW_OWNER
            return True
        if u.GetWindowLongW(hwnd, -20) & 0x80:                         # WS_EX_TOOLWINDOW
            return True
        if dwm is not None:
            cloaked = wintypes.DWORD()
            if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
                return True
        n = u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if not title or title == "Program Manager":
            return True
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append((proc_name(pid.value), title, bool(fg) and hwnd == fg))
        return True
    u.EnumWindows(PROC(cb), 0)
    found.sort(key=lambda w: not w[2])
    return found


# ── answering a permission prompt ───────────────────────────────────────────
#
# Identity, not focus. A throw-away, consoleless helper process attaches to
# the target pid's OWN console (AttachConsole) and writes the key straight
# into that console's input buffer (WriteConsoleInputW on CONIN$). That is
# Windows' equivalent of typing into one exact tty: it reaches that session
# and no other, whether it is hosted by Windows Terminal, VS Code or a classic
# console window, and it never moves focus — so it cannot land in whatever
# the user is typing in. The console's window handle (a hidden pseudo-window
# under Windows Terminal) is the identity, re-checked at press time.

_CONSOLE_HELPER = r"""
import ctypes, sys
from ctypes import wintypes
k = ctypes.WinDLL('kernel32', use_last_error=True)
u = ctypes.WinDLL('user32')
k.GetConsoleWindow.restype = wintypes.HWND
k.AttachConsole.argtypes = [wintypes.DWORD]
k.CreateFileW.restype = wintypes.HANDLE
k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k.CloseHandle.argtypes = [wintypes.HANDLE]
u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
class KEY(ctypes.Structure):
    _fields_ = [('down', wintypes.BOOL), ('repeat', wintypes.WORD), ('vk', wintypes.WORD),
                ('scan', wintypes.WORD), ('ch', wintypes.WCHAR), ('state', wintypes.DWORD)]
class REC(ctypes.Structure):
    _fields_ = [('type', wintypes.WORD), ('key', KEY)]
k.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(REC), wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD)]
pid = int(sys.argv[1])
k.FreeConsole()
if not k.AttachConsole(pid):
    print('denied' if ctypes.get_last_error() == 5 else 'none'); sys.exit(0)
try:
    h = k.GetConsoleWindow() or 0
    if len(sys.argv) == 2:
        print(h or 'none'); sys.exit(0)
    expect, key = int(sys.argv[2]), sys.argv[3]
    if h != expect:
        print('moved'); sys.exit(0)
    if key == 'return':
        vk, ch = 0x0D, '\r'
    elif key == 'escape':
        vk, ch = 0x1B, '\x1b'
    elif len(key) == 1 and key in '123456789':
        vk, ch = 0x30 + int(key), key
    else:
        print('bad_key'); sys.exit(0)
    scan = u.MapVirtualKeyW(vk, 0)
    recs = (REC * 2)(REC(1, KEY(True, 1, vk, scan, ch, 0)), REC(1, KEY(False, 1, vk, scan, ch, 0)))
    conin = k.CreateFileW('CONIN$', 0xC0000000, 3, None, 3, 0, None)
    if not conin or conin == wintypes.HANDLE(-1).value:
        print('failed'); sys.exit(0)
    n = wintypes.DWORD()
    ok = k.WriteConsoleInputW(conin, recs, 2, ctypes.byref(n))
    k.CloseHandle(conin)
    print('ok' if ok and n.value == 2 else 'failed')
finally:
    k.FreeConsole()
"""

HELPER_TIMEOUT = 4.0


def _helper(*args: str) -> str:
    try:
        out = subprocess.run([sys.executable, "-I", "-c", _CONSOLE_HELPER, *args],
                             capture_output=True, text=True, timeout=HELPER_TIMEOUT,
                             stdin=subprocess.DEVNULL,
                             creationflags=DETACHED_PROCESS if IS_WINDOWS else 0)
    except Exception as e:
        log.warning(f"console helper failed: {e}")
        return "failed"
    return out.stdout.strip() or "failed"


def console_for_pid(pid: int) -> str | None:
    """`win:<hwnd>` — the identity dialog.py uses where macOS uses a tty."""
    res = _helper(str(int(pid)))
    return f"win:{res}" if res.isdigit() and res != "0" else None


def send_console_key(pid: int, ident: str, key: str) -> str:
    """'ok', 'none', 'moved', 'denied' or 'failed'. Re-checks identity first."""
    if not ident.startswith("win:") or not ident[4:].isdigit():
        return "none"
    return _helper(str(int(pid)), ident[4:], key)


# ── Claude Code login (no Keychain on Windows) ──────────────────────────────

def read_refresh_expiry(config_dir: Path) -> float | None:
    """Claude Code keeps its login in `.credentials.json` off macOS."""
    import json
    try:
        data = json.loads((config_dir / ".credentials.json").read_text("utf-8"))
        v = data["claudeAiOauth"]["refreshTokenExpiresAt"]
        return v / 1000.0 if isinstance(v, (int, float)) else None
    except Exception:
        return None
