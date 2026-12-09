"""Native Windows primitives used by local work and the team runner."""

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from appkit import BRAINKIT, CREW_SRC, mod
from backend.core import filelock, process, secure, tokens
from backend.core.team import setup, signerproc
from brainfix import needs_brainkit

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
    secure.make_private(path)
    assert secure.is_private(path)
    assert secure.read_private(path) == "secret"


def test_setup_secret_writer_applies_windows_acl(tmp_path):
    path = tmp_path / "bridge-token"
    assert setup.write_file(path, "secret\n")
    assert secure.is_private(path)
    assert not setup.write_file(path, "secret\n")


def test_windows_token_reader_keeps_file_env_semantics(tmp_path, monkeypatch):
    token = tmp_path / "gitlab-token"
    token.write_text("secret\n", encoding="utf-8")
    secure.make_private(token)

    class BrainError(Exception):
        pass

    class Rest:
        DEFAULT_TOKEN_FILE = "unused"

        @staticmethod
        def read_token(env_name, file_env, default_file):
            return "posix"

    Rest.BrainError = BrainError

    monkeypatch.setenv("CUSTOM_TOKEN_FILE", str(token))
    assert tokens.read(Rest, "SPECIAL_TOKEN", file_env="CUSTOM_TOKEN_FILE") == "secret"
    monkeypatch.setenv("SPECIAL_TOKEN", "from-env")
    assert tokens.read(Rest, "SPECIAL_TOKEN", file_env="CUSTOM_TOKEN_FILE") == "from-env"


def test_runner_config_carries_a_windows_hook_path(tmp_path):
    paths = setup.Paths.default(tmp_path / "brain-kit", root=tmp_path / "root", work=tmp_path / "work",
                                agent_spec=tmp_path / "brain-run.json")
    ctx = SimpleNamespace(paths=paths, state={"push": {"clone_url": "ssh://git/repo", "mode": "ssh",
                                                        "git_name": "bot", "git_email": "bot@example"}},
                          remember=lambda _value: None)
    doc = setup.runnerd_doc(ctx)
    assert doc["hook_path"] and os.path.dirname(setup.GIT_BIN) in doc["hook_path"]


def test_windows_runner_hook_commands_use_windows_quoting():
    command = "'/Program Files/Python/python.exe' -I '/Program Files/brain kit/runner hook.py' --runner 'C:/Brain Config/runnerd.json' preToolUse"
    got = setup.windows_hook_command(command)
    assert "'" not in got
    assert '"/Program Files/Python/python.exe"' in got
    assert '"/Program Files/brain kit/runner hook.py"' in got
    assert '"C:/Brain Config/runnerd.json"' in got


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


ECHO = "import json, sys; print(json.dumps(sys.argv[1:]))\n"
ODD = [r"C:\Program Files (x86)\Brain\bridge.json", r"C:\it's $HOME & (more); `x`", "grp/repo", "--mr", "7"]


def _echo_script(tmp_path):
    folder = tmp_path / "app (x86) & co"
    folder.mkdir()
    script = folder / "echo args.py"
    script.write_text(ECHO, encoding="utf-8")
    return str(script)


def test_agent_shell_commands_run_in_powershell_with_spaces_parentheses_and_quotes(tmp_path):
    """The command a patrol or staging message gives the session, as PowerShell (the shell tool of a KAS session on
    Windows) runs it: every argument arrives as written, nothing expanded."""
    line = process.shell_join([sys.executable, "-I", _echo_script(tmp_path)] + ODD)
    assert line.startswith("& ")
    p = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", line],
                       capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == ODD


def test_hook_commands_run_in_cmd_with_spaces_and_parentheses(tmp_path):
    """A spec hook's command as KiroCrew runs it on Windows (%ComSpec% /c "<command>", as shell=True does)."""
    args = [r"C:\Program Files (x86)\Brain\runnerd.json", "a&b", "(c)", "PreToolUse"]
    line = process.cmd_join([sys.executable, "-I", _echo_script(tmp_path)] + args)
    p = subprocess.run(line, shell=True, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == args


def test_windows_command_lines_refuse_what_no_quoting_makes_safe():
    for bad in ('C:\\x" & whoami & ".py', "a\nb", "C:\\a b\\"):
        with pytest.raises(ValueError):
            process.shell_join(("python", bad))
    for bad in ("%USERPROFILE%", "!x!", 'a"b'):
        with pytest.raises(ValueError):
            process.cmd_join(("python", bad))
    assert process.shell_join(("python", "--title", "$(whoami)")) == "& python --title '$(whoami)'"


def test_runner_hook_path_holds_only_the_git_and_ssh_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "planted") + os.pathsep + os.environ.get("PATH", ""))
    got = setup.windows_hook_path().split(os.pathsep)
    assert str(tmp_path / "planted") not in got
    assert os.path.dirname(setup.GIT_BIN) in got and len(got) <= 2
    assert any(os.path.isfile(os.path.join(d, "ssh-keygen.exe")) for d in got)


