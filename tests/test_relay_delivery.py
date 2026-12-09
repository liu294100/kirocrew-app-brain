"""状态中转's 全队交付 (team/relay.py Deliveries), offline: alice's and bob's real brain-kit requirements (brain start, Lean's
records, brain handoff, merges) pushed to a bare origin that a fake GitLab serves (relayfix.RepoGitLab), read with the
bridge's token as the team server reads them: from GitLab only.

Every requirement open, or merged or closed within 14 days, is one row in 交付总览's words: its stage, what it waits on
and who takes that step, its MR with the CI at its head, and whether the staging VERSION holds its merge; a fast run's
from its MR, as a teammate's app says it. A merge older than that, and a closed claim, are not rows. A small requirement merged into its big one's branch is said as 交付总览
says it, and an MR merged into any other branch is never merged or deployed. A claim branch whose claim.json is not an
object is left out and said. A branch's records are read once per head, an MR's notes once per change, a pipeline
until it is over, a deploy's merge base once; a project GitLab does not answer keeps its last read."""

import hashlib
import json
import os
import subprocess
import time

import pytest

from appkit import BRAINKIT, mod, sh
from brainfix import brain, filled_notes, make_project, needs_brainkit, person, request_requirements, start_in_worktree
from issuefix import started_from_issue
from relayfix import BASE, RepoGitLab
from relayfix import iso as relayfix_iso
from teamfix import BOT_ENV

pytestmark = needs_brainkit
P = "shop/pay"
KIT = {"gitlab": {"base": BASE, "project": P}, "bridge_user": "brain-bridge"}
ROLES = {"product": ["carol", "erin"], "builder": ["bob"]}
DAY = 86400


def publish(path):
    """Every claim and run branch of the checkout, to origin."""
    sh("git", "-C", path, "push", "-q", "origin", "refs/heads/claim/*:refs/heads/claim/*", "refs/heads/ai/*:refs/heads/ai/*")


def intent_of(wt, key):
    return json.loads((wt / "runs" / key / "run.json").read_text(encoding="utf-8"))["intent"]


def commit(path, files, msg, bot=False):
    for rel, text in files.items():
        p = path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False), encoding="utf-8")
    sh("git", "-C", path, "add", "-A")
    sh("git", "-C", path, "commit", "-qm", msg, env=BOT_ENV if bot else None)
    return sh("git", "-C", path, "rev-parse", "HEAD").stdout.strip()


