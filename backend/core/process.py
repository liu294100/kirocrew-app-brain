"""Small cross-platform helpers for subprocess process groups."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
from typing import Any

WINDOWS = os.name == "nt"
_WINDOWS_SHELL_META = frozenset("&|<>^`$%;()\r\n")


def shell_join(args: list[str] | tuple[str, ...]) -> str:
    """Render app-controlled arguments for an agent's shell command.

    Windows' command interpreters disagree about quoting.  This function only accepts
    values whose validation excludes every command metacharacter, then uses the normal
    Windows argv quoting for paths with spaces.  Values copied from GitLab content must
    never reach this function; callers pass them to the agent as prose instead.
    """
    values = [str(arg) for arg in args]
    if WINDOWS and any(any(ch in value for ch in _WINDOWS_SHELL_META) for value in values):
        raise ValueError("Windows shell command contains a metacharacter")
    return subprocess.list2cmdline(values) if WINDOWS else shlex.join(values)


def group_kwargs(hold: int | None = None) -> dict[str, Any]:
    """Popen options for a child group that can be stopped on timeout."""
    if WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {
        "start_new_session": True,
        "pass_fds": () if hold is None else (hold,),
    }


def interrupt_group(child: subprocess.Popen[Any]) -> None:
    """Ask a child process group to stop, falling back to the child itself."""
    try:
        if WINDOWS:
            child.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        else:
            os.killpg(child.pid, signal.SIGINT)
    except (OSError, ValueError):
        try:
            child.terminate()
        except OSError:
            pass


def command_line(pid: int) -> str:
    """Return a process command line, or an empty string when it is gone."""
    if WINDOWS:
        script = r'''$p = Get-CimInstance Win32_Process -Filter "ProcessId=$env:BRAIN_PROCESS_PID"
if ($null -eq $p) { exit 1 }
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::Out.Write($p.CommandLine)
'''
        env = dict(os.environ)
        env["BRAIN_PROCESS_PID"] = str(pid)
        try:
            p = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=15, env=env,
                               check=False)
            return (p.stdout or "").strip() if p.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        p = subprocess.run(["ps", "-ww", "-o", "stat=,command=", "-p", str(pid)], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    parts = (p.stdout or "").strip().split(None, 1)
    return parts[1] if p.returncode == 0 and len(parts) == 2 and not parts[0].startswith("Z") else ""


def terminate_pid(pid: int) -> None:
    """Force-stop a known process and its descendants."""
    if WINDOWS:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def kill_group(child: subprocess.Popen[Any]) -> None:
    """Force-stop a child process group and its descendants when possible."""
    if WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(child.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        child.kill()
    except OSError:
        pass
