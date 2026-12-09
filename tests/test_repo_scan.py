"""A repo's scan finds what changed without starting git when git's refs and worktrees stayed the same: every page's
first step is a scan, and its three git calls per repo were most of /status (a real brain-kit project here)."""

import pytest

from appkit import commit_file, git_shim, mod
from brainfix import brain, make_project, make_service, needs_brainkit, sh, start_in_worktree

pytestmark = needs_brainkit


def logged_git(tmp_path, monkeypatch):
    log = tmp_path / "git-calls"
    shim = git_shim(tmp_path / "gitbin" / "git", log, mod("repo").GIT_BIN)
    monkeypatch.setattr(mod("repo"), "GIT_BIN", str(shim))
    return lambda: len(log.read_text().splitlines()) if log.exists() else 0


def keys(repo):
    return {f["key"]: f for f in repo.scan(ttl=0)}


def test_a_scan_that_finds_nothing_new_starts_no_git_and_sees_each_change_at_once(tmp_path, home, monkeypatch):
    repo_dir = make_project(tmp_path, origin=True)
    brain(repo_dir, "claim", "--title", "只认领")
    sh("git", "-C", repo_dir, "push", "-q", "origin", "claim/PAY-1")
    svc = make_service(tmp_path, [repo_dir])
    svc.reload_sync()
    repo = svc.repos["r1"]
    gits = logged_git(tmp_path, monkeypatch)
    assert set(keys(repo)) == {"PAY-1"}
    n = gits()
    assert set(keys(repo)) == {"PAY-1"} and gits() == n               # nothing new: no git at all
    assert repo.has_origin() and repo.has_origin() and gits() == n + 1
    assert repo.reflected() == set() and repo.reflected() == set() and gits() == n + 2
    sh("git", "-C", repo_dir, "branch", "-q", "brain/PAY-1-reflect-1")
    assert repo.reflected() == {"PAY-1"}                               # a reflect branch: seen at once
    n = gits()
    main = sh("git", "-C", repo_dir, "rev-parse", "origin/main").stdout.strip()
    assert repo.main_sha() == main and gits() == n                     # from the refs the scan listed

    wt = start_in_worktree(repo_dir, home / "workplace" / "brain-app" / "pay" / "refund", "refund", "退款")
    got = keys(repo)                                                   # a new branch and its worktree
    assert got["PAY-2"]["worktree"] == str(wt) and got["PAY-2"]["where"] == "worktree"
    sh("git", "-C", repo_dir, "branch", "-q", "claim/PAY-1-old", "claim/PAY-1")
    sh("git", "-C", repo_dir, "pack-refs", "--all")                   # refs packed: the loose files are gone
    assert set(keys(repo)) == {"PAY-1", "PAY-2"}
    sh("git", "-C", repo_dir, "branch", "-q", "-D", "claim/PAY-1")
    sh("git", "-C", repo_dir, "push", "-q", "origin", "--delete", "claim/PAY-1")
    sh("git", "-C", repo_dir, "fetch", "-q", "--prune", "origin")
    assert set(keys(repo)) == {"PAY-2"}                                # a packed ref deleted
    commit_file(repo_dir, "runs/PAY-9/run.json", '{"key": "PAY-9", "intent": "261108-pay-9-x"}', "merged run")
    sh("git", "-C", repo_dir, "push", "-q", "origin", "main")
    assert keys(repo)["PAY-9"]["merged"] is True                       # origin's main moved
    assert repo.main_sha() == sh("git", "-C", repo_dir, "rev-parse", "origin/main").stdout.strip() != main
    sh("git", "-C", repo_dir, "remote", "remove", "origin")
    assert not repo.has_origin()                                       # the remote is gone

    monkeypatch.setattr(mod("repo"), "PLACES_TTL_S", 0.0)
    n = gits()
    keys(repo)
    assert gits() > n                                                  # asked again after PLACES_TTL_S anyway


