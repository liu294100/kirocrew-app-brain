"""leaninstall.py: AI-DLC Lean's install.sh without bash (brain_win.py puts it in place of brain-kit's lean.install on
Windows). Against the Lean vendored in the brain-kit checkout; where bash is there too, its files are install.sh's."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from appkit import BRAINKIT
from backend.core import leaninstall

LEAN = BRAINKIT / "vendor" / "aidlc-lean"
needs_lean = pytest.mark.skipif(not (LEAN / "install.sh").is_file(), reason="brain-kit checkout with Lean not found")


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def tree(root: Path) -> dict:
    """{relative path: bytes} of what an install writes and a team commits (.kiro/, aidlc-docs/lean.json, .gitignore)."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and (rel.startswith(".kiro/") or rel in ("aidlc-docs/lean.json", ".gitignore")) \
                and "__pycache__" not in rel:
            out[rel] = p.read_bytes().replace(b"\r\n", b"\n")
    return out


@needs_lean
def test_lean_installs_without_bash(tmp_path):
    repo = git_repo(tmp_path / "repo")
    p = leaninstall.install(str(repo), str(LEAN))
    assert p.returncode == 0
    assert (repo / ".kiro" / "aidlc-lean" / "aidlc_lean.py").is_file()
    assert (repo / "aidlc-docs" / "lean.json").is_file()
    assert list((repo / ".kiro" / "hooks").glob("aidlc-lean-*.json"))
    assert (repo / ".kiro" / "steering" / "aidlc-lean.md").is_file()
    assert (repo / ".kiro" / "aidlc-lean" / "kit-templates.sha256").is_file()
    again = leaninstall.install(str(repo), str(LEAN))         # re-running it is safe, as install.sh's is
    assert again.returncode == 0 and tree(repo)


@needs_lean
@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash") or not shutil.which("python3"),
                    reason="needs bash and python3 to run install.sh itself")
def test_lean_installed_without_bash_is_what_install_sh_writes(tmp_path):
    a, b = git_repo(tmp_path / "a"), git_repo(tmp_path / "b")
    subprocess.run(["bash", str(LEAN / "install.sh"), str(a)], check=True, capture_output=True)
    leaninstall.install(str(b), str(LEAN))
    assert tree(a) == tree(b)


@needs_lean
def test_an_install_sh_it_does_not_know_is_refused(tmp_path):
    lean = tmp_path / "lean"
    shutil.copytree(LEAN, lean)
    with open(lean / "install.sh", "a", encoding="utf-8") as f:
        f.write("echo changed\n")
    repo = git_repo(tmp_path / "repo")
    with pytest.raises(leaninstall.LeanInstallError, match="not a version this app can run without bash"):
        leaninstall.install(str(repo), str(lean))
    assert not (repo / ".kiro").exists()


@needs_lean
def test_crlf_checkout_of_install_sh_is_the_same_version(tmp_path):
    lean = tmp_path / "lean"
    shutil.copytree(LEAN, lean)
    raw = (lean / "install.sh").read_bytes().replace(b"\r\n", b"\n")
    (lean / "install.sh").write_bytes(raw.replace(b"\n", b"\r\n"))
    repo = git_repo(tmp_path / "repo")
    assert leaninstall.install(str(repo), str(lean)).returncode == 0


def test_options_are_refused(tmp_path):
    with pytest.raises(leaninstall.LeanInstallError, match="no options"):
        leaninstall.install(str(tmp_path), str(tmp_path), ["--regulated"])


@needs_lean
def test_v01_config_is_left_for_a_person(tmp_path):
    repo = git_repo(tmp_path / "repo")
    (repo / "aidlc").mkdir()
    (repo / "aidlc" / "lean.json").write_text("{}", encoding="utf-8")
    with pytest.raises(leaninstall.LeanInstallError, match="v0.1 config"):
        leaninstall.install(str(repo), str(LEAN))
    assert not (repo / ".kiro").exists()