def test_brain_subprocesses_get_the_acl_checked_token(tmp_path):
    token = tmp_path / "gitlab-token"
    token.write_text("secret\n", encoding="utf-8")
    secure.make_private(token)
    env = {"BRAIN_GITLAB_TOKEN_FILE": str(token)}
    assert tokens.brain_env(env)["GITLAB_TOKEN"] == "secret"
    assert tokens.brain_env(dict(env, GITLAB_TOKEN="mine"))["GITLAB_TOKEN"] == "mine"
    assert "GITLAB_TOKEN" not in tokens.brain_env({"BRAIN_GITLAB_TOKEN_FILE": str(tmp_path / "none")})
    open_file = tmp_path / "open-token"
    open_file.write_text("secret\n", encoding="utf-8")
    subprocess.run(["icacls.exe", str(open_file), "/grant", "*S-1-1-0:R"], capture_output=True, check=True)
    assert "GITLAB_TOKEN" not in tokens.brain_env({"BRAIN_GITLAB_TOKEN_FILE": str(open_file)})


@needs_brainkit
def test_crew_hooks_brain_kit_writes_with_python3_are_flagged_and_fixed_on_windows():
    """brain-kit's brain-dev-crew.json starts Lean's hooks with python3: on Windows the check fails them (KiroCrew lets
    a tool call through when a spec hook cannot start), and the fix starts them with the app's Python."""
    b = mod("bk")
    assert b.load(str(BRAINKIT))["ok"]
    try:
        cc, cli = mod("crewcheck"), b.m("cli")
        spec = json.loads(CREW_SRC.read_text(encoding="utf-8"))
        assert cli.missing_lean_hooks(spec) == []
        assert [ev for _, ev in cc.windows_unstartable(cli, spec)] == ["SessionStart", "UserPromptSubmit", "PreToolUse"]
        fixed = cc.windows_lean_commands(cli, spec)
        assert cli.missing_lean_hooks(fixed) == [] and cc.windows_unstartable(cli, fixed) == []
        cmds = [c for cs in cli.agent_hook_commands(fixed).values() for c in cs if cli.CREW_HOOK in c]
        assert cmds and all(c.startswith(process.cmd_join([cc.PYTHON_BIN]) + " " + cli.CREW_HOOK) for c in cmds)
    finally:
        b.unload()


def test_a_hand_over_still_running_after_a_restart_keeps_the_lock_however_young(tmp_path):
    handover = mod("handover")
    lock = tmp_path / "handoff" / "r1-PAY-1.lock"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "handoff"])
    try:
        lock.parent.mkdir()
        handover.note_holder(lock, child.pid)
        assert handover.live_holder(lock)
        with pytest.raises(handover.Busy):
            with handover.guard(lock):
                pass
        assert handover.stop_stale(lock) is None, "younger than TIMEOUT_S: left running"
    finally:
        child.kill()
        child.wait(timeout=15)
    assert not handover.live_holder(lock)
    with handover.guard(lock):
        pass


FAKE_BRAIN = '''import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import brainkit.lean as lean
ready, done = sys.argv[1], sys.argv[2]
open(ready, "w").write(lean.install.__name__)
try:
    # as brain-kit waits on git: the event reaches the whole group, the child ends, then the handler runs
    subprocess.run([sys.executable, "-c", "import time; time.sleep(60)"])
except KeyboardInterrupt:
    open(done, "w").write("cleaned up")
    sys.exit(130)
'''


def write_fake_brainkit(kit):
    """The two brain-kit modules brain_win.py imports before bin/brain runs (bkwin.apply)."""
    (kit / "brainkit" / "common.py").write_text("class BrainError(Exception):\n    pass\ndef run(*a, **k):\n    pass\n",
                                                encoding="utf-8")
    (kit / "brainkit" / "runrec.py").write_text("def path(runs_dir, key):\n    pass\n", encoding="utf-8")


