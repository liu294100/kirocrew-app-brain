"""AI-DLC Lean's install.sh without bash, for brain-kit's ``lean.install`` on native Windows (brain_win.py).

install.sh is bash around one Python program (its ``kit_step``, a here-document) and Lean's own ``aidlc_lean.py
init``. This runs that same Python program, read out of the checkout's install.sh (executed, never copied), with the
Python running brain-kit, and does the shell's own steps in Python, only for an install.sh whose hash it knows
(KNOWN_INSTALL_SH: a Lean update may change those steps, and is refused until checked), in the same
order: check everything first and change nothing when a file cannot be written, ``git init`` a folder that is not a
repository, copy the hooks, the steering file and the skills, keep the pstack notice when pack files are there, then
``aidlc_lean.py init``. Only what brain-kit asks of it: ``install(repo, lean_src)`` with no options (``brain install``
passes none); any option is refused rather than half done.

Loaded by file under a private name (brain_win.py): it imports nothing of the app and nothing of brain-kit; the
caller gives it brain-kit's lean module for its BrainError.
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Callable

KIT_STEP = re.compile(r"^kit_step\(\) \{\npython3 -I - .*?<<'PY'\n(?P<code>.*?)\nPY\n\}", re.M | re.S)
OLD_SKILLS = ("aidlc-lean-spec", "aidlc-lean-build")
# the app's git (constants.GIT_BIN takes the same override); brain-kit itself runs the git on PATH
GIT = os.environ.get("BRAIN_APP_GIT") or "git"
# sha256 of the install.sh versions whose shell steps install() redoes (LF line ends): AI-DLC Lean as brain-kit 432fe84
# vendors it. Another install.sh may do other steps, so it is refused rather than half done; add its hash once
# install() has been checked against it (tests/test_leaninstall.py compares the files with bash install.sh's).
KNOWN_INSTALL_SH = frozenset({"b047a940d3f19bea9792f89800c9cc8ddfef934c67faeb1c80b4a3650658d31a"})


class LeanInstallError(RuntimeError):
    """install() refused or stopped (the default *error*; brain_win.py gives brain-kit's BrainError)."""


def kit_step_code(install_sh: str) -> str:
    """The Python of install.sh's kit_step, as install.sh runs it; ValueError when this install.sh has none."""
    m = KIT_STEP.search(install_sh)
    if not m:
        raise ValueError("install.sh has no kit_step this installer knows")
    return m.group("code") + "\n"


def _run(cmd: list[str], cwd: str, input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, input=input_text, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False)


def install(repo: str, lean_src: str, extra: tuple = (), *, python: str = sys.executable,
            error: Callable[[str], Exception] = LeanInstallError) -> subprocess.CompletedProcess:
    """install.sh <repo>, the steps above. -> what it printed (as brain-kit's run returns it); raises *error* with
    install.sh's words when it stops."""
    script = os.path.join(lean_src, "install.sh")
    cmd = ["install.sh(python)", repo] + list(extra)
    out: list[str] = []

    def fail(why: str, part_way: bool) -> Exception:
        tail = ("\ninstall.sh: stopped part way (see the error above); some kit files may already be the new ones. "
                "Fix the problem and run this installer again (re-running it is safe).") if part_way else ""
        return error("command failed (1): %s\n%s%s" % (" ".join(cmd), why.strip(), tail))

    if extra:
        raise error("AI-DLC Lean's install options (%s) are not supported on native Windows yet: this installer takes "
                    "no options" % " ".join(extra))
    if not os.path.isfile(script):
        raise error("not an AI-DLC Lean checkout (no install.sh): %s" % lean_src)
    if not os.path.isdir(repo):
        raise fail("install.sh: not a directory: %s" % repo, False)
    with open(script, "rb") as f:
        source = f.read().replace(b"\r\n", b"\n")
    if hashlib.sha256(source).hexdigest() not in KNOWN_INSTALL_SH:
        raise error("%s is not a version this app can run without bash (sha256 %s); use the AI-DLC Lean that the "
                    "pinned brain-kit vendors" % (script, hashlib.sha256(source).hexdigest()))
    try:
        code = kit_step_code(source.decode("utf-8"))
    except ValueError as exc:
        raise fail("install.sh: %s" % exc, False) from None
    here = os.path.realpath(lean_src)
    target = os.path.realpath(repo)
    cfg = os.path.join(target, "aidlc-docs", "lean.json")
    if os.path.isfile(os.path.join(target, "aidlc", "lean.json")) and not os.path.isfile(cfg):
        raise fail("install.sh: aidlc/lean.json is an AI-DLC Lean v0.1 config, and this version reads "
                   "aidlc-docs/lean.json.\n  Installing now would drop its mode, checks and protected_paths, so "
                   "nothing was changed.\n  Move it yourself, check the paths in it, commit, and re-run this "
                   "installer.", False)
    is_git = _run([GIT, "rev-parse", "--show-toplevel"], target).returncode == 0

    def kit_step(mode: str, part_way: bool) -> None:
        p = _run([python, "-I", "-", mode, here, "0", "1" if is_git else "0", "0"], target, code)
        out.append(p.stdout or "")
        if p.returncode != 0:
            raise fail(p.stderr or p.stdout or "kit_step %s failed" % mode, part_way)

    kit_step("check", False)
    try:
        if not is_git:
            out.append("note: %s is not a git repo; running git init\n" % repo)
            p = _run([GIT, "init", "-q"], target)
            if p.returncode != 0:
                raise fail(p.stderr or p.stdout, True)
        for d in ("hooks", "steering", "skills", "aidlc-lean"):
            os.makedirs(os.path.join(target, ".kiro", d), exist_ok=True)
        kit_step("apply", True)
        kiro = os.path.join(here, "kit", ".kiro")
        for src in sorted(glob.glob(os.path.join(kiro, "hooks", "aidlc-lean-*.json"))):
            shutil.copy(src, os.path.join(target, ".kiro", "hooks"))
        shutil.copy(os.path.join(kiro, "steering", "aidlc-lean.md"), os.path.join(target, ".kiro", "steering"))
        for src in sorted(glob.glob(os.path.join(kiro, "skills", "aidlc-lean-*"))):
            dst = os.path.join(target, ".kiro", "skills", os.path.basename(src))
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst)
        for old in OLD_SKILLS:
            dst = os.path.join(target, ".kiro", "skills", old)
            if os.path.exists(dst) and not os.path.exists(os.path.join(kiro, "skills", old)):
                shutil.rmtree(dst)
                out.append("Removed .kiro/skills/%s/ (a v0.1 skill; aidlc-lean-inception and aidlc-lean-construction "
                           "replace it).\n" % old)
        pack = glob.glob(os.path.join(target, ".kiro", "skills", "pstack-*")) + glob.glob(
            os.path.join(target, ".kiro", "steering", "aidlc-lean-pstack.md"))
        if pack:
            shutil.copy(os.path.join(here, "kit-pstack", "LICENSE-pstack"),
                        os.path.join(target, ".kiro", "aidlc-lean", "LICENSE-pstack"))
            out.append("Kept the pstack MIT notice (.kiro/aidlc-lean/LICENSE-pstack) because pstack pack files are "
                       "installed. Re-run with --with-pstack to update the pack.\n")
        p = _run([python, os.path.join(".kiro", "aidlc-lean", "aidlc_lean.py"), "init"], target)
        out.append(p.stdout or "")
        if p.returncode != 0:
            raise fail(p.stderr or p.stdout, True)
    except OSError as exc:
        raise fail("install.sh: %s" % exc, True) from None
    return subprocess.CompletedProcess(cmd, 0, "".join(out), "")


def installer(lean: Any) -> Callable[..., subprocess.CompletedProcess]:
    """brain-kit's ``lean.install(repo, lean_src, extra=())``, done by install() with brain-kit's BrainError."""
    def lean_install(repo, lean_src, extra=()):
        return install(repo, lean_src, tuple(extra), error=lean.BrainError)
    return lean_install
