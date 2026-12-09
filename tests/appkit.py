"""Shared test helpers: the app's modules through its private namespace, an in-memory Kiro Crew chat API, git repos."""

from __future__ import annotations

import importlib
import itertools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import backend.routes  # noqa: F401  (bootstraps the private namespace the app's modules live in)

ROOT = Path(__file__).resolve().parents[1]
BRAINKIT = Path(os.environ.get("BRAIN_TEST_BRAINKIT") or Path.home() / "warren_ws" / "brain-kit")
# the KiroCrew agent spec brain-kit ships: crew/brain-dev-crew.json since brain-kit a5e5328, crew/brain-dev.json before
CREW_SRC = next((p for p in (BRAINKIT / "crew" / "brain-dev-crew.json", BRAINKIT / "crew" / "brain-dev.json") if p.exists()),
                BRAINKIT / "crew" / "brain-dev-crew.json")


def mod(name: str) -> Any:
    return importlib.import_module(f"_brainapp_backend.core.{name}")


GatewayError = mod("gateway").GatewayError


class FakeGateway:
    """The chat API the session runner calls, in memory: a turn starts busy and ends with the scripted rows."""

    def __init__(self, app: str = "brain") -> None:
        self.app = app
        self.folder_rows, self.slot_rows, self.msgs = [], {}, {}
        self.calls, self.script = [], []
        self.ids = itertools.count(1)
        self.absent = ()          # Crew members that are not there (a slot asking for one as a member gets 409)
        self.templates = None     # the template files of ~/.kiro/agents (None: any template asked for is there)
        self.fail_send = False

    async def folders(self):
        return list(self.folder_rows)

    # KiroCrew's rules for an app (chat_folders_records.create_folder_record, chat_folders_routes'
    # api_chat_folder_update): it nests, moves and hides only folders it owns, never one holding a folder of anyone
    # else's; a person's row has no owner_app. An app is not refused a same-name sibling (it counts as the browser).
    def _folder(self, fid):
        return next((f for f in self.folder_rows if f["id"] == fid), None)

    def _own(self, f):
        if f.get("owner_app") != self.app:
            raise GatewayError(403, "this app does not own that folder", "folder_not_owned")

    def _under(self, fid, top):
        f, seen = self._folder(fid), set()
        while f is not None and f["id"] not in seen:
            if f["id"] == top:
                return True
            seen.add(f["id"])
            f = self._folder(f.get("parent_id") or "")
        return False

    async def create_folder(self, name, parent_id=None, project_dir=None):
        if parent_id:
            parent = self._folder(parent_id)
            if parent is None:
                raise GatewayError(400, "parent folder not found", "folder_parent_not_found")
            self._own(parent)
        f = {"id": f"f{next(self.ids)}", "name": name, "parent_id": parent_id or "", "owner_app": self.app,
             "project_dir": project_dir}
        self.folder_rows.append(f)
        self.calls.append(("folder", name, parent_id))
        return f

    async def move_folder(self, fid, parent_id):
        f, dest = self._folder(fid), self._folder(parent_id)
        if f is None:
            raise GatewayError(404, "not found", "folder_not_found")
        if dest is None:
            raise GatewayError(400, "parent folder not found", "folder_parent_not_found")
        if self._under(parent_id, fid):
            raise GatewayError(400, "cannot move a folder into its own descendant", "folder_cycle")
        self._own(f)
        self._own(dest)
        for g in self.folder_rows:
            if g["id"] != fid and self._under(g["id"], fid):
                self._own(g)
        f["parent_id"] = parent_id
        self.calls.append(("move_folder", fid, parent_id))

    async def hide_folder(self, fid):
        f = self._folder(fid)
        if f is not None:
            self._own(f)
            f["hidden"] = True
        self.calls.append(("hide_folder", fid))

    async def slots(self):
        return list(self.slot_rows.values())

    async def create_slot(self, name, title, folder_id, model="", memory_mode="incognito", agent="", agent_kind=""):
        if agent and agent_kind == "member" and agent in self.absent:
            raise GatewayError(409, "no such member", "agent_choice_unavailable")
        if agent and agent_kind == "template" and self.templates is not None and agent not in self.templates:
            raise GatewayError(409, "no such template", "agent_choice_unavailable")
        if name in self.slot_rows:
            raise GatewayError(409, "slot exists", "slot_exists")
        self.calls.append(("agent", agent, agent_kind))
        self.slot_rows[name] = {"key": name, "title": title, "folder_id": folder_id, "app": self.app, "running": False}
        self.msgs[name] = []
        self.calls.append(("slot", name, title, model))
        return {"key": name}

    async def set_project(self, key, project):
        self.slot_rows[key]["project"] = project
        self.calls.append(("project", key, project))

    async def trust(self, key):
        self.slot_rows[key]["trust"] = True
        self.calls.append(("trust", key))

    async def send(self, key, message, send_id):
        if self.fail_send:
            raise GatewayError(500, "boom", "send_failed")
        self.calls.append(("send", key, send_id))
        self.msgs[key].append({"role": "user", "content": message, "meta": {"sendId": send_id},
                               "ts": "2026-11-08T10:00:00Z"})
        rows = self.script.pop(0) if self.script else [{"role": "assistant", "content": "好了", "meta": {}}]
        self.slot_rows[key]["running"] = True
        self.slot_rows[key]["_pending"] = rows
        return {"ok": True}

    def finish(self, key):
        row = self.slot_rows[key]
        self.msgs[key].extend(row.pop("_pending", []))
        row["running"] = False

    async def messages(self, key, limit=120):
        """KiroCrew 0.11.2: the newest *limit* rows, never more than 500."""
        return list(self.msgs[key])[-min(limit, 500):]

    async def slot(self, key, limit=1):
        """KiroCrew 0.12.0's read of one slot: its newest *limit* rows, whether a turn runs, what is queued."""
        if key not in self.slot_rows:
            raise GatewayError(404, "no such slot", "slot_not_found")
        return {"key": key, "running": bool(self.slot_rows[key]["running"]), "queue": [],
                "messages": list(self.msgs[key])[-min(limit, 500):]}

    async def page(self, key, before=None, limit=500):
        """KiroCrew 0.11.2's paged read: at most 500 rows ending at row *before*; where the page before them ends."""
        rows = self.msgs[key]
        end = len(rows) if before is None else max(0, min(before, len(rows)))
        start = max(0, end - min(limit, 500))
        self.calls.append(("page", key, before))
        return list(rows[start:end]), (start if start > 0 else None)

    async def stop(self, key):
        self.calls.append(("stop", key))
        self.slot_rows[key]["running"] = False

    async def delete_slot(self, key):
        self.slot_rows.pop(key, None)
        self.calls.append(("delete_slot", key))

    async def close(self):
        return None


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_TERMINAL_PROMPT": "0"}