def test_brain_on_windows_takes_ctrl_break_as_ctrl_c_and_lean_installs_without_bash(tmp_path):
    """brain_win.py: brain-kit's KeyboardInterrupt cleanup runs at the app's time limit, and lean.install is the
    app's."""
    kit = tmp_path / "kit"
    (kit / "bin").mkdir(parents=True)
    (kit / "brainkit").mkdir()
    (kit / "brainkit" / "__init__.py").write_text("", encoding="utf-8")
    write_fake_brainkit(kit)
    (kit / "brainkit" / "lean.py").write_text("class BrainError(Exception):\n    pass\ndef install(*a):\n    pass\n",
                                              encoding="utf-8")
    (kit / "bin" / "brain").write_text(FAKE_BRAIN, encoding="utf-8")
    ready, done = tmp_path / "ready", tmp_path / "done"
    launcher = os.path.join(os.path.dirname(process.__file__), "brain_win.py")
    child = subprocess.Popen([sys.executable, "-I", launcher, str(kit), str(ready), str(done)],
                             **process.group_kwargs())
    try:
        for _ in range(200):
            if ready.exists() and ready.read_text():
                break
            __import__("time").sleep(0.05)
        assert ready.read_text() == "lean_install"
        process.interrupt_group(child)
        assert child.wait(timeout=15) == 130
        assert done.read_text() == "cleaned up"
    finally:
        if child.poll() is None:
            process.kill_group(child)


def test_brain_on_windows_stops_on_its_stop_file_with_brain_kits_cleanup_and_no_child_left(tmp_path):
    """The app's time limit for brain (family.run_brain): the stop file, which needs no shared console. brain's child
    (git, ssh in brain-kit) is ended, brain-kit's KeyboardInterrupt cleanup runs, and the child is gone."""
    kit = tmp_path / "kit"
    (kit / "bin").mkdir(parents=True)
    (kit / "brainkit").mkdir()
    (kit / "brainkit" / "__init__.py").write_text("", encoding="utf-8")
    write_fake_brainkit(kit)
    (kit / "brainkit" / "lean.py").write_text("class BrainError(Exception):\n    pass\ndef install(*a):\n    pass\n",
                                              encoding="utf-8")
    (kit / "bin" / "brain").write_text(FAKE_BRAIN_CHILD, encoding="utf-8")
    ready, done, stop_file = tmp_path / "ready", tmp_path / "done", tmp_path / "stop"
    launcher = os.path.join(os.path.dirname(process.__file__), "brain_win.py")
    env = dict(os.environ, **{process.STOP_FILE_ENV: str(stop_file)})
    # its own console, which this process does not share (as a gateway without one): CTRL_BREAK_EVENT could not reach it
    flags = process.group_kwargs()["creationflags"] | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    child = subprocess.Popen([sys.executable, "-I", launcher, str(kit), str(ready), str(done)], env=env,
                             creationflags=flags)
    try:
        for _ in range(200):
            if ready.exists() and ready.read_text().strip():
                break
            time.sleep(0.05)
        grandchild = int(ready.read_text())
        process.interrupt_group(child, str(stop_file))
        assert child.wait(timeout=15) == 130
        assert done.read_text() == "cleaned up"
        assert not process.start_identity(grandchild)          # brain's child did not outlive it
    finally:
        if child.poll() is None:
            process.kill_group(child)


FAKE_BRAIN_CHILD = '''import os, subprocess, sys
ready, done = sys.argv[1], sys.argv[2]
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(ready, "w").write(str(p.pid))
try:
    p.wait()
except KeyboardInterrupt:
    open(done, "w").write("cleaned up")
    sys.exit(130)
'''


def test_bkwin_writes_stdin_as_given_so_a_claim_names_claim_json(tmp_path):
    """brain-kit's claims._commit hands `git mktree` a line through common.run; text mode wrote \\r\\n there, and the
    claim's file was `claim.json\\r`."""
    from backend.core import bkwin

    class BrainError(Exception):
        pass
    run = bkwin.make_run(BrainError)
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    blob = run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input_text='{"k": "退款"}\n').stdout.strip()
    tree = run(["git", "-C", str(repo), "mktree"], input_text="100644 blob %s\tclaim.json\n" % blob).stdout.strip()
    assert run(["git", "-C", str(repo), "ls-tree", "--name-only", tree]).stdout == "claim.json\n"
    assert run(["git", "-C", str(repo), "cat-file", "-p", blob]).stdout == '{"k": "退款"}\n'
    with pytest.raises(BrainError, match="command failed"):
        run(["git", "-C", str(repo), "cat-file", "-p", "nope"])


