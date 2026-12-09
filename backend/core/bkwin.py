"""brain-kit's ``common.run`` on native Windows, without changing brain-kit's files.

``common.run(cmd, input_text=...)`` runs ``subprocess.run(..., input=input_text, text=True)``. In text mode Python writes
stdin through a TextIOWrapper, which on Windows turns every ``\\n`` into ``\\r\\n``: ``git mktree`` then names the claim's
file ``claim.json\\r`` (claims._commit), and every claim reads back as missing ("PAY-1 has no claim"). Its output is
also read in the locale's encoding (GBK, cp1252), where git writes UTF-8.

run() here is the same call with stdin written as UTF-8 bytes as given, and stdout/stderr read as UTF-8 (undecodable
bytes replaced) with ``\\r\\n`` read as ``\\n``, as text mode does. apply() puts it in place of ``common.run`` before the
rest of brain-kit is imported, so every ``from .common import run`` takes it: bk.load (the app's process) and
brain_win.py (a ``brain`` subprocess). BRAINKIT_REQUESTS asks for this upstream; this goes once brain-kit has it.
Standard library only (brain_win.py loads it by file path). Nothing changes off Windows.
"""
from __future__ import annotations

import os
import posixpath
import subprocess
from typing import Any


def _text(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace").replace("\r\n", "\n")


def make_run(error: type) -> Any:
    def run(cmd, cwd=None, check=True, input_text=None, env=None):
        """Run a command; return CompletedProcess with text output."""
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env,
                           input=None if input_text is None else input_text.encode("utf-8"))
        out = subprocess.CompletedProcess(p.args, p.returncode, _text(p.stdout), _text(p.stderr))
        if check and out.returncode != 0:
            raise error("command failed (%d): %s\n%s" % (out.returncode, " ".join(cmd),
                                                         (out.stderr or out.stdout).strip()))
        return out
    return run


def apply(common: Any, runrec: Any = None) -> None:
    """*common* (brain-kit's brainkit.common) with run() above, and *runrec*.path joined with ``/``, on Windows only.

    runrec.path is ``os.path.join(runs_dir, key, "run.json")``: ``runs\\PAY-1\\run.json`` on Windows, which brain-kit
    gives to git (``git show <sha>:<path>``, ``cat-file -e``) and GitLab's files API, where no such path is, so the
    bridge rejects every hand-over ("run.json missing at …") and a runner's start finds no run.json. Every caller reads
    it as ``runrec.path``, so setting the module's attribute is enough; the same path also opens the file on disk,
    where Windows takes ``/``."""
    if os.name != "nt":
        return
    if not getattr(common.run, "_brain_app_windows", False):
        run = make_run(common.BrainError)
        run._brain_app_windows = True       # type: ignore[attr-defined]
        common.run = run
    if runrec is not None and not getattr(runrec.path, "_brain_app_windows", False):
        def path(runs_dir: str, key: str) -> str:
            return posixpath.join(str(runs_dir).replace("\\", "/"), key, "run.json")
        path._brain_app_windows = True      # type: ignore[attr-defined]
        runrec.path = path
