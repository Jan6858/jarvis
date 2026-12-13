"""The Windows half (winplat.py): pure logic here, plus that each macOS module
really hands over to it when sys.platform is win32. Nothing here needs
Windows; the ctypes/PowerShell calls themselves are faked at the seam."""
import asyncio
import struct
import sys
import zlib

import pytest

import winplat


def test_split_cd_command_recovers_quoted_path_and_command():
    import shlex
    path = r"C:\Users\Ann Lee\my proj"
    assert winplat.split_cd_command(f"cd {shlex.quote(path)} && npm run dev") == (path, "npm run dev")
    assert winplat.split_cd_command(f"cd {shlex.quote(path)}") == (path, "")
    assert winplat.split_cd_command("npm test") == (None, "npm test")


def test_terminal_argv_uses_cmd_k_and_never_a_shell_string(tmp_path, monkeypatch):
    import shlex
    monkeypatch.setenv("ComSpec", "cmd.exe")
    argv, cwd = winplat.terminal_argv(f"cd {shlex.quote(str(tmp_path))} && npm run dev")
    assert argv == ["cmd.exe", "/k", "npm run dev"]
    assert cwd == str(tmp_path)
    argv, cwd = winplat.terminal_argv("")
    assert argv == ["cmd.exe"] and cwd is None


@pytest.mark.parametrize("url", ["javascript:alert(1)", "--renderer-cmd-prefix=calc",
                                 "http://x\n--flag", "ftp://x"])
def test_browser_argv_refuses_anything_but_http_and_file(url):
    assert winplat.browser_argv("chrome.exe", url, "chrome") is None


def test_browser_argv_ends_chromium_switches_before_the_url():
    assert winplat.browser_argv("c.exe", "https://a.b/?q=1", "chrome") == ["c.exe", "--", "https://a.b/?q=1"]
    assert winplat.browser_argv("f.exe", "https://a.b", "firefox") == ["f.exe", "-new-tab", "https://a.b"]


def test_claude_argv_keeps_backslashes(monkeypatch):
    p = r"C:\Users\me\.local\bin\claude.exe"
    assert winplat.claude_argv(p) == [p]


def test_claude_argv_bypasses_the_cmd_shim(tmp_path, monkeypatch):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off")
    cli = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("")
    monkeypatch.setattr(winplat.shutil, "which", lambda n: "/usr/bin/node" if n == "node" else None)
    assert winplat.claude_argv(str(shim)) == ["/usr/bin/node", str(cli)]


def test_png_encode_round_trips():
    w, h = 3, 2
    rgb = bytes(range(w * h * 3))
    png = winplat.png_encode(w, h, rgb)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", png[16:24]) == (w, h)
    idat_len = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + idat_len])
    assert raw == b"\x00" + rgb[:9] + b"\x00" + rgb[9:]


def test_fit_keeps_aspect_and_never_upscales():
    assert winplat.fit(2560, 1440, 1280) == (1280, 720)
    assert winplat.fit(800, 600, 1280) == (800, 600)


def test_toast_text_is_data_not_script():
    env = winplat.toast_env('a"; Remove-Item C:\\ -Recurse; "', "m\x00\x07", "")
    assert env["JARVIS_N_TITLE"] == 'a"; Remove-Item C:\\ -Recurse; "'
    assert "\x00" not in env["JARVIS_N_MESSAGE"]
    assert "JARVIS_N" not in winplat._TOAST_SCRIPT.split("$env:")[0]


# ── the macOS modules hand over on win32 ────────────────────────────────────

@pytest.fixture
def on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")


def test_actions_route_to_windows(on_windows, monkeypatch):
    import actions
    calls = []

    async def rec(*a, **k):
        calls.append(a)
        return {"success": True, "confirmation": ""}
    for name in ("open_terminal", "open_browser", "open_in_editor"):
        monkeypatch.setattr(winplat, name, rec)
    asyncio.run(actions.open_terminal("cd x"))
    asyncio.run(actions.open_browser("https://a.b"))
    asyncio.run(actions.open_in_editor("p"))
    assert len(calls) == 3


def test_pid_alive_never_calls_os_kill_on_windows(on_windows, monkeypatch):
    import session_watch
    monkeypatch.setattr(session_watch.os, "kill",
                        lambda *a: pytest.fail("os.kill(pid, 0) is CTRL_C_EVENT on Windows"))
    monkeypatch.setattr(winplat, "pid_alive", lambda pid: pid == 42)
    assert session_watch.pid_alive(42) is True
    assert session_watch.pid_alive(7) is False


@pytest.mark.parametrize("res,outcome", [("ok", "sent"), ("moved", "not_found"),
                                         ("none", "not_found"), ("denied", "not_permitted"),
                                         ("failed", "failed")])
def test_dialog_answer_on_windows(on_windows, monkeypatch, res, outcome):
    import dialog
    monkeypatch.setattr(winplat, "console_for_pid", lambda pid: "win:123")
    monkeypatch.setattr(winplat, "send_console_key", lambda pid, ident, key: res)
    assert asyncio.run(dialog.answer(5, "1")) == outcome


def test_dialog_hosted_console_presses_nothing(on_windows, monkeypatch):
    import dialog
    monkeypatch.setattr(winplat, "console_for_pid", lambda pid: None)
    monkeypatch.setattr(winplat, "send_console_key",
                        lambda *a: pytest.fail("must not press without an identity"))
    assert asyncio.run(dialog.answer(5, "return")) == dialog.NO_TTY


def test_dialog_still_refuses_free_text_on_windows(on_windows, monkeypatch):
    import dialog
    monkeypatch.setattr(winplat, "send_console_key", lambda *a: pytest.fail("typed text"))
    assert asyncio.run(dialog.answer(5, "rm -rf")) == dialog.BAD_KEY


def test_screen_routes_to_gdi_and_refuses_blank(on_windows, monkeypatch):
    import screen
    monkeypatch.setattr(winplat, "capture_sync",
                        lambda d, m: (b"\x89PNG", 10, 10, [(0, 0, 0)] * 64))
    with pytest.raises(screen.ScreenError):
        asyncio.run(screen.capture_screen())
    monkeypatch.setattr(winplat, "capture_sync",
                        lambda d, m: (b"\x89PNG", 10, 10, [(i * 3 % 255, i, 9) for i in range(64)]))
    shot = asyncio.run(screen.capture_screen())
    assert (shot.width, shot.height) == (10, 10)


def test_list_windows_on_windows(on_windows, monkeypatch):
    import screen
    monkeypatch.setattr(winplat, "list_windows_sync",
                        lambda: [("chrome", "Docs - Google Chrome", True)] * 30)
    wins = asyncio.run(screen.list_windows())
    assert len(wins) == screen.MAX_WINDOWS and wins[0].frontmost


def test_claude_argv_used_by_brain_and_executor(on_windows, monkeypatch):
    import brain
    import run_executor
    p = r"C:\Users\me\claude.exe"
    monkeypatch.setattr(winplat, "claude_argv", lambda path: [path])
    assert brain._claude_argv(p) == [p]
    assert run_executor._claude_argv(p) == [p]