def test_bkwin_joins_run_json_paths_with_slashes():
    from backend.core import bkwin
    common = SimpleNamespace(run=lambda *a, **k: None, BrainError=Exception)
    runrec = SimpleNamespace(path=lambda runs_dir, key: os.path.join(runs_dir, key, "run.json"))
    bkwin.apply(common, runrec)
    assert runrec.path("runs", "PAY-1") == "runs/PAY-1/run.json"
    assert runrec.path("ops\\runs", "PAY-1") == "ops/runs/PAY-1/run.json" and runrec.path("", "PAY-1") == "PAY-1/run.json"
    assert getattr(common.run, "_brain_app_windows", False)


def test_a_tree_kill_spares_a_process_whose_dead_parents_pid_was_reused(monkeypatch):
    """taskkill /T goes by the parent pid alone: a process started before the target, whose parent pid the target
    now reuses (KiroCrew's gateway after its launcher exited), was killed with the target's tree. kill_tree takes
    only processes started after their parent."""
    from backend.core import win32
    older = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(0.5)
    target = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; "
                               "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"])
    try:
        time.sleep(1.5)
        real = [(pid, ppid, exe) for pid, ppid, exe in win32.processes()]
        # the older process as Windows would list it once its parent's pid went to the target
        monkeypatch.setattr(win32, "processes", lambda: real + [(older.pid, target.pid, "python.exe")]
                            if all(pid != older.pid for pid, _, _ in real) else
                            [(pid, target.pid if pid == older.pid else ppid, exe) for pid, ppid, exe in real])
        tree = win32.descendants(target.pid)
        assert older.pid not in tree and len(tree) >= 1             # the target's own child is in it
        win32.kill_tree(target.pid)
        assert target.wait(timeout=10) is not None
        assert older.poll() is None and all(not process.start_identity(p) for p in tree)
    finally:
        for p in (older, target):
            if p.poll() is None:
                p.kill()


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


def test_python_bin_is_never_a_store_alias_and_prefers_py_3(monkeypatch, tmp_path):
    constants = mod("constants")
    alias = tmp_path / "Microsoft" / "WindowsApps" / "python.exe"
    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"")
    assert constants.windows_store_alias(str(alias)) and not constants.windows_store_alias(sys.executable)
    monkeypatch.setattr(constants, "_py_launcher", lambda: "")
    monkeypatch.setattr(constants._shutil, "which", lambda name, *a, **k: str(alias) if name == "python" else None)
    assert str(alias) not in constants._windows_python() and constants._windows_python()[0] == sys.executable
    monkeypatch.setattr(constants, "_py_launcher", lambda: sys.executable)
    assert constants._windows_python()[0] == sys.executable


def test_py_launcher_names_a_real_interpreter_when_there_is_one():
    got = mod("constants")._py_launcher()
    assert got == "" or (os.path.isfile(got) and not mod("constants").windows_store_alias(got))


def test_the_agent_fix_refuses_while_the_apps_python_is_a_store_alias(monkeypatch, tmp_path):
    crewcheck = mod("crewcheck")
    monkeypatch.setattr(crewcheck, "PYTHON_BIN", str(tmp_path / "WindowsApps" / "python.exe"))
    with pytest.raises(RuntimeError, match="Microsoft Store"):
        crewcheck.fix_agent()


def test_an_inherit_only_entry_for_others_does_not_make_a_folder_shared(tmp_path):
    folder = tmp_path / "private"
    folder.mkdir()
    secure.make_private(folder, directory=True)
    assert secure.is_private(folder)
    # Users may read what is made inside later, but not the folder itself
    subprocess.run(["icacls.exe", str(folder), "/grant", "*S-1-5-32-545:(OI)(CI)(IO)R"], capture_output=True,
                   check=True)
    assert secure.is_private(folder)
    subprocess.run(["icacls.exe", str(folder), "/grant", "*S-1-5-32-545:R"], capture_output=True, check=True)
    assert not secure.is_private(folder)


def test_an_unchanged_secret_file_is_not_given_its_acl_again(tmp_path, monkeypatch):
    path = tmp_path / "bridge-token"
    assert setup.write_file(path, "secret\n")
    calls = []
    monkeypatch.setattr(secure, "make_private", lambda *a, **k: calls.append(a))
    assert not setup.write_file(path, "secret\n") and calls == []