def sh(*cmd: str, cwd: Any = None, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.update(GIT_ENV)
    e.update(env or {})
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, env=e)
    if check and p.returncode != 0:
        raise AssertionError(f"{' '.join(map(str, cmd))} failed: {p.stdout} {p.stderr}")
    return p


def git_calls(monkeypatch: Any) -> list[list[str]]:
    """The argv of every git started from now on, by the app, brain-kit or the test itself (clear it after the
    test's own git)."""
    seen: list[list[str]] = []

    class Counted(subprocess.Popen):
        def __init__(self, args: Any, *a: Any, **k: Any) -> None:
            argv = [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])]
            if os.path.splitext(os.path.basename(argv[0]))[0].lower() == "git":
                seen.append(argv)
            super().__init__(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Counted)
    return seen


KEEP_HOOKS = os.environ.get("BRAIN_TEST_KEEP_HOOKS") == "1"


def no_hooks_config(path: Path) -> str:
    """Config lines for a throwaway test repo (brain-kit's tests/helpers.py does the same): no hooks (a machine-wide
    core.hooksPath such as a secret scanner costs about 0.5 s per commit; these repos hold made-up data and are deleted
    after the test) and no background maintenance. BRAIN_TEST_KEEP_HOOKS=1 keeps the hooks."""
    if KEEP_HOOKS:
        return ""
    empty = Path(path) / ".git" / "no-hooks"
    empty.mkdir(parents=True, exist_ok=True)
    return "[core]\n\thooksPath = %s\n[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n" % str(empty).replace("\\", "/")


NO_HOOKS_KEYS: list[str] = []


def no_hooks_env() -> None:
    """The same for every git the tests start, the app's own included (the bare origins, the app's clones and
    worktrees): core.hooksPath at an empty folder through GIT_CONFIG_COUNT (git's -c). A test that needs a hook drops
    these with monkeypatch (NO_HOOKS_KEYS). BRAIN_TEST_KEEP_HOOKS=1 keeps the hooks."""
    if KEEP_HOOKS or NO_HOOKS_KEYS:
        return
    empty = tempfile.mkdtemp(prefix="brain-test-no-hooks-")
    n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    pairs = [("core.hooksPath", empty), ("maintenance.auto", "false"), ("gc.auto", "0")]
    if os.name == "nt":
        # Git for Windows' system config sets core.autocrlf=true; the tests' files are LF as on macOS and Linux (what
        # a CRLF checkout does to Lean's hashes is a known limitation: INSTALL.md, BRAINKIT_REQUESTS.md)
        pairs.append(("core.autocrlf", "false"))
    for i, (k, v) in enumerate(pairs):
        os.environ["GIT_CONFIG_KEY_%d" % (n + i)] = k
        os.environ["GIT_CONFIG_VALUE_%d" % (n + i)] = v
        NO_HOOKS_KEYS.extend(["GIT_CONFIG_KEY_%d" % (n + i), "GIT_CONFIG_VALUE_%d" % (n + i)])
    os.environ["GIT_CONFIG_COUNT"] = str(n + len(pairs))
    NO_HOOKS_KEYS.append("GIT_CONFIG_COUNT")


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    sh("git", "init", "-q", "-b", "main", path)
    for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        sh("git", "-C", path, "config", k, v)
    with open(Path(path) / ".git" / "config", "a", encoding="utf-8") as f:
        f.write(no_hooks_config(path))
    return path


