"""Small cross-platform helpers for subprocess process groups."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
from typing import Any

WINDOWS = os.name == "nt"
# Characters no Windows path or app-made argument has, and that no quoting below makes safe: a double quote ends a
# quoted word for cmd.exe and for the argv PowerShell builds for a native program; a line break ends the command.
_WINDOWS_NEVER = frozenset("\"\r\n\0")
# cmd.exe expands %VAR% (and !VAR! with delayed expansion) inside double quotes too.
_CMD_NEVER = _WINDOWS_NEVER | frozenset("%!")
_BARE = re.compile(r"^[A-Za-z0-9_\-+=.,:/\\@]+$")       # a word cmd.exe and Windows' argv parsing leave alone
_PS_BARE = re.compile(r"^[A-Za-z0-9_\-.:/\\]+$")         # and PowerShell (no , @ = +: arrays, splatting)
# PowerShell takes these as single quotes as well (its quote characters, not only ').
_PS_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def _windows_values(args: list[str] | tuple[str, ...], never: frozenset) -> list[str]:
    values = [str(arg) for arg in args]
    for value in values:
        bad = sorted({ch for ch in value if ch in never})
        if bad or not value:
            raise ValueError("a Windows command argument holds %s" % (
                ", ".join(repr(ch) for ch in bad) if bad else "nothing"))
        if value.endswith("\\") and not _BARE.match(value):
            # quoted, a trailing backslash would escape the closing quote of the argv Windows programs parse
            raise ValueError("a quoted Windows command argument ends with a backslash: %r" % value)
    return values


def shell_join(args: list[str] | tuple[str, ...]) -> str:
    """A command line for the agent's shell tool, of app-controlled arguments (paths, ids, fixed flags).

    POSIX: ``shlex.join``. Windows: the shell tool of a KiroCrew (KAS) session there is PowerShell, so the command is
    PowerShell's: the call operator ``&`` and each argument that is not a plain word in single quotes, in which
    PowerShell expands nothing (``$``, backticks, ``(``, ``)``, ``;``, ``&`` are literal; a quote is doubled). Values
    that no quoting makes safe (a double quote, a line break) raise ValueError: no Windows path holds them. Text copied
    from GitLab never reaches this function; the agent sends it on stdin.
    """
    if not WINDOWS:
        return shlex.join([str(arg) for arg in args])
    out = []
    for value in _windows_values(args, _WINDOWS_NEVER):
        if _PS_BARE.match(value):
            out.append(value)
            continue
        quoted = value
        for q in _PS_QUOTES:
            quoted = quoted.replace(q, q + q)
        out.append("'%s'" % quoted)
    return "& " + " ".join(out)


def cmd_join(args: list[str] | tuple[str, ...]) -> str:
    """A command line cmd.exe runs (``%ComSpec% /c "<line>"``): how KiroCrew runs an agent spec's hook commands on
    Windows (kiro_crew.hook_runtime.script_hooks, KiroCrew 0.14). Each argument that is not a plain word is put in
    double quotes, in which ``&``, ``|``, ``<``, ``>``, ``^``, ``(`` and ``)`` are literal; ``%`` and ``!`` would still
    be expanded and a double quote ends the word, so those raise ValueError. POSIX: ``shlex.join``."""
    if not WINDOWS:
        return shlex.join([str(arg) for arg in args])
    return " ".join(v if _BARE.match(v) else '"%s"' % v for v in _windows_values(args, _CMD_NEVER))


def group_kwargs(hold: int | None = None) -> dict[str, Any]:
    """Popen options for a child group that can be stopped on timeout."""
    if WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {
        "start_new_session": True,
        "pass_fds": () if hold is None else (hold,),
    }


STOP_FILE_ENV = "BRAIN_APP_STOP_FILE"     # brain_win.py: the file whose creation asks brain to stop as at Ctrl-C


def interrupt_group(child: subprocess.Popen[Any], stop_file: str | None = None) -> None:
    """Ask a child process group to stop: SIGINT to the group (POSIX). Windows, for a brain started through
    brain_win.py with $BRAIN_APP_STOP_FILE (*stop_file*): that file is created, and brain_win.py ends what brain
    started (its process tree, win32.descendants) and raises KeyboardInterrupt in brain, which brain-kit cleans up on (gives
    back a claim, removes a half-made worktree), with or without a console. Otherwise CTRL_BREAK_EVENT to the group,
    which reaches it only when it shares this process's console; when Windows refuses to send it, the whole tree is
    stopped at once (win32.kill_tree), with no cleanup. The caller kills the group (kill_group) if it is still there
    after its grace period. POSIX falls back to the child itself."""
    if WINDOWS and stop_file:
        try:
            with open(stop_file, "a", encoding="utf-8"):
                pass
            return
        except OSError:
            pass
    try:
        if WINDOWS:
            child.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        else:
            os.killpg(child.pid, signal.SIGINT)
    except (OSError, ValueError):
        if WINDOWS:
            kill_group(child)
            return
        try:
            child.terminate()
        except OSError:
            pass


def command_line(pid: int) -> str:
    """Return a process command line, or an empty string when it is gone."""
    if WINDOWS:
        from . import win32        # ctypes (NtQueryInformationProcess): no PowerShell per call
        try:
            return win32.command_line(int(pid)).strip()
        except (OSError, ValueError):
            return ""
    try:
        p = subprocess.run(["ps", "-ww", "-o", "stat=,command=", "-p", str(pid)], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    parts = (p.stdout or "").strip().split(None, 1)
    return parts[1] if p.returncode == 0 and len(parts) == 2 and not parts[0].startswith("Z") else ""


def start_identity(pid: int) -> str:
    """Return a process creation identity, or an empty string when it is gone."""
    if WINDOWS:
        from . import win32        # ctypes (GetProcessTimes): no PowerShell per call
        try:
            return win32.creation_time(int(pid))
        except (OSError, ValueError):
            return ""
    try:
        p = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10, check=False)
        return (p.stdout or "").strip() if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def terminate_pid(pid: int) -> None:
    """Force-stop a known process and its descendants."""
    if WINDOWS:
        from . import win32        # not taskkill /T: it also kills an unrelated process whose dead parent's pid
        try:                       # this one reuses (win32.descendants)
            win32.kill_tree(int(pid))
        except (OSError, ValueError):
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
        from . import win32        # see terminate_pid: never taskkill /T
        try:
            win32.kill_tree(child.pid)
            return
        except OSError:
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
