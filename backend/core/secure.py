"""Private-file handling with Windows ACL support."""

from __future__ import annotations

import locale
import os
import stat
import subprocess
from pathlib import Path

WINDOWS = os.name == "nt"
_SYSTEM_SIDS = ("S-1-5-18", "S-1-5-32-544", "S-1-3-0", "S-1-3-4")


def _current_sid() -> str:
    if not WINDOWS:
        return ""
    from . import win32        # Win32 through ctypes: no whoami.exe or PowerShell started per call
    return win32.current_sid()


def make_private(path: str | os.PathLike[str], *, directory: bool = False) -> None:
    """Limit *path* to this user, SYSTEM and Administrators."""
    target = str(Path(path))
    if not WINDOWS:
        os.chmod(target, 0o700 if directory else 0o600)
        return
    sid = _current_sid()
    if not sid:
        raise OSError("cannot determine the current Windows user SID")
    grant = "(OI)(CI)F" if directory else "F"
    p = subprocess.run(
        ["icacls.exe", target, "/inheritance:r", "/grant:r", "*%s:%s" % (sid, grant),
         "*%s:%s" % (_SYSTEM_SIDS[0], grant), "*%s:%s" % (_SYSTEM_SIDS[1], grant)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        encoding=locale.getpreferredencoding(False), errors="replace", timeout=20, check=False,
    )
    if p.returncode != 0:
        raise OSError((p.stderr or "icacls failed").strip())


def is_private(path: str | os.PathLike[str]) -> bool:
    """Whether no Windows principal except this user/system/admin has an allow ACE."""
    target = str(Path(path))
    if not WINDOWS:
        try:
            return stat.S_IMODE(os.stat(target).st_mode) & 0o077 == 0
        except OSError:
            return False
    # the DACL's allow entries through Win32 (ctypes): no PowerShell per call, and no Get-Acl, whose module Windows
    # PowerShell cannot load when PSModulePath also names PowerShell 7's modules. Unreadable or unknown: not private.
    from . import win32
    me = win32.current_sid()
    sids = win32.allowed_sids(target)
    return bool(me) and sids is not None and all(sid in (me,) + _SYSTEM_SIDS for sid in sids)


def read_private(path: str | os.PathLike[str]) -> str:
    """Read a private UTF-8 secret file, refusing a broadly readable ACL or Unix mode."""
    target = Path(path).expanduser()
    if not target.is_file():
        return ""
    if not is_private(target):
        raise PermissionError("%s is readable by other users" % target)
    return target.read_text(encoding="utf-8").strip()
