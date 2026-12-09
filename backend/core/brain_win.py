"""brain-kit's ``bin/brain`` on native Windows, as the app runs it (intake.brain_cmd):
  python -I brain_win.py <brain-kit checkout> <brain's arguments...>
It runs brain-kit's own CLI unchanged in this process, with these Windows differences and nothing else:
- ``brainkit.common.run`` is bkwin's: stdin as UTF-8 bytes (text mode wrote ``\\r\\n``, and ``git mktree`` named the
  claim's file ``claim.json\\r``), output read as UTF-8.
- ``brainkit.lean.install`` is leaninstall.install: Lean's install.sh needs bash and python3, which a Windows machine
  usually lacks (or where bash is WSL's, which cannot use Windows paths). brain-kit reads it as ``lean.install`` at
  the call, so ``brain install`` and ``brain install --upgrade`` take it. BRAINKIT_REQUESTS asks for a Python-only
  Lean install upstream; this goes once brain-kit has one.
- A stop brain-kit's cleanup sees. On POSIX the app's time limit sends SIGINT, and brain-kit's KeyboardInterrupt /
  BaseException handlers give back a claim and remove a half-made worktree. Windows has no SIGINT for a process
  group, and its CTRL_BREAK_EVENT ends a Python child at once and reaches only a group on the sender's console. So
  the app creates the file $BRAIN_APP_STOP_FILE names (process.interrupt_group): a thread here sees it, ends what
  brain started (each process of its tree, as killpg ends them on POSIX) and raises KeyboardInterrupt in
  brain's main thread, where brain-kit's cleanup runs. A CTRL_BREAK_EVENT does the same.
Run with -I: nothing of the app is imported by name (leaninstall is loaded from its file under a private name), and
brain-kit is imported from the checkout given, as bin/brain imports it.
"""
from __future__ import annotations

import _thread
import importlib.util
import os
import runpy
import signal
import sys
import threading
import time

STOP_ENV = "BRAIN_APP_STOP_FILE"
POLL_S = 0.2
_stopping = threading.Lock()


_win32 = None


def _win32_mod():
    """The app's win32.py, by its file (nothing of the app on sys.path)."""
    global _win32
    if _win32 is None:
        _win32 = _load("_brain_app_win32", os.path.join(os.path.dirname(os.path.abspath(__file__)), "win32.py"))
    return _win32


def stop(raise_here: bool = False) -> None:
    """End what brain started, then KeyboardInterrupt in its main thread (once). The processes are those of this
    moment (win32.descendants: never one whose dead parent's pid this one reuses, as taskkill /T would; never
    conhost.exe, the host of this process's own console when it has one, which brain did not start and whose end
    would leave this process without it); the interrupt is made pending before they end, so the main thread, waiting
    on one of them, gets it inside brain-kit's try as soon as the wait returns. What brain-kit's cleanup starts after
    this is left alone."""
    if not _stopping.acquire(blocking=False):
        return
    w = _win32_mod()
    pids = w.descendants(os.getpid(), skip=("conhost.exe",))
    if not raise_here:
        _thread.interrupt_main()
    for pid in pids:
        w.terminate(pid)
    if raise_here:
        raise KeyboardInterrupt


def _watch(path: str) -> None:
    while not os.path.exists(path):
        time.sleep(POLL_S)
    stop()


def _load(name: str, path: str):
    """A module of the app by its file, under a private name (nothing of the app on sys.path)."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: brain_win.py <brain-kit checkout> [brain arguments]", file=sys.stderr)
        sys.exit(2)
    kit = os.path.realpath(sys.argv[1])
    brain = os.path.join(kit, "bin", "brain")
    sys.argv = [brain] + sys.argv[2:]
    sys.path.insert(0, kit)
    stop_file = os.environ.pop(STOP_ENV, "")      # brain's own children do not watch it
    if stop_file:
        threading.Thread(target=_watch, args=(stop_file,), daemon=True).start()
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: stop(raise_here=True))
    here = os.path.dirname(os.path.abspath(__file__))
    import brainkit.common as common  # noqa: E402 - first, so every later `from .common import run` takes bkwin's
    bkwin = _load("_brain_app_bkwin", os.path.join(here, "bkwin.py"))
    bkwin.apply(common)               # before runrec, which imports run from common
    import brainkit.runrec as runrec  # noqa: E402
    bkwin.apply(common, runrec)
    import brainkit.lean as lean  # noqa: E402 - the checkout above, the module brain-kit's CLI then uses
    lean.install = _load("_brain_app_leaninstall", os.path.join(here, "leaninstall.py")).installer(lean)
    runpy.run_path(brain, run_name="__main__")


if __name__ == "__main__":
    main()