def failing_once(tmp_path, monkeypatch):
    """git as the app starts it, where ``fail("ls-tree")`` makes the next ``git -C <repo> ls-tree …`` fail (exit 128),
    the way a call that times out under load does."""
    flags = tmp_path / "fail-next"
    flags.mkdir()
    shim = git_shim(tmp_path / "failbin" / "git", None, mod("repo").GIT_BIN,
                    fail_sh='if [ -f "%s/$3" ]; then rm -f "%s/$3"; exit 128; fi' % (flags, flags),
                    fail_py="f = os.path.join(%r, args[2] if len(args) > 2 else '')\nif os.path.isfile(f):\n"
                            "    os.remove(f)\n    sys.exit(128)"
                    % str(flags))
    monkeypatch.setattr(mod("repo"), "GIT_BIN", str(shim))
    return lambda verb: (flags / verb).write_text("1")


def test_a_git_read_that_failed_is_not_kept_and_is_asked_again_next_time(tmp_path, home, monkeypatch):
    """A git call that failed said "nothing there", and that was kept: merged requirements stayed hidden until main
    moved again, every requirement for 30 s, the remote for 5 min. Only what git answered (exit 0) is kept."""
    repo_dir = make_project(tmp_path, origin=True)
    svc = make_service(tmp_path, [repo_dir])
    svc.reload_sync()
    repo = svc.repos["r1"]
    assert set(keys(repo)) == set() and repo.has_origin() and repo.reflected() == set()
    fail = failing_once(tmp_path, monkeypatch)

    commit_file(repo_dir, "runs/PAY-9/run.json", '{"key": "PAY-9", "intent": "261108-pay-9-x"}', "merged run")
    sh("git", "-C", repo_dir, "push", "-q", "origin", "main")
    fail("for-each-ref")
    keys(repo)
    assert set(keys(repo)) == {"PAY-9"}                                # the refs: listed again

    commit_file(repo_dir, "runs/PAY-10/run.json", '{"key": "PAY-10", "intent": "261108-pay-10-x"}', "merged run")
    sh("git", "-C", repo_dir, "push", "-q", "origin", "main")
    fail("ls-tree")
    keys(repo)
    assert set(keys(repo)) == {"PAY-9", "PAY-10"}                      # main's runs/: listed again

    sh("git", "-C", repo_dir, "config", "brain.note", "the repo's config changed")
    fail("remote")
    repo.has_origin()
    assert repo.has_origin() is True                                   # the remote: asked again

    sh("git", "-C", repo_dir, "branch", "-q", "brain/PAY-9-reflect-1")
    fail("for-each-ref")
    repo.reflected()
    assert repo.reflected() == {"PAY-9"}                               # the reflect branches: listed again


def test_a_reftable_repo_sees_a_worktree_leave_its_run_branch_at_once(tmp_path, home, monkeypatch):
    """With reftable (git 3's default) a linked worktree's HEAD is in that worktree's own reftable, not in its HEAD
    file: a worktree that left its run branch was still where the run is for 30 s."""
    monkeypatch.setenv("GIT_DEFAULT_REF_FORMAT", "reftable")
    repo_dir = make_project(tmp_path)
    monkeypatch.delenv("GIT_DEFAULT_REF_FORMAT")
    if sh("git", "-C", repo_dir, "rev-parse", "--show-ref-format", check=False).stdout.strip() != "reftable":
        pytest.skip("this git has no reftable")
    svc = make_service(tmp_path, [repo_dir])
    svc.reload_sync()
    repo = svc.repos["r1"]
    wt = start_in_worktree(repo_dir, home / "workplace" / "brain-app" / "pay" / "refund", "refund", "退款")
    run_branch = sh("git", "-C", wt, "branch", "--show-current").stdout.strip()
    assert keys(repo)["PAY-1"]["where"] == "worktree"
    sh("git", "-C", wt, "checkout", "-q", "--detach")
    assert keys(repo)["PAY-1"]["where"] == "branch"
    sh("git", "-C", wt, "checkout", "-q", run_branch)
    assert keys(repo)["PAY-1"]["where"] == "worktree"
