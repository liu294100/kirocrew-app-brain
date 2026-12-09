"""The few Win32 calls the app needs on native Windows, through ctypes, so no PowerShell is started for them (one
took 0.5-3 s per call): a process's command line and creation time, the current user's SID, and the allow entries of
a file's DACL. Standard library only (patrol_reply.py and brain_win.py load the app's modules by file path).
Import it on Windows only.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x4
ACCESS_ALLOWED_ACE_TYPE = 0
ACCESS_DENIED_ACE_TYPE = 1
INHERIT_ONLY_ACE = 0x08
ProcessCommandLineInformation = 60
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004 - (1 << 32)
STATUS_BUFFER_OVERFLOW = 0x80000005 - (1 << 32)
STATUS_BUFFER_TOO_SMALL = 0xC0000023 - (1 << 32)

_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.LocalFree.argtypes = [wintypes.HLOCAL]
_ntdll.NtQueryInformationProcess.restype = ctypes.c_long
_ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                             ctypes.POINTER(wintypes.ULONG)]
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD)]
_adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
_adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
_adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(ctypes.c_void_p)]
_adv.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]


class _UnicodeString(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]


class _AclHeader(ctypes.Structure):
    _fields_ = [("AclRevision", ctypes.c_ubyte), ("Sbz1", ctypes.c_ubyte), ("AclSize", wintypes.WORD),
                ("AceCount", wintypes.WORD), ("Sbz2", wintypes.WORD)]


class _AceHeader(ctypes.Structure):
    _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD)]


def _open_live(pid: int):
    """A query handle to *pid* while it still runs, else None (gone, or not this user's to look at)."""
    if pid <= 0:
        return None
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    code = wintypes.DWORD()
    if not _k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != STILL_ACTIVE:
        _k32.CloseHandle(h)
        return None
    return h


def command_line(pid: int) -> str:
    """The command line *pid* was started with; "" when it is gone or cannot be read."""
    h = _open_live(pid)
    if h is None:
        return ""
    try:
        size = wintypes.ULONG(0)
        status = _ntdll.NtQueryInformationProcess(h, ProcessCommandLineInformation, None, 0, ctypes.byref(size))
        if status not in (STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_OVERFLOW, STATUS_BUFFER_TOO_SMALL) \
                or not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if _ntdll.NtQueryInformationProcess(h, ProcessCommandLineInformation, buf, size, ctypes.byref(size)) != 0:
            return ""
        us = _UnicodeString.from_buffer(buf)
        return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer and us.Length else ""
    finally:
        _k32.CloseHandle(h)


def creation_time(pid: int) -> str:
    """*pid*'s creation time (FILETIME, 100 ns since 1601) as text, which with the pid names one process; "" when it
    is gone."""
    h = _open_live(pid)
    if h is None:
        return ""
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return ""
        return "ft:%d" % ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        _k32.CloseHandle(h)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
_k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPPROCESS = 0x2


def processes() -> list[tuple[int, int, str]]:
    """(pid, parent pid, exe name) of every process now. A parent pid is only what it was at the child's start: that
    process may be gone and its pid reused by another, which is why descendants() also compares start times."""
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    out = []
    try:
        e = _ProcessEntry()
        e.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile))
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    return out


def _started(pid: int) -> int:
    """*pid*'s creation time (FILETIME ticks), 0 when it is gone or cannot be read."""
    h = _open_live(pid)
    if h is None:
        return 0
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def descendants(pid: int, skip: tuple[str, ...] = ()) -> list[int]:
    """The processes *pid* started, and theirs, now: each one's parent pid names its parent AND it started after that
    parent did. ``taskkill /T`` goes by the parent pid alone, so when a process whose parent has exited (KiroCrew's
    gateway after its launcher, say) carries a pid since reused by *pid*, it is taken for *pid*'s child and killed too.
    *skip*: exe names (lower case) left out with their own children, e.g. ``conhost.exe``."""
    root = _started(pid)
    if not root:
        return []
    table = processes()
    out, todo, seen = [], [(pid, root)], {pid}
    while todo:
        parent, parent_start = todo.pop()
        for child, ppid, exe in table:
            if ppid != parent or child in seen or exe.lower() in skip:
                continue
            start = _started(child)
            if start and start >= parent_start:
                seen.add(child)
                out.append(child)
                todo.append((child, start))
    return out


def terminate(pid: int) -> bool:
    """End *pid* at once (exit code 1); False when it is gone or may not be ended."""
    h = _k32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        return bool(_k32.TerminateProcess(h, 1))
    finally:
        _k32.CloseHandle(h)


def kill_tree(pid: int, skip: tuple[str, ...] = ()) -> None:
    """End *pid* and its descendants() at once. The tree is read before anything ends; *pid* first, so it starts
    nothing new while its children end."""
    tree = descendants(pid, skip)
    terminate(pid)
    for child in tree:
        terminate(child)


def _sid_text(psid) -> str:
    out = wintypes.LPWSTR()
    if not _adv.ConvertSidToStringSidW(psid, ctypes.byref(out)):
        return ""
    try:
        return out.value or ""
    finally:
        _k32.LocalFree(ctypes.cast(out, wintypes.HLOCAL))


def current_sid() -> str:
    """The SID of the user this process runs as ("S-1-5-21-…"); "" when Windows does not say."""
    tok = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(tok)):
        return ""
    try:
        size = wintypes.DWORD(0)
        _adv.GetTokenInformation(tok, TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if not _adv.GetTokenInformation(tok, TOKEN_USER_CLASS, buf, size, ctypes.byref(size)):
            return ""
        psid = ctypes.c_void_p.from_buffer(buf).value        # TOKEN_USER.User.Sid, the struct's first member
        return _sid_text(psid)
    finally:
        _k32.CloseHandle(tok)


def allowed_sids(path: str) -> list[str] | None:
    """The SIDs the DACL of *path* grants anything to, or None when it cannot be told: the DACL cannot be read, there
    is none (everyone may do everything), or it holds an allow entry of a kind not read here (object or callback
    entries), which counts as unknown rather than as nobody."""
    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    if _adv.GetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, None, None, ctypes.byref(dacl),
                                  None, ctypes.byref(sd)) != 0:
        return None
    try:
        if not dacl.value:
            return None
        count = _AclHeader.from_address(dacl.value).AceCount
        out = []
        for i in range(count):
            ace = ctypes.c_void_p()
            if not _adv.GetAce(dacl, i, ctypes.byref(ace)):
                return None
            head = _AceHeader.from_address(ace.value)
            kind = head.AceType
            if head.AceFlags & INHERIT_ONLY_ACE:
                continue        # applies only to what is made inside a folder, never to *path* itself
            if kind == ACCESS_ALLOWED_ACE_TYPE:
                # ACCESS_ALLOWED_ACE: header (4 bytes), Mask (4 bytes), then the SID
                sid = _sid_text(ace.value + ctypes.sizeof(_AceHeader) + 4)
                if not sid:
                    return None
                out.append(sid)
            elif kind != ACCESS_DENIED_ACE_TYPE and kind in (5, 9, 11, 12):     # object / callback allow entries
                return None
        return out
    finally:
        _k32.LocalFree(sd.value)