def unowned_claim(repo, key, title):
    """A claim filed for others (brain split's, owner null), pushed: brain-kit's claim_doc in a commit of its own, as
    brain-kit's claims write one."""
    doc = mod("bk").m("claims").claim_doc(key, None, title, {"filed_by": "alice"})
    path = repo.parent / ("claim-%s.json" % key)
    path.write_text(json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    blob = sh("git", "-C", repo, "hash-object", "-w", path).stdout.strip()
    tree = subprocess.run(["git", "-C", str(repo), "mktree"], input=("100644 blob %s\tclaim.json\n" % blob).encode(),
                          capture_output=True, check=True).stdout.decode().strip()     # bytes: no \r\n on Windows
    c = sh("git", "-C", repo, "commit-tree", tree, "-m", "file %s by alice (unclaimed)" % key).stdout.strip()
    sh("git", "-C", repo, "push", "-q", "origin", "%s:refs/heads/claim/%s" % (c, key))


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """shop/pay on GitLab, made once for the module (each test reads it with a new Deliveries): PAY-1 alice asks for
    her requirements' approval; PAY-2 alice handed over, the runner parked it on a question to product (carol), its
    pipeline running; PAY-3 and PAY-4 merged 2 and 1 days ago, the staging VERSION at PAY-3's merge; PAY-5 merged 30
    days ago; PAY-6 filed for anyone; PAY-7 bob just started."""
    bk = mod("bk")
    tmp_path = tmp_path_factory.mktemp("relay")
    home = tmp_path / "home"
    (home / ".kiro" / "agents").mkdir(parents=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(home))
        for k in ("BRAIN_USER", "GITLAB_TOKEN", "BRAIN_GITLAB_TOKEN_FILE", "BRAIN_INTAKE_DIR", "BRAINKIT_HOME"):
            mp.delenv(k, raising=False)
        # Git for Windows' system config has core.autocrlf=true: the requirements.md written here (\r\n on Windows) is
        # committed with \n, so the sha256 `lean request` took of the file on disk is not the committed one and the
        # request reads as stale. These repos keep what is written, as on macOS and Linux (git's -c, every git here).
        n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
        mp.setenv("GIT_CONFIG_KEY_%d" % n, "core.autocrlf")
        mp.setenv("GIT_CONFIG_VALUE_%d" % n, "false")
        mp.setenv("GIT_CONFIG_COUNT", str(n + 1))
        assert bk.load(str(BRAINKIT))["ok"]
        try:
            yield made(tmp_path, home)
        finally:
            bk.unload()


@pytest.fixture
def world(shared):
    """The module's world, read with a Deliveries of the test's own."""
    bk = mod("bk")
    gl = shared["gl"]
    yield dict(shared, deployed=dict(shared["deployed"]),
               d=mod("team.relay").Deliveries(bk.m("rest").GitLab(BASE, "bridge-tok", gl), BASE, lambda p: shared["kit"]))
    gl.down.clear()
    gl.pipes[(P, 5)][0]["status"] = "running"


def made(tmp_path, home):
    bk = mod("bk")
    repo = make_project(tmp_path, origin=True, kit=KIT)
    bare = tmp_path / "pay-origin.git"
    sh("git", "-C", repo, "push", "-q", "origin", "main")
    gl = RepoGitLab()
    gl.project(P, 7, bare)
    places = home / "workplace" / "brain-app" / "pay"
    now = time.time()

    wt1 = start_in_worktree(repo, places / "refund", "refund", "退款")
    request_requirements(wt1, intent_of(wt1, "PAY-1"))
    commit(wt1, {}, "requirements asked for")

    wt2 = start_in_worktree(repo, places / "notify", "notify", "退款通知")
    state = wt2 / "aidlc-docs" / intent_of(wt2, "PAY-2") / "aidlc-state.md"
    state.write_text(filled_notes(state.read_text(encoding="utf-8"), "Status: Construction step 2 of 4"), encoding="utf-8")
    commit(wt2, {}, "notes")
    brain(wt2, "handoff", "--no-push")
    park = {"schema": 1, "status": "waiting", "kind": "clarify", "ask": "product", "question": "短信要不要带金额？",
            "options": [{"id": "A", "text": "要"}, {"id": "B", "text": "不要"}], "recommend": "A"}
    parked = commit(wt2, {"runs/PAY-2/park.json": park}, "park", bot=True)

    merges = {}
    for key, slug, title in (("PAY-3", "receipt", "收据"), ("PAY-4", "invoice", "发票"), ("PAY-5", "old", "旧的")):
        wt = start_in_worktree(repo, places / slug, slug, title)
        commit(wt, {"src/%s.py" % slug: "x = 1\n"}, slug)
        sh("git", "-C", repo, "merge", "-q", "--no-ff", "-m", "merge " + key, "ai/alice/%s-%s" % (key, slug))
        merges[key] = sh("git", "-C", repo, "rev-parse", "HEAD").stdout.strip()
    publish(repo)
    sh("git", "-C", repo, "push", "-q", "origin", "main")
    unowned_claim(repo, "PAY-6", "对账单导出")
    bob = person(tmp_path, bare, "bob")
    brain(bob, "start", "report", "--title", "报表")
    sh("git", "-C", bob, "push", "-q", "origin", "refs/heads/claim/PAY-7", "refs/heads/ai/bob/PAY-7-report")

    gl.mr(P, 5, "ai/alice/PAY-2-notify", labels=["ai-running"], updated=now - 3600)
    raw_park = (wt2 / "runs" / "PAY-2" / "park.json").read_bytes()
    gl.note(P, 5, "brain-bridge", bk.m("bridge.decisions").question_text(
        "D-1", "RUN-PAY-2-1", park, ["carol"], "clarify", parked, hashlib.sha256(raw_park).hexdigest()))
    gl.pipeline(P, 5, "running")
    for iid, key, slug, ago in ((8, "PAY-3", "receipt", 2), (9, "PAY-4", "invoice", 1), (4, "PAY-5", "old", 30)):
        branch = "ai/alice/%s-%s" % (key, slug)
        gl.mr(P, iid, branch, state="merged", updated=now - ago * DAY, sha=gl.head(P, branch),
              merge_commit_sha=merges[key])
        gl.pipeline(P, iid, "success")
    return {"gl": gl, "kit": bk.m("config").load(str(repo)), "now": now, "bob": bob, "merges": merges,
            "deployed": {P: merges["PAY-3"]}}


def build(world):
    """(rows, notes) of shop/pay as the team server reads it now."""
    got = world["d"].read(P, deployed=world["deployed"].get(P) or "", roles=ROLES)
    return got.rows, got.notes


@pytest.fixture
def scratch(world):
    """The module's world, the branches and MRs a test adds to it gone again after it."""
    gl = world["gl"]
    bare = gl.repos[P]["bare"]
    refs = set(sh("git", "-C", bare, "for-each-ref", "--format=%(refname)").stdout.split())
    mrs = {k: dict(m) for k, m in gl.mrs.items()}
    yield world
    for ref in set(sh("git", "-C", bare, "for-each-ref", "--format=%(refname)").stdout.split()) - refs:
        sh("git", "-C", bare, "update-ref", "-d", ref)
    for k in set(gl.mrs) - set(mrs):
        del gl.mrs[k]
    gl.mrs.update(mrs)


def orphan(bare, branch, files, msg="x"):
    """A branch of its own in GitLab's bare repo holding *files* (path -> text), as brain-kit's claims are. Stdin goes
    as UTF-8 bytes: text mode writes \\r\\n on Windows, and mktree would name each file with a trailing \\r."""
    lines = "".join("100644 blob %s\t%s\n" % (subprocess.run(["git", "-C", str(bare), "hash-object", "-w", "--stdin"],
                                                              input=text.encode("utf-8"), capture_output=True,
                                                              check=True).stdout.decode().strip(), name)
                    for name, text in files.items())
    tree = subprocess.run(["git", "-C", str(bare), "mktree"], input=lines.encode("utf-8"), capture_output=True,
                          check=True).stdout.decode().strip()
    c = sh("git", "-C", bare, "commit-tree", tree, "-m", msg).stdout.strip()
    sh("git", "-C", bare, "update-ref", "refs/heads/" + branch, c)
    return c


def by_key(rows):
    return {r["key"]: r for r in rows}


def test_every_open_or_lately_merged_requirement_is_a_row_in_the_overviews_words(world):
    rows, notes = build(world)
    assert notes == []
    got = by_key(rows)
    assert list(got) == ["PAY-1", "PAY-2", "PAY-3", "PAY-4", "PAY-6", "PAY-7"]      # PAY-5 merged 30 days ago
    mr = lambda iid, state, ci: {"iid": iid, "url": "%s/%s/-/merge_requests/%d" % (BASE, P, iid), "state": state, "ci": ci}  # noqa: E731
    one = got["PAY-1"]
    assert {k: one[k] for k in ("project", "title", "owner", "stage", "state", "branch", "mr", "deployed")} == {
        "project": P, "title": "退款", "owner": "alice", "stage": "需求", "state": "local",
        "branch": "ai/alice/PAY-1-refund", "mr": None, "deployed": None}
    assert {k: one["waits"][k] for k in ("who", "do", "text", "on")} == {
        "who": "people", "do": "approve", "text": "等 alice 批准需求：读完再在会话里自己打那一行", "on": ["alice"]}
    two = got["PAY-2"]
    assert (two["stage"], two["state"], two["mr"], two["deployed"]) == ("交给运行机", "parked", mr(5, "opened", "running"), None)
    assert {k: two["waits"][k] for k in ("who", "do", "text", "on")} == {
        "who": "product", "do": "answer", "text": "等产品在 MR 上回答 D-1（澄清）", "on": ["carol"]}
    for key, iid, deployed, ago in (("PAY-3", 8, True, 2), ("PAY-4", 9, False, 1)):
        r = got[key]
        merged_at = r["updated_at"]
        assert abs(merged_at - (world["now"] - ago * DAY)) < 2
        assert (r["stage"], r["state"], r["owner"], r["mr"], r["deployed"]) == ("已合并", "merged", "alice", mr(iid, "merged", "success"), deployed)
        end = time.strftime("%m-%d", time.localtime(merged_at + 14 * DAY))
        assert (r["waits"]["who"], r["waits"]["do"], r["waits"]["text"], r["waits"]["on"]) == (
            "nobody", "watch", "已合并，在观察合并后的 14 天（到 %s）" % end, [])
    free = got["PAY-6"]       # filed for anyone, not started: claimed and in 需求, as 交付总览 says it (a split's is 待认领)
    assert (free["title"], free["owner"], free["stage"], free["state"], free["branch"]) == ("对账单导出", None, "需求", "claimed", None)
    assert (free["waits"]["do"], free["waits"]["text"], free["waits"]["on"]) == ("start", "待认领：谁开工就归谁", [])
    bob = got["PAY-7"]
    assert (bob["owner"], bob["stage"], bob["state"], bob["waits"]["text"], bob["waits"]["on"]) == (
        "bob", "需求", "local", "bob 在自己的机器上做", [])
    snapshot = mod("snapshot")
    assert all(snapshot._value(snapshot.DELIVERY, r, "row") == r for r in rows)


def test_a_branchs_records_are_read_once_per_head_and_a_running_pipeline_until_it_is_over(world):
    gl = world["gl"]
    build(world)
    first = len(gl.calls)
    assert gl.asked("raw") and gl.asked("tree") and gl.asked("notes") and gl.asked("merge_base")
    again, _ = build(world)
    for what in ("raw", "tree", "commits", "notes", "merge_base"):
        assert gl.asked(what, since=first) == [], what
    assert len(gl.asked("pipelines", since=first)) == 1               # PAY-2's, still running; the merged ones are over
    # bob pushes a commit: only his new head is read
    sh("git", "-C", world["bob"], "commit", "-q", "--allow-empty", "-m", "progress")
    sh("git", "-C", world["bob"], "push", "-q", "origin", "HEAD")
    head = sh("git", "-C", world["bob"], "rev-parse", "HEAD").stdout.strip()
    second = len(gl.calls)
    third, _ = build(world)
    trees = gl.asked("tree", since=second)
    assert trees and {c[2]["ref"] for c in trees} == {head}
    assert gl.asked("raw", since=second) == []          # the same files as before: their blobs are not read again
    assert by_key(third)["PAY-7"]["updated_at"] >= by_key(again)["PAY-7"]["updated_at"]
    # the pipeline is over: read once more, then kept
    gl.pipes[(P, 5)][0]["status"] = "success"
    fourth = len(gl.calls)
    rows, _ = build(world)
    assert by_key(rows)["PAY-2"]["mr"]["ci"] == "success" and len(gl.asked("pipelines", since=fourth)) == 1
    fifth = len(gl.calls)
    build(world)
    assert gl.asked("pipelines", since=fifth) == []
    # a new note moves the MR: its notes are read again
    gl.note(P, 5, "carol", "answer D-1 A")
    sixth = len(gl.calls)
    build(world)
    assert len(gl.asked("notes", since=sixth)) == 1


def test_a_merge_older_than_14_days_is_no_row_however_lately_its_mr_moved(world):
    gl = world["gl"]
    old = gl.mrs[(P, 4)]
    was = old["updated_at"]
    old["updated_at"] = gl.mrs[(P, 5)]["updated_at"]          # someone commented on PAY-5's merged MR today
    try:
        rows, _ = build(world)
    finally:
        old["updated_at"] = was
    assert any(c[2].get("state") == "merged" for c in gl.asked("mrs")) and "PAY-5" not in by_key(rows)


def test_a_project_gitlab_does_not_answer_is_said_and_its_last_read_kept(world):
    rows, _ = build(world)
    world["gl"].down.add(P)
    with pytest.raises(mod("bk").m("rest").HttpError, match="502"):
        build(world)
    assert world["d"].last[P].rows == rows
    world["gl"].down.clear()
    back, notes = build(world)
    assert notes == [] and back == rows


def test_without_a_staging_version_nothing_is_said_deployed(world):
    world["deployed"] = {}
    rows, _ = build(world)
    assert {r["key"]: r["deployed"] for r in rows if r["state"] == "merged"} == {"PAY-3": None, "PAY-4": None}


def test_a_claim_json_that_is_not_an_object_leaves_its_branch_out_and_says_so(scratch):
    orphan(scratch["gl"].repos[P]["bare"], "claim/PAY-9", {"claim.json": '"not an object"\n'})
    orphan(scratch["gl"].repos[P]["bare"], "claim/PAY-10", {"claim.json": "[1, 2]\n"})
    rows, notes = build(scratch)
    assert list(by_key(rows)) == ["PAY-1", "PAY-2", "PAY-3", "PAY-4", "PAY-6", "PAY-7"]
    assert notes == ["claim/PAY-9 上的 claim.json 读不出一个 JSON 对象：跳过了这个分支",
                     "claim/PAY-10 上的 claim.json 读不出一个 JSON 对象：跳过了这个分支"]


def test_a_hand_over_whose_mr_was_closed_says_so_as_the_overview_does_and_waits_on_nobody(scratch):
    gl = scratch["gl"]
    gl.mrs[(P, 5)].update(state="closed", closed_at=gl.mrs[(P, 5)]["updated_at"])    # people closed it, the branch stays
    two = by_key(build(scratch)[0])["PAY-2"]
    assert (two["stage"], two["state"], two["mr"]["state"]) == ("已关闭", "closed", "closed")
    assert {k: two["waits"][k] for k in ("who", "do", "text", "on")} == {"who": "nobody", "do": "none", "text": "MR 已关闭",
                                                                         "on": []}
    # closed 20 days ago: GitLab's list of the last 14 days has it no more, the branch still asks for its MR
    old = mod("team.relay").epoch(gl.mrs[(P, 5)]["updated_at"]) - 20 * DAY
    gl.mrs[(P, 5)].update(updated_at=relayfix_iso(old), closed_at=relayfix_iso(old))
    assert "PAY-2" not in by_key(build(scratch)[0])


def test_a_small_requirement_merged_into_its_big_ones_branch_is_said_as_the_overview_says_it(scratch):
    """PAY-8, unit api of alice's big PAY-1 (brain split's claim, bob took it), merged through its MR into PAY-1's
    branch: 已合进大需求, never deployed; PAY-1 waits for no more small ones."""
    gl, bare = scratch["gl"], scratch["gl"].repos[P]["bare"]
    big = "ai/alice/PAY-1-refund"
    doc = mod("bk").m("claims").claim_doc("PAY-8", "bob", "退款接口", {
        "source": "split", "filed_by": "alice", "parent": "PAY-1", "unit": "api", "depends_on": [],
        "expected_paths": ["src/api/"], "split": {"branch": big, "intent": "x", "commit": gl.head(P, big)}})
    orphan(bare, "claim/PAY-8", {"claim.json": json.dumps(doc, ensure_ascii=False, indent=2) + "\n"})
    work = scratch["bob"]
    was = sh("git", "-C", work, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    sh("git", "-C", work, "fetch", "-q", "origin")
    sh("git", "-C", work, "checkout", "-q", "-b", "ai/bob/PAY-8-api", "origin/" + big)
    try:
        tip = commit(work, {"runs/PAY-8/run.json": {"key": "PAY-8", "owner": "bob", "branch": "ai/bob/PAY-8-api",
                                                    "parent": "PAY-1", "unit": "api"}, "src/api/refund.py": "x = 1\n"},
                     "api")
        sh("git", "-C", work, "push", "-q", "origin", "ai/bob/PAY-8-api")
    finally:
        sh("git", "-C", work, "checkout", "-q", was)
    gl.mr(P, 12, "ai/bob/PAY-8-api", state="merged", sha=tip, merge_commit_sha=tip, target_branch=big)
    rows = by_key(build(scratch)[0])
    eight = rows["PAY-8"]
    assert (eight["stage"], eight["state"], eight["deployed"], eight["owner"]) == ("已合进大需求", "merged_into_parent", None, "bob")
    assert (eight["waits"]["text"], eight["waits"]["on"]) == ("已合进大需求 PAY-1 的分支：等它评审、发布", [])
    one = rows["PAY-1"]
    assert one["stage"] == "发布 · 验收" and one["waits"]["text"].startswith("小需求都合进来了")


def test_an_mr_merged_into_another_branch_is_never_merged_or_deployed_and_says_where_it_went(scratch):
    """PAY-7, bob's own requirement (no big one), its MR merged into alice's branch: not 已合并, not deployed."""
    gl = scratch["gl"]
    head = gl.head(P, "ai/bob/PAY-7-report")
    gl.mr(P, 12, "ai/bob/PAY-7-report", state="merged", sha=head, merge_commit_sha=head, target_branch="ai/alice/PAY-1-refund")
    seven = by_key(build(scratch)[0])["PAY-7"]
    assert (seven["stage"], seven["state"], seven["deployed"]) == ("需求", "local", None)
    assert (seven["waits"]["who"], seven["waits"]["text"], seven["waits"]["on"]) == ("nobody", "合进了 ai/alice/PAY-1-refund", [])


def started_branch(world, tmp_path, key, owner, branch, run, files, bot=False):
    """*key*'s claim for *owner* (brain-kit's claim_doc) and *branch* on top of main with its run.json (*run*) and
    *files*, pushed to origin from a clone of its own. -> the branch's head."""
    bk = mod("bk")
    bare = world["gl"].repos[P]["bare"]
    doc = bk.m("claims").claim_doc(key, owner, run["key"] + " 的需求", {})
    orphan(bare, "claim/" + key, {"claim.json": json.dumps(doc, ensure_ascii=False, indent=2) + "\n"})
    work = tmp_path / ("work-" + key)
    sh("git", "clone", "-q", str(bare), work)
    sh("git", "-C", work, "checkout", "-q", "-b", branch, "origin/main")
    tip = commit(work, {"runs/%s/run.json" % key: run, **files}, "%s: start" % key, bot=bot)
    sh("git", "-C", work, "push", "-q", "origin", branch)
    return tip


def test_a_teammates_fast_run_says_its_mr_as_a_persons_app_reads_it(scratch, tmp_path):
    """PAY-9, bob's fast run (快速: no Lean intent, run.json as runrec.new writes it): 构建 while he writes its code on
    his machine; once its MR is open, 发布 · 验收 and what that MR waits on, as a teammate's app says it
    (fastrow.theirs): the CI at its head, then the people who review and merge it; its MR closed, 已关闭."""
    bk, gl = mod("bk"), scratch["gl"]
    branch = "ai/bob/PAY-9-coupon"
    run = bk.m("runrec").new("PAY-9", "bob", branch, None, gl.head(P, "main"), "test", ["src/coupon/"],
                             relayfix_iso(scratch["now"]), True, flow=bk.m("flows").Flow.FAST)
    tip = started_branch(scratch, tmp_path, "PAY-9", "bob", branch, run, {"src/coupon/code.py": "x = 1\n"})
    nine = by_key(build(scratch)[0])["PAY-9"]
    assert (nine["stage"], nine["state"], nine["owner"], nine["mr"]) == ("构建", "local", "bob", None)
    assert (nine["waits"]["who"], nine["waits"]["text"], nine["waits"]["on"]) == ("people", "bob 在自己的机器上做", [])
    try:
        gl.mr(P, 14, branch, sha=tip)
        gl.pipeline(P, 14, "success", sha=tip)
        nine = by_key(build(scratch)[0])["PAY-9"]
        assert (nine["stage"], nine["state"]) == ("发布 · 验收", "local")
        assert nine["mr"] == {"iid": 14, "url": "%s/%s/-/merge_requests/14" % (BASE, P), "state": "opened", "ci": "success"}
        assert {k: nine["waits"][k] for k in ("who", "do", "text", "on")} == {
            "who": "people", "do": "merge", "text": "MR !14：CI 过了，等人审、合并", "on": []}
        gl.mr(P, 14, branch, state="closed", sha=tip, closed_at=relayfix_iso(time.time()))
        nine = by_key(build(scratch)[0])["PAY-9"]
        assert (nine["stage"], nine["state"], nine["waits"]["text"]) == ("已关闭", "closed", "MR 已关闭")
    finally:
        gl.pipes.pop((P, 14), None)


def test_a_run_started_from_an_issue_is_the_runners_from_its_first_commit(scratch, tmp_path):
    """A requirement 从 issue 接活 started for alice's label on issue #7, made by its own code (the claim filed for her,
    the start commit by the runner's bot: run.json with origin remote and no hand-over): 交给运行机 from its start, as a
    handed-over one is. While its start contract is signed it waits on the bridge; once its MR has the running label,
    运行机在跑. It is never alice's work on her own machine."""
    gl = scratch["gl"]
    key, branch, sha = started_from_issue(gl.repos[P]["bare"], tmp_path / "issues", P, "alice", base=BASE, iid=7)
    try:
        gl.mr(P, 15, branch, sha=sha)
        row = by_key(build(scratch)[0])[key]
        assert (row["stage"], row["state"], row["owner"], row["branch"]) == ("交给运行机", "handed_over", "alice", branch)
        assert (row["waits"]["who"], row["waits"]["text"], row["waits"]["on"]) == ("bridge", "等桥核对交接", [])
        gl.mr(P, 15, branch, sha=sha, labels=["ai-running"])
        row = by_key(build(scratch)[0])[key]
        assert (row["stage"], row["state"], row["mr"]["state"]) == ("交给运行机", "running", "opened")
        assert (row["waits"]["who"], row["waits"]["text"], row["waits"]["on"]) == ("runner", "运行机在跑", [])
    finally:
        gl.pipes.pop((P, 15), None)
