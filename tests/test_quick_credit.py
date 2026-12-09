"""用量与快捷任务 (feature/quick-credit): a one-line Fast task started from the app without opening a local session,
the base branch it starts from (an important one only once confirmed), and the credits / turns / tool calls of Brain's
sessions added up for the 用量 page."""

from pathlib import Path

import pytest

from appkit import mod, sh
from brainfix import FakeGateway, install_brain_dev, make_project, make_service, needs_brainkit, run
from http_fakes import AppRoute, FakeWeb, call

pytestmark = needs_brainkit
intake = mod("intake")
AppError = mod("httpkit").AppError
GITLAB = {"gitlab": {"base": "https://gitlab.example.com", "project": "grp/pay"}}


def project(tmp_path):
    repo = make_project(tmp_path, origin=True, kit=GITLAB)
    sh("git", "-C", repo, "checkout", "-qb", "dev")
    (repo / "dev.txt").write_text("dev only\n", encoding="utf-8")
    sh("git", "-C", repo, "add", "-A")
    sh("git", "-C", repo, "commit", "-qm", "dev")
    sh("git", "-C", repo, "push", "-q", "origin", "dev")
    sh("git", "-C", repo, "branch", "-q", "release/1.0", "main")
    sh("git", "-C", repo, "checkout", "-q", "main")
    sh("git", "-C", repo, "fetch", "-q", "origin")
    return repo


def service(tmp_path, home, repo):
    install_brain_dev(home)
    gw = FakeGateway()
    gw.templates = {"brain-dev-crew"}
    return make_service(tmp_path / "alice", [repo], gw=gw), gw


def started(svc, fn):
    async def go():
        await svc.start()
        try:
            return await fn()
        finally:
            await svc.stop()
    return run(go())


def rev(path, ref="HEAD"):
    return sh("git", "-C", path, "rev-parse", ref).stdout.strip()


def built_on(wt, repo, ref):
    """The worktree starts from *ref* (brain start adds its own commit on top)."""
    return sh("git", "-C", wt, "merge-base", "--is-ancestor", rev(repo, ref), "HEAD", check=False).returncode == 0


def test_quick_options_lists_local_and_origin_branches_and_marks_the_important_ones(tmp_path, home):
    repo = project(tmp_path)
    svc, _gw = service(tmp_path, home, repo)
    got = started(svc, lambda: svc.quick_options("r1"))
    names = {b["name"]: b["important"] for b in got["branches"]}
    assert got["default_branch"] == "main"
    assert names["main"] is True and names["release/1.0"] is True and names["dev"] is False, names
    assert "HEAD" not in names


@pytest.mark.xfail(strict=True, reason="brain start always branches from origin/<default_branch> (brainkit/cli.py "
                   "_brain_base): a non-default base branch needs the brain-kit interface in BRAINKIT_REQUESTS.md")
def test_a_quick_task_from_a_plain_branch_opens_no_session_and_starts_from_that_branch(tmp_path, home):
    repo = project(tmp_path)
    svc, gw = service(tmp_path, home, repo)
    out = started(svc, lambda: svc.quick_start({"repo": "r1", "title": "  订单列表  加 CSV 导出 ", "base_branch": "dev"}))
    assert out["ok"] and out["quick"] is True and out["key"], out
    assert out.get("slot") is None and not gw.msgs, "a quick task opens no local developer session"
    assert built_on(out["worktree"], repo, "origin/dev")
    assert (Path(out["worktree"]) / "dev.txt").is_file()
    assert (tmp_path / "alice").exists()


def test_an_important_branch_needs_confirming_and_an_empty_title_is_refused(tmp_path, home):
    repo = project(tmp_path)
    svc, _gw = service(tmp_path, home, repo)

    async def go():
        errs = {}
        for name, body in (("main", {"repo": "r1", "title": "x", "base_branch": "main"}),
                           ("release", {"repo": "r1", "title": "x", "base_branch": "release/1.0"}),
                           ("empty", {"repo": "r1", "title": "   ", "base_branch": "dev"})):
            with pytest.raises(AppError) as e:
                await svc.quick_start(body)
            errs[name] = e.value.code
        ok = await svc.quick_start({"repo": "r1", "title": "x", "base_branch": "main", "confirm_important": True})
        return errs, ok

    errs, ok = started(svc, go)
    assert errs == {"main": "important_branch_confirmation", "release": "important_branch_confirmation",
                    "empty": "invalid_quick_task"}
    assert ok["ok"] and built_on(ok["worktree"], repo, "origin/main"), ok
    assert not (Path(ok["worktree"]) / "dev.txt").exists()


def test_a_missing_or_malformed_base_branch_is_refused(tmp_path, home):
    repo = project(tmp_path)
    svc, _gw = service(tmp_path, home, repo)

    async def go():
        got = []
        for b in ("no-such-branch", "a..b", "-x", "x@{1}"):
            with pytest.raises(AppError) as e:
                await svc.quick_start({"repo": "r1", "title": "x", "base_branch": b})
            got.append(e.value.code)
        return got

    assert started(svc, go) == ["invalid_intake"] * 4


def test_without_a_base_branch_the_default_branch_is_used(tmp_path, home):
    repo = project(tmp_path)
    svc, _gw = service(tmp_path, home, repo)
    out = started(svc, lambda: svc.intake_start({"repo": "r1", "slug": "plain", "title": "普通", "docs": [],
                                                 "fast": True, "open_session": False}))
    assert out["ok"] and built_on(out["worktree"], repo, "origin/main"), out
    assert not (Path(out["worktree"]) / "dev.txt").exists()


def test_usage_adds_up_the_sessions_and_finds_their_repo(tmp_path, home):
    repo = project(tmp_path)
    svc, gw = service(tmp_path, home, repo)

    async def go():
        empty = await svc.usage_view()
        out = await svc.intake_start({"repo": "r1", "slug": "coupon", "title": "订单优惠码", "docs": [], "fast": True,
                                      "open_session": True, "trust": True})
        return empty, out, await svc.usage_view()

    empty, out, got = started(svc, go)
    assert empty["totals"]["sessions"] == 0 and empty["sessions"] == [] and empty["token_detail"] == "unavailable"
    assert out["slot"], out
    (row,) = got["sessions"]
    assert got["totals"]["sessions"] == 1
    assert (row["slot"], row["repo"], row["repo_name"], row["key"]) == (out["slot"], "r1", "pay", "r1-" + out["key"]), row
    assert row["input_tokens"] is None and row["output_tokens"] is None


def test_the_routes_are_guarded_and_check_the_repo_id(tmp_path, home):
    repo = project(tmp_path)
    svc, _gw = service(tmp_path, home, repo)

    async def go():
        routes = mod("handlers").build_routes(svc, AppRoute, web=FakeWeb(), is_owner=lambda _r: True)
        opts = await call(routes, "GET", "/quick/options?repo=r1")
        bad = await call(routes, "GET", "/quick/options?repo=../x")
        usage = await call(routes, "GET", "/usage")
        quick = await call(routes, "POST", "/quick/start", json_body={"repo": "r1", "title": "x", "base_branch": "dev"})
        return opts, bad, usage, quick

    opts, bad, usage, quick = started(svc, go)
    assert opts.status == 200 and opts.body["default_branch"] == "main"
    assert bad.status >= 400
    assert usage.status == 200 and "totals" in usage.body
    assert quick.status == 200 and quick.body["ok"] and quick.body["quick"] is True, quick.body