def commit_file(repo: Path, rel: str, text: str, msg: str = "c") -> str:
    p = Path(repo) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))      # LF as written, on Windows too (write_text would make every \n a \r\n)
    sh("git", "-C", repo, "add", "--", rel)
    sh("git", "-C", repo, "commit", "-q", "-m", msg)
    return sh("git", "-C", repo, "rev-parse", "HEAD").stdout.strip()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def rmtree(path: Any) -> None:
    """shutil.rmtree that also removes read-only files: git writes its objects read-only, and Windows refuses to
    delete a read-only file (WinError 5) where POSIX only asks for a writable folder."""
    import shutil
    import stat

    def writable_again(fn: Any, p: str, _exc: Any) -> None:
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=writable_again)
    else:
        shutil.rmtree(path, onerror=writable_again)


def dir_link(target: Path, link: Path) -> None:
    """A link to the folder *target* at *link*: a symlink; on Windows without the symlink privilege (WinError 1314) a
    directory junction, the link any user can make there (the app refuses both on the way to a path)."""
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def symlinks_ok(tmp: Path) -> bool:
    """Whether this process can make a symlink (on Windows it needs the privilege or Developer Mode)."""
    try:
        os.symlink(str(tmp), str(tmp / "symlink-probe"), target_is_directory=True)
    except OSError:
        return False
    os.unlink(str(tmp / "symlink-probe"))
    return True


def fake_program(path: Path, sh_script: str, py_source: str) -> Path:
    """A fake program for the app or brain-kit to start; returns the path to start it by. Elsewhere *path*, the
    /bin/sh script *sh_script*. On Windows (no /bin/sh) ``<path>.exe`` running the Python *py_source* (its
    arguments are ``sys.argv[1:]``): pip's console-script launcher (distlib's t64.exe, a shebang line naming this
    Python, a zip holding __main__.py). An .exe because a program on PATH is found there only as one, and a .cmd
    would pass its arguments through cmd.exe, which eats ``^`` and ``&`` and expands ``%NAME%``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.write_text(sh_script, encoding="utf-8")
        path.chmod(0o755)
        return path
    import io
    import platform
    import zipfile
    from pip._vendor import distlib
    launcher = Path(distlib.__file__).parent / ("t64-arm.exe" if platform.machine().upper() == "ARM64" else "t64.exe")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("__main__.py", py_source)
    exe = path.with_name(path.name + ".exe")
    exe.write_bytes(launcher.read_bytes() + b'#!"' + sys.executable.encode("utf-8") + b'"\r\n' + buf.getvalue())
    return exe


def git_shim(path: Path, log: Path | None, real: str, fail_sh: str = "", fail_py: str = "") -> Path:
    """A git (fake_program) that appends its arguments to *log* (one line per call, space-separated, as
    ``echo "$*"``) and then runs *real*. It exits 128 instead when the /bin/sh line *fail_sh* (``if ...; then ...;
    exit 128; fi``) does so, on Windows when the Python statement *fail_py* does (``args`` are its arguments, so
    ``$1`` is ``args[0]``; it may use os)."""
    sh_lines = ["#!/bin/sh"]
    py_lines = ["import os, subprocess, sys", "args = sys.argv[1:]"]
    if log is not None:
        sh_lines.append("echo \"$*\" >> '%s'" % log)
        py_lines.append("with open(%r, 'a', encoding='utf-8') as f:\n    f.write(' '.join(args) + '\\n')" % str(log))
    if fail_sh:
        sh_lines.append(fail_sh)
    if fail_py:
        py_lines.append(fail_py)
    sh_lines.append("exec '%s' \"$@\"" % real)
    py_lines.append("sys.exit(subprocess.call([%r, *args]))" % real)
    return fake_program(path, "\n".join(sh_lines) + "\n", "\n".join(py_lines) + "\n")


# a lean.json check that passes: python3 is not a program on a Windows machine with python.org's Python (or it is the
# Microsoft Store's alias), and Lean runs a check through the shell (cmd.exe there)
PASS_CHECK = ('"%s" -c pass' % sys.executable) if os.name == "nt" else "python3 -c pass"
