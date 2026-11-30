"""Native Windows primitives used by local work and the team runner."""

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from backend.core import bk, filelock, process, secure
from backend.core.team import setup, signerproc

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows only")


def test_windows_file_lock_excludes_a_second_handle(tmp_path):
    path = tmp_path / "runner.lock"
    with open(path, "a+b") as first, open(path, "a+b") as second:
        assert filelock.try_lock(first)
        assert not filelock.try_lock(second)
        filelock.unlock(first)
        assert filelock.try_lock(second)
        filelock.unlock(second)


def test_team_setup_lock_reports_busy_across_handles(tmp_path):
    root = tmp_path / "team"
    with setup.Lock(root):
        assert setup.busy(root)
        with pytest.raises(setup.Busy):
            setup.Lock(root)
    assert not setup.busy(root)


def test_private_files_use_windows_acl(tmp_path):
    path = tmp_path / "token"
    path.write_text("secret\n", encoding="utf-8")
    assert not secure.is_private(path)
    secure.make_private(path)
    assert secure.is_private(path)
    assert secure.read_private(path) == "secret"


def test_setup_secret_writer_applies_windows_acl(tmp_path):
    path = tmp_path / "bridge-token"
    assert setup.write_file(path, "secret\n")
    assert secure.is_private(path)
    assert not setup.write_file(path, "secret\n")


def test_brainkit_token_reader_uses_windows_acl(tmp_path, monkeypatch):
    token = tmp_path / "gitlab-token"
    token.write_text("secret\n", encoding="utf-8")

    class BrainError(Exception):
        pass

    rest = SimpleNamespace(BrainError=BrainError, DEFAULT_TOKEN_FILE=str(token))
    bk._install_windows_token_reader(rest)
    with pytest.raises(BrainError):
        rest.read_token()
    secure.make_private(token)
    assert rest.read_token() == "secret"
    monkeypatch.setenv("SPECIAL_TOKEN", "from-env")
    assert rest.read_token("SPECIAL_TOKEN") == "from-env"


def test_runner_config_carries_a_windows_hook_path(tmp_path):
    paths = setup.Paths.default(tmp_path / "brain-kit", root=tmp_path / "root", work=tmp_path / "work",
                                agent_spec=tmp_path / "brain-run.json")
    ctx = SimpleNamespace(paths=paths, state={"push": {"clone_url": "ssh://git/repo", "mode": "ssh",
                                                        "git_name": "bot", "git_email": "bot@example"}},
                          remember=lambda _value: None)
    doc = setup.runnerd_doc(ctx)
    assert doc["hook_path"] and os.path.dirname(setup.GIT_BIN) in doc["hook_path"]


def test_signer_process_is_rediscovered_and_stopped(tmp_path):
    script = tmp_path / "signer" / "brain_signer.py"
    script.parent.mkdir()
    script.write_text("import time; time.sleep(30)\n", encoding="utf-8")
    cfg = tmp_path / "signer.json"
    cfg.write_text("{}", encoding="utf-8")
    child = subprocess.Popen([sys.executable, str(script), "--config", str(cfg), "loop"],
                             **process.group_kwargs())
    (tmp_path / signerproc.PID_FILE).write_text(
        '{"pid": %d, "config": %s}' % (child.pid, __import__("json").dumps(str(cfg))), encoding="utf-8")
    try:
        assert signerproc.running(cfg) == child.pid
        assert signerproc.stop(cfg)
        child.wait(timeout=15)
        assert signerproc.running(cfg) is None
    finally:
        if child.poll() is None:
            child.kill()


def test_process_command_line_and_timeout_group_are_available():
    assert "python" in process.command_line(os.getpid()).lower()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **process.group_kwargs())
    try:
        assert process.command_line(child.pid)
        process.kill_group(child)
        child.wait(timeout=15)
    finally:
        if child.poll() is None:
            child.kill()
