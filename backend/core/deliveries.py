"""交付总览: one row per requirement, where it is, what it waits on, its credits; overlaps; the decision funnel; Eval.

A row's state comes from the repo facts (repo.py) and, when known, the MR (mrinfo.py on a person's machine) or the
bridge ledger (team mode). What it waits on (``waits``) is the one judgment every view reads (待办, the badges, the
overview's lanes, the board): who, the step they take (``do``), since when, where (the session, the MR, this app), in
one plain sentence; for a pending Lean approval the exact line the person types in the session themselves (the app
never sends it).
"""

from __future__ import annotations

import inspect
import re
import time
from datetime import date, timedelta
from typing import Any, Mapping

from . import bk, deploys_view, fastrow, flowview, lean_view, mrinfo
from .constants import TRUST_FIX, accepted_label

# to_merge: the product accepted a run on the team runner and its session is done: a person merges the MR
STATE_LABEL = {"claimed": "已认领", "local": "本地开发中", "handed_over": "已交接", "rejected": "接手被拒",
               "running": "运行机在跑", "parked": "停下等回答", "acceptance": "等验收", "to_merge": "等合并",
               "merged": "已合并", "closed": "已关闭", "unclaimed": "待认领", "merged_into_parent": "已合进大需求"}
OPEN_STATES = ("claimed", "local", "handed_over", "running", "parked", "acceptance", "to_merge", "rejected",
               "unclaimed")
# the columns of 需求流动 (ui/src/cto/Flow.tsx COLS), as 交付总览 names them: a requirement's stage on its way
FLOW_STAGES = ("需求", "设计", "构建", "交给运行机", "发布 · 验收", "已合并")
RUNNER_STATES = ("handed_over", "running", "rejected")
KIND_LABEL = {"clarify": "澄清", "design": "设计", "plan": "计划", "acceptance": "验收", "action": "危险动作",
              "other": "其他", "requirements": "需求批准"}
ASK_WHO = {"product": "product", "builder": "builder", "owner": "you", "security": "people", "data": "people"}
ASK_NAME = {"product": "产品", "builder": "开发的人", "you": "你", "people": "人"}
APPROVE_REJECT = "approve / reject"     # how an approval or an acceptance is answered on the MR (mr_ask)
GATES = ("approve", "answer", "accept")      # the steps (waits.do) that are a human gate: a Lean approval, a question, the acceptance
WATCH_S = 14 * 86400    # brain-kit's 14 days after a merge (eval.md: a delivery counts once they are over)
# who settled a decision (brainkit.evaluate's categories and labels; "unclassified": a Who outside the runner's
# vocabulary, listed and never guessed)
CAT_LABEL = {"person": "人", "check": "检查定的", "brain": "照 Brain", "agent": "AI 自己定的",
             "unknown": "看不出是谁定的", "unclassified": "没归类"}      # ui/src/vocab.ts DECIDED_BY
CAT_ORDER = ("person", "check", "brain", "agent", "unknown", "unclassified")
# brain-kit's ledger states of a decision that leave the run waiting for good: nobody can answer it any more (the
# signer refused the answer, the question is void, or it could not be asked) until the run pushes again
# a pushed hand-over the MR carries no label for (`brain handoff` exits 1 then): nothing was handed over
NOT_LABELLED = "推上去了，但 MR 上没有交接标签：什么也没交出去。看一眼 MR，再交接一次"
# the command it takes, for 细节 (a person types it in a terminal, on the requirement's branch)
NOT_LABELLED_RAW = "MR 上要有标签 %s。再交接一次：在这个需求的分支上跑 brain handoff（它会提交交接、推送、打标签）"
# a hand-over commit whose push failed or was stopped: it is on this machine only
NOT_PUSHED = "交接提交了，但没推上去：什么也没交出去。弄好以后再点「交接给运行机」"
NOT_PUSHED_RAW = "在终端里也一样：在这个需求的分支上跑 brain handoff（它会推送、打标签）"
# brain-kit's ledger states of a question the bridge has not put on the MR yet: posting (to be posted), asking (one
# bridge process is posting it right now, 72b278e)
NOT_POSTED = ("posting", "asking")
STUCK_DECISION = {"refused": "%s 的回答签名服务不签：看运行机页的拒签原因",
                  "void": "%s 作废（问题和这次推送对不上）：运行机要重新推送一次才会重新提问",
                  "invalid": "%s 发不出去（AI 停下来写的问题不对）：运行机要改好再推送一次"}
# how long an answer that reached the run says 运行机在接着做 on a row read from the MR, which knows no bridge.json:
# brain-kit's stall_minutes default (the runner's rows and 全队交付 there use bridge.json's)
ANSWER_WAIT_S = 900.0


def park_waiting(park: Any) -> bool:
    return isinstance(park, dict) and park.get("status") == "waiting" and not park.get("invalid")


def park_is_acceptance(park: dict[str, Any]) -> bool:
    lr = str(park.get("lean_request") or "")
    return park.get("kind") == "acceptance" or lr.startswith("RELEASE ")


def question_label(kind: Any, lean_request: Any = None) -> str:
    """What a question asks, in a word: a Lean request names its approval (代码生成计划审批; the runner asks for one as
    a clarify, and the bridge labels it so), the release's is the acceptance (验收), any other its kind (澄清, 设计)."""
    lean = str(lean_request or "").split(" ")[0]
    if kind == "acceptance" or lean == "RELEASE":
        return KIND_LABEL["acceptance"]
    if lean:
        return "%s审批" % lean_view.KIND_LABEL.get(lean, lean)
    return KIND_LABEL.get(str(kind), str(kind or "问题"))


HAN_RE, LATIN_RE = re.compile(r"[\u3400-\u9fff]"), re.compile(r"[A-Za-z0-9]")


def spaced(*parts: str) -> str:
    """Pieces of one sentence joined the way the app spaces Chinese: a space where a Han character meets a Latin
    letter or digit (「等 carol 在 MR 上回答」), none next to punctuation or a space (「等你批准」)."""
    out = ""
    for p in parts:
        if out and p and ((HAN_RE.match(out[-1]) and LATIN_RE.match(p[0])) or (LATIN_RE.match(out[-1]) and HAN_RE.match(p[0]))):
            out += " "
        out += p
    return out


def waits(who: str, do: str, text: str, *, where: str | None = None, since: float | None = None,
          line: str | None = None, raw: str = "", review: bool = False, todo: str = "") -> dict[str, Any]:
    """A row's ``waits`` (ui/src/types.ts Waits): who, the step (WaitDo), where it is taken, since when; *review*: the
    reply is the review in a new session (开审查会话), not a turn in the one that wrote the code; *todo*: what to do,
    in words, when the step alone does not say it (a refused hand-over: each reason's own 做什么)."""
    return {"who": who, "text": text, "line": line, "raw": raw, "do": do, "todo": todo,
            "since": float(since) if isinstance(since, (int, float)) and not isinstance(since, bool) else None,
            "where": where, "review": bool(review)}


def base_row(repo_id: str, f: dict[str, Any], *, local_only: bool = False) -> dict[str, Any]:
    run = f.get("run") or {}
    claim = f.get("claim") or {}
    title = str(claim.get("title") or "")
    if not title and f.get("branch"):
        slug = f["branch"].rsplit("/", 1)[-1].split("-", 2)[-1]
        title = slug.replace("-", " ")
    lean = lean_view.summary(f.get("stages") or lean_view.stages([]))
    return {
        "repo": repo_id, "key": f["key"], "title": title or f["key"], "owner": f.get("owner"),
        "home": None,        # a runner row: the listed repo (r1 …) of its GitLab project, filled in by the service
        "source": str(claim.get("source") or "product"), "state": "claimed", "state_label": STATE_LABEL["claimed"],
        "where": f.get("where") or "claim", "branch": f.get("branch"), "intent": run.get("intent"),
        "lean": lean, "stage": lean_view.stage_text(lean), "verify_fails": lean_view.verify_fails(f.get("events") or []),
        "waits": waits("nobody", "none", ""),
        "summary": None,     # the first line of its 变更说明 (mrdesc_view), filled in by the service
        "credits": None, "credits_whole": True,
        "updated_at": None, "mr": None, "worktree": f.get("worktree"), "run_ids": [], "sessions": 0,
        "overlap": [], "open_questions": [],
        "expected_paths": [p for p in run.get("expected_paths") or [] if isinstance(p, str)][:50],
        "local_only": bool(local_only),
        "session_url": None,     # its brain-dev session on this machine (KiroCrew's chat URL), filled in by the service
        "family": None,      # a 大需求 or one of its 小需求 (family.families), filled in by the service
        "progress_pushed_at": None,     # when this machine last pushed its run branch at a checkpoint (progress.py)
        "flow": flowview.wire(f.get("flow")),
    }


def proposals(decisions_text: str | None) -> int:
    """The Brain proposals a run wrote in its decisions.md (what `brain reflect` writes back after the merge)."""
    return len(re.findall(r"^\s*```+\s*brain-proposal\s*$", decisions_text or "", re.M))


def _merged(put: Any, f: dict[str, Any], *, now: float | None, reflected: bool, text: str = "已合并",
            owner: str | None = None) -> None:
    """Merged: the write-back into the Brain waits for the requirement's owner (*owner*: someone else, None: the
    person) when the run proposed knowledge not written back yet; else the 14 days after the merge are watched
    (nobody's turn), then nothing is left."""
    at = f.get("merged_at")
    n = proposals(f.get("decisions_text"))
    if n and not reflected:
        if owner:
            return put("merged", "people", "write_back", "%s，有 %d 条新知识等 %s 回写 Brain" % (text, n, owner),
                       where="app", since=at)
        return put("merged", "you", "write_back", "%s，有 %d 条新知识等你回写 Brain" % (text, n), where="app", since=at)
    if at is None or now is None or now - at < WATCH_S:
        end = time.strftime("%m-%d", time.localtime(at + WATCH_S)) if at is not None else None
        return put("merged", "nobody", "watch", "%s，在观察合并后的 14 天%s" % (text, "（到 %s）" % end if end else ""),
                   since=at)
    return put("merged", "nobody", "none", text, since=at)


def owns(me: str | None, owner: str | None) -> bool:
    return not owner or owner == me


def started_on_runner(run: dict[str, Any] | None) -> bool:
    """The run started on the team runner (run.json origin remote: 从 issue 接活's start commit): it has no local half,
    the runner has it from its first commit."""
    return (run or {}).get("origin") == "remote"


def on_runner(run: dict[str, Any] | None) -> bool:
    """The team runner has the run: a person handed it over (run.json's handoff), or it started there
    (started_on_runner). No person's machine has a session of it, pushes to its branch or hands it over; its MR says
    where it is, and its questions are asked and answered there."""
    return bool((run or {}).get("handoff")) or started_on_runner(run)


def runner_commits_from(run: dict[str, Any] | None, mr: dict[str, Any] | None, cfg: dict[str, Any]) -> str | None:
    """The commit after which the team runner's bot commits (kit bot_emails) on a handed-over run's branch say it runs
    (classify's bot_commits), on a person's machine and in 全队交付 alike: the hand-over's local_head, while its MR does
    not say so itself (not read, or without the running label: brain-kit's bridge takes a hand-over whose labels its
    account may not change). None otherwise; a run the runner started gets its running label at its start."""
    ho = (run or {}).get("handoff")
    local = ho.get("local_head") if isinstance(ho, dict) else None
    if not isinstance(local, str) or not local or (mr and cfg.get("running_label") in (mr.get("labels") or [])):
        return None
    return local


def classify(row: dict[str, Any], f: dict[str, Any], *, mr: dict[str, Any] | None, slot: dict[str, Any] | None,
             cfg: dict[str, Any], bot_commits: int = 0, at_handover: bool = False, me: str | None = None,
             reflected: bool = False, now: float | None = None, pushed: bool = True,
             fast: fastrow.FastFacts | None = None, answer_wait_s: float = ANSWER_WAIT_S,
             session: Mapping[str, Any] | None = None) -> None:
    """Fill in state, state_label and waits (person mode). *at_handover*: the branch tip is the hand-over commit
    `brain handoff` made (its parent is run.json's handoff.local_head). *me*: who this machine's person is (None: not
    known); someone else's requirement waits for them, not for "you".
    *reflected*: its Brain proposals were written back already (a brain/<KEY>-reflect-<n> branch). *pushed*: the
    branch tip is on the remote (False: a hand-over committed here whose push failed, so nothing was handed over; a
    repo done only on this machine has nothing to push to). *fast*: the run has no Lean intent (a fast run): its
    own facts, and fastrow says its step. *session*: the team runner's session of a run it has, as the team server
    sees it (busy, last_activity): an answer that reached the run says the runner goes on while that works
    (answered_text); None where it is not known (a person's machine)."""
    run, park, claim = f.get("run"), f.get("park"), f.get("claim") or {}
    pending = [a for a in f.get("approvals") or [] if a["state"] == "pending" and a.get("line")]
    owner = f.get("owner") or claim.get("owner")
    mine = owns(me, owner)
    you = "you" if mine else "people"
    them = "你" if mine else str(owner)

    def put(state: str, who: str, do: str, text: str, **kw: Any) -> None:
        row["state"], row["state_label"] = state, STATE_LABEL[state]
        row["waits"] = waits(who, do, text, **kw)

    if claim.get("closed"):
        closed = claim["closed"] if isinstance(claim.get("closed"), dict) else {}
        why = closed.get("reason")
        return put("closed", "nobody", "none", "已关闭" + ("：%s" % str(why)[:80] if why else ""),
                   since=lean_view.epoch(closed.get("at")))
    if f.get("merged"):
        return _merged(put, f, now=now, reflected=reflected, owner=None if mine else owner)
    if not run:
        since = lean_view.epoch(claim.get("created_at"))
        if "owner" in claim and claim["owner"] is None:    # filed for others (brain-kit claims.unowned): anyone's
            return put("claimed", "people", "start", "待认领：谁开工就归谁", where="app", since=since)
        return put("claimed", you, "start", "已认领，还没开工" if mine else "等 %s 开工" % owner, where="app",
                   since=since)
    if f.get("flow_error"):
        return put("local", you, "none", f["flow_error"], since=f.get("tip_at"))
    if not on_runner(run):
        if pending:
            a = pending[0]
            return put("local", you, "approve", approve_text(a, them), where="session", since=a.get("at"),
                       line=a["line"] if mine else None)
        if park_waiting(park):
            kind = str(park.get("kind") or "other")
            here = mine and slot is not None and kind == "clarify" and not park.get("lean_request")
            what = question_label(kind, park.get("lean_request"))
            return put("parked", you, "answer", spaced("AI 停下等", them, "回答（%s）" % what),
                       where="app" if here else "session", since=f.get("park_at"))
        if not mine and fast is not None:
            return fastrow.theirs(put, f, merged=lambda text: _merged(put, f, now=now, reflected=reflected, text=text,
                                                                     owner=owner), mr=mr, fast=fast, owner=str(owner))
        if not mine:
            return put("local", "people", "none", "%s 在自己的机器上做" % owner, since=f.get("tip_at"))
        if slot and slot.get("awaiting"):      # KiroCrew counts a session asking for a tool as busy too
            return put("local", "you", "tool", "会话里有一个工具调用等你批准", where="session",
                       since=updated_at(f, slot))
        if fast is not None:
            return fastrow.local(put, f, merged=lambda text: _merged(put, f, now=now, reflected=reflected, text=text),
                                 slot=slot, mr=mr, fast=fast, since=updated_at(f, slot))
        if slot and slot.get("busy"):
            nxt = (row.get("lean") or {}).get("next")
            return put("local", "agent", "none", "AI 在做" + ("「%s」" % nxt["label"] if nxt else ""))
        rows = f.get("stages") or lean_view.stages([])
        review_ok = lean_view.review_current((f.get("review") or {}).get("at"), bool(f.get("review")),
                                             f.get("events") or [])
        step = lean_view.idle_step(rows, default_branch=str(cfg.get("default_branch") or "main"), review_ok=review_ok)
        nxt = lean_view.summary(rows)["next"]
        review = bool(nxt and nxt["id"] == "release" and not review_ok)   # idle_step said 先开一个新会话做审查
        if slot:   # since the session went quiet: its last message, not before its last recorded step (the board's)
            return put("local", "you", "reply", step, where="session", since=updated_at(f, slot), review=review)
        if f.get("worktree"):
            return put("local", "you", "reply", step if review else "没有开着的会话：打开会话接着做。" + step,
                       where="app", since=updated_at(f, None), review=review)
        return put("local", "you", "reply", "这台机器上没有它的工作区：先检出分支 %s，再打开会话接着做" % f.get("branch"),
                   since=updated_at(f, None))
    labels = set((mr or {}).get("labels") or [])
    if mr and mr.get("state") == "merged":
        return _merged(put, f, now=now, reflected=reflected, text="MR 已合并", owner=None if mine else owner)
    if mr and mr.get("state") == "closed":
        return put("closed", "nobody", "none", "MR 已关闭")
    if not pushed:
        return put("local", you, "push_handoff", NOT_PUSHED, where="app", raw=NOT_PUSHED_RAW, since=f.get("tip_at"))
    note = fresh_note(mr, f)
    if cfg.get("rejected_label") in labels:
        if note and note["kind"] == "failed":     # brain-kit 0d52e97: the run could not start (labelled rejected)
            return put("rejected", you, "redo_handoff", note["text"][:200], where="session",
                       raw=str(note.get("raw") or "")[:2000], since=lean_view.epoch(note.get("at")) or f.get("tip_at"))
        return put("rejected", you, "redo_handoff",
                   "接手被拒：" + (str((mr or {}).get("rejected_reason") or "看 MR 上的说明")[:200]), where="session",
                   raw=str((mr or {}).get("rejected_raw") or "")[:2000],   # the bridge's own words (problems.reason)
                   todo=str((mr or {}).get("rejected_todo") or ""),
                   since=lean_view.epoch((mr or {}).get("rejected_at")) or f.get("tip_at"))
    qs = (mr or {}).get("questions") or []
    open_q = [q for q in qs if q.get("state") == "open"]
    if park_waiting(park) and not open_q:
        # brain-kit 0d52e97 trace's `answered`: park.json still waits, but the bridge has its answer (nobody answers
        # again): the run (or the bridge) has not gone on yet
        h = str(f.get("park_sha") or "")[:12]
        got = [q for q in qs if h and q.get("park") == h and q.get("state") in ANSWERED_TEXT]
        if got:
            q = got[-1]
            who, text = answered_text(q["state"], lean_view.epoch(q.get("delivered_at")), now, answer_wait_s, session)
            return put("parked", who, "none", text % q["id"], since=lean_view.epoch(q.get("at")) or f.get("park_at"))
    if park_waiting(park) or open_q:
        q = open_q[-1] if open_q else {}
        kind = str(q.get("kind") or (park or {}).get("kind") or "other")
        did = q.get("id")
        since = lean_view.epoch(q.get("at")) or f.get("park_at")
        if (park and park_waiting(park) and park_is_acceptance(park)) or kind in ("acceptance", "验收"):
            return put("acceptance", "product", "accept", mr_ask("product", "验收", did, approval=True),
                       where="mr", since=since)
        who = ASK_WHO.get(str((park or {}).get("ask") or ""), "people")
        who = you if who == "you" else who
        lean_req = q.get("lean_request") or (park or {}).get("lean_request")
        return put("parked", who, "answer", mr_ask(who, KIND_LABEL.get(kind, kind), did, approval=bool(lean_req),
                                                   owner=None if mine else owner), where="mr", since=since)
    label = accepted_label(cfg)
    if (label and label in labels) or (note and note["kind"] == "ready"):     # the team runner's run is done
        return put("to_merge", you, "merge", merge_text(them), where="mr", since=f.get("tip_at"))
    if cfg.get("running_label") in labels or bot_commits:
        if note and note["kind"] in RUNNING_NOTES:      # e.g. the acceptance question held until CI is green
            return put("running", RUNNING_NOTES[note["kind"]], "none", note["text"][:200],
                       raw=str(note.get("raw") or "")[:2000], since=lean_view.epoch(note.get("at")))
        return put("running", "runner", "none", "运行机在跑")
    if at_handover and not_labelled(f, mr, cfg):
        return put("handed_over", you, "label_handoff", NOT_LABELLED, where="session", since=f.get("tip_at"),
                   raw=NOT_LABELLED_RAW % cfg.get("handoff_label"))
    if note and note["kind"] in WAITING_NOTES:          # taken, but the runner has not started it yet
        return put("handed_over", WAITING_NOTES[note["kind"]], "none", note["text"][:200],
                   raw=str(note.get("raw") or "")[:2000], since=lean_view.epoch(note.get("at")))
    return put("handed_over", "bridge", "none", "等桥核对交接", since=f.get("tip_at"))


def merge_text(them: str) -> str:
    """A run the product accepted, its session done, said as what waits: 「验收通过了：等 alice 在 GitLab 上合并」."""
    return spaced("验收通过了：等", them, "在 GitLab 上合并")


def approve_text(a: dict[str, Any], them: str = "你") -> str:
    """A pending Lean approval of a run on this machine, said as what waits: 「等你批准代码生成计划：读完再在会话里自己打那一行」."""
    what = lean_view.KIND_LABEL.get(a["kind"], a["kind"])
    what = " %s 的%s" % (a["unit"], what) if a.get("unit") else what
    return spaced("等", them, "批准", what, "：读完再在会话里自己打那一行")


def mr_ask(who: str, what: str, did: Any, *, approval: bool, owner: str | None = None) -> str:
    """A question on the MR, said with who answers it where and how: 「等产品在 MR 上回答 D-3（approve / reject）」.
    A Lean approval or an acceptance is answered approve / reject there (never typed in a session after the
    hand-over)."""
    name = owner if who == "people" and owner else ASK_NAME.get(who, "人")
    verb = "验收" if what == "验收" else "回答"
    return spaced("等", name, "在 MR 上%s%s（%s）" % (verb, " " + str(did) if did else "",
                                                 APPROVE_REJECT if approval else what))


def wait_head(text: str) -> str:
    """A ``waits`` sentence said to someone other than the one who acts: a 「等…」 sentence without how that one takes the
    step (「等 carol 批准设计：读完再在会话里自己打那一行」 → 「等 carol 批准设计」), any other whole (its reason and what to
    do: 「D-1 的回答签名服务不签：看运行机页的拒签原因」), and never the answers an MR question takes
    (「等产品在 MR 上验收 D-3（approve / reject）」 → 「等产品在 MR 上验收 D-3」)."""
    text = text.replace("（%s）" % APPROVE_REJECT, "")
    return text.split("：", 1)[0] if text.startswith("等") else text


# the bridge holds the answer while park.json at the tip still waits (who it waits on, the line)
ANSWERED_TEXT = {"held": ("bridge", "%s 有了回复：等 GitLab 能查回复有没有被改过再核对（不用重新回复）"),
                 "answered": ("bridge", "%s 有了回答：桥还在签名、送回运行机（不用再答）"),
                 "delivered": ("runner", "%s 的回答送到了，运行机还没接着做：去 KiroCrew 看一下它的会话"),
                 "delivery_unknown": ("bridge", "%s 的回答不知道送到没有：桥每轮看一下会话，确认没送到才再送；一直这样就要人去 KiroCrew 看一下（不用再答）")}
# ... the answer reached the run and its session works on it, or has for less than the watchdog's stall_minutes
DELIVERED_GOING = ("runner", "%s 的回答送到了，运行机在接着做")


def answered_text(state: str, at: float | None, now: float | None, wait_s: float,
                  session: Mapping[str, Any] | None = None) -> tuple[str, str]:
    """ANSWERED_TEXT of *state*; for one delivered (at *at*), DELIVERED_GOING while the run's *session* (the team
    server's TeamRuntime.run_sessions: busy, last_activity) works, or for *wait_s* (bridge.json stall_minutes) after
    the answer or the session's last activity (its newest row, or the newest message the bridge put in it, such as the
    watchdog's 会话中断), whichever is later; ANSWERED_TEXT's look in KiroCrew after that, or at once when *wait_s* is 0
    (the watchdog off) or nothing says when."""
    if state != "delivered":
        return ANSWERED_TEXT[state]
    if session and session.get("busy"):
        return DELIVERED_GOING
    quiet = max([x for x in (at, (session or {}).get("last_activity")) if isinstance(x, (int, float))], default=None)
    if wait_s and now is not None and quiet is not None and now - quiet < wait_s:
        return DELIVERED_GOING
    return ANSWERED_TEXT[state]
# the run's own MR notes (mrinfo.RUNNER_NOTES) that say why a running run waits, and on whom
RUNNING_NOTES = {"ci_wait": "runner", "ci_person": "people", "ci_red": "people", "nobody": "people",
                 "gaveup": "people", "send_unknown": "bridge", "stopped": "people", "ended": "people"}
# ... and why a taken hand-over has not started on the runner yet
WAITING_NOTES = {"runnerd_silent": "people", "runnerd_retry": "runner", "setup": "people", "queued": "runner",
                 "send_unknown": "bridge", "gaveup": "people"}


def fresh_note(mr: dict[str, Any] | None, f: dict[str, Any]) -> dict[str, Any] | None:
    """The run's newest own note on the MR (mrinfo's ``runner``), only while nothing was pushed after it: a later
    commit means the run went on (the note is about an older head)."""
    note = (mr or {}).get("runner") if isinstance((mr or {}).get("runner"), dict) else None
    if not note or not note.get("kind"):
        return None
    at, tip = lean_view.epoch(note.get("at")), f.get("tip_at")
    if isinstance(tip, (int, float)) and at is not None and tip > at:
        return None
    return note


def not_labelled(f: dict[str, Any], mr: dict[str, Any] | None, cfg: dict[str, Any]) -> bool:
    """A hand-over that was pushed but is not labelled: the MR (open, its head the branch tip this machine sees) has
    no hand-over label, and neither the running nor the rejected one. Then the bridge takes nothing (brain-kit 72b278e:
    `brain handoff` exits 1 when it could not label; the bridge's process() says "unlabelled" while the newest label
    event takes the label off). Unknown MR: not said. The caller makes sure the tip is the hand-over commit (so a
    run whose labels were tidied away after the runner's work is not taken for one)."""
    if not mr or mr.get("state") != "opened" or not cfg.get("handoff_label"):
        return False
    labels = set(mr.get("labels") or [])
    if labels & {cfg.get("handoff_label"), cfg.get("running_label"), cfg.get("rejected_label")}:
        return False
    tip = f.get("tip")
    return not tip or not mr.get("sha") or mr.get("sha") == tip


# brain-kit 0d52e97's ledger notices (bridge/delivery.py tell_mr_once, the counters): the key's first part -> (kind,
# who it waits on, the plain line). Only what tells why a run waits; the rest (replies, conflicts) is the MR's.
NOTICE_KIND = {
    "ciheld": ("ci_wait", "runner", "验收问题等 MR 的流水线通过才发（通过以后桥自动发）"),
    "ciheld-wait": ("ci_wait", "runner", "流水线跑了很久还没完：验收问题还在等它"),
    "ciheld-person": ("ci_person", "people", "流水线要有人处理（重新运行，或跑完手动的 job），验收问题才发"),
    "ciheld-red": ("ci_red", "people", "流水线一直没过：验收问题没发，请负责人看一下"),
    "ci-accepted": ("ci_red", "people", "产品验收以后流水线没过：请负责人决定怎么办"),
    "runnerd-silent": ("runnerd_silent", "people", "运行机很久没准备好工作区、也没报错：请负责人看一下 brain-runnerd"),
    "runnerd-retry": ("runnerd_retry", "runner", "运行机建工作区没成，过一会儿再试"),
    "setup": ("setup", "people", "KiroCrew 开会话失败，桥每轮重试：一直这样就看一下 KiroCrew"),
    "queued": ("queued", "runner", "在排队：运行机同时跑的满了，有空位就开始"),
    "send_unknown": ("send_unknown", "people", "接手消息送没送到不清楚：桥每轮看会话，看到了就接着做；一直这样就要人看一下"),
    "gaveup": ("gaveup", "people", "消息送了 3 次都没进会话：桥接着送，一直不行就看一下 KiroCrew"),
    "failed": ("failed", "people", "没能开始：MR 上写了原因，处理好以后重新交接"),
    "nobody": ("nobody", "people", "问题发不出：没人能回答这类决定（要在 brain-kit 设置里配上谁来回答）"),
    "ready": ("ready", "people", mrinfo.READY_TEXT),                # brain-kit 769efc7's watchdog, team/runwatch.py
    "stopped": ("stopped", "people", mrinfo.STOPPED_TEXT),          # ... the same
    "ended": ("ended", "people", mrinfo.ENDED_TEXT),                # brain-kit 769efc7's watchdog
    "edits-down-told": ("held", "bridge", "%s 的回答先等着：GitLab 查不到回复有没有被改过（不用重新回复）"),
}
OUTBOX_WHAT = {"handover": "接手消息", "answer": "%s 的回答", "notice": "给运行机的通知"}
# a message KiroCrew would not let the brain app send: it refused to set the session to trust (brain-kit's TrustRefused,
# only for its 403 session_approval_not_granted: crewadapter.APPROVAL_REFUSED); the owner's consent in KiroCrew fixes
# it, TRUST_FIX, which the MR says too (brain-kit 0e0c424's kc.trust_advice)
OUTBOX_HELD = ("%s还没送进会话：KiroCrew 不让 Brain 交付 app 把会话设成信任，它的 sessionApproval 权限没有得到同意（或者 app 停用"
               "了）。" + TRUST_FIX + "同意以后桥每轮自动接着送，%s。")
OUTBOX_REDO = {"answer": "不用重新回答", "handover": "不用重新交接"}


def run_state(run: Mapping[str, Any], notes: list[dict[str, Any]]) -> str:
    """A run's state as 运行机 and a person's 团队运行机 draw its chip: the ledger's (brain-kit's), but to_merge (等合并)
    for a dispatched run whose MR was told it can be merged (team/runwatch.py's ready notice, among *notes*:
    notices_by_run's), as its row's 在等 says it."""
    st = str(run.get("state") or "")
    return "to_merge" if st == "dispatched" and any(n.get("kind") == "ready" for n in notes) else st


def team_note(n: dict[str, Any]) -> dict[str, Any] | None:
    """A ledger notice as a TeamNote {kind, text, at}, or None (one that tells nothing about why a run waits, or is
    still being told)."""
    key = str(n.get("key") or "")
    head, _, rest = key.partition(":")
    hit = NOTICE_KIND.get(head)
    if not hit or n.get("state") not in ("told", "counting"):
        return None
    kind, _, text = hit
    if "%s" in text:
        text = text % (rest.split(":", 1)[0] or "?")
    return {"kind": kind, "text": text, "at": lean_view.epoch(n.get("updated") or n.get("created"))}


def outbox_note(o: dict[str, Any]) -> dict[str, Any] | None:
    """A message into the run's session that is not known to have landed, that is not sent any more, or that KiroCrew
    would not let in (brain-kit 0d52e97's outbox: sending, interrupted, sent, unknown, dropped, held), as a TeamNote;
    None for one that landed or is being sent."""
    st = str(o.get("state") or "")
    if st not in ("unknown", "interrupted", "dropped", "held"):
        return None
    what, _, rest = str(o.get("what") or "").partition(":")
    name = OUTBOX_WHAT.get(what, "消息")
    if "%s" in name:
        name = name % (rest or "?")
    tries = int(o.get("tries") or 0)
    text = {"unknown": "%s不知道送到会话没有（送过 %d 次）：桥每轮看一下会话，看到了就算送到；一直这样就要人看一下会话" % (name, tries),
            "interrupted": "%s送的时候桥停了：桥每轮看一下会话，看到了就算送到；一直这样就要人看一下会话" % name,
            "dropped": "%s不送了：%s" % (name, "KiroCrew 一直没收下，这次运行算没能开始" if what == "handover"
                                        else "分支有了新推送，或者运行结束了" if what == "answer" else "已经不适用"),
            "held": OUTBOX_HELD % (name, OUTBOX_REDO.get(what, "不用做别的"))}[st]
    since = o.get("created") if st == "held" else o.get("updated") or o.get("created")   # held since its first try
    return {"kind": "outbox_" + st, "text": text, "at": lean_view.epoch(since)}


def notices_by_run(notices: list[dict[str, Any]], outbox: list[dict[str, Any]],
                   runs: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """{run id: [TeamNote]}: what brain-kit's bridge (0d52e97) holds about a run in its ledger, said plainly
    (team_note): the notices it told the MR or counts (CI holding the acceptance question, runnerd silent, sends that
    keep failing, queued …) and the messages into its session that are not known to have landed. A notice about one
    MR head (stopped:<run>:<head12>, team/runwatch.py; ended:<run>:<head12>, brain-kit 769efc7) holds while it is the
    head the bridge last read of the run (*runs*: the ledger's), dispatched: the next push ends it."""
    out: dict[str, list[dict[str, Any]]] = {}
    heads = {str(r.get("run_id")): str(r.get("last_sha") or "")[:12] for r in runs if r.get("state") == "dispatched"}
    sent = {str(o.get("send_id")) for o in outbox if o.get("state") == "sent"}
    holding = {str(n.get("key") or "").split(":")[1] for n in notices
               if str(n.get("key") or "").startswith("ciheld:") and n.get("state") == "counting"}
    for n in notices:
        key = str(n.get("key") or "")
        if key.startswith("gaveup:") and key[len("gaveup:"):] in sent:
            continue        # it landed in the end
        if key.startswith(("ciheld-wait:", "ciheld-person:", "ciheld-red:")) and str(n.get("run_id")) not in holding:
            continue        # the pipeline it was about is green, or another push started another wait
        if key.startswith(("stopped:", "ended:")) and key.rsplit(":", 1)[-1] != heads.get(str(n.get("run_id"))):
            continue        # pushed since, or the run is over
        got = team_note(n)
        if got and n.get("run_id"):
            out.setdefault(str(n["run_id"]), []).append(got)
    for o in outbox:
        got = outbox_note(o)
        if got and o.get("run_id"):
            out.setdefault(str(o["run_id"]), []).append(got)
    return out


def team_classify(row: dict[str, Any], run_row: dict[str, Any], decisions: list[dict[str, Any]],
                  park: Any, notes: list[dict[str, Any]] | None = None, *, now: float | None = None,
                  stall_s: float = 0.0, session: dict[str, Any] | None = None, park_sha: str | None = None) -> None:
    """Team mode: the ledger's run state and its decisions (brain-kit's states). A run id reserved while the signer
    signs its contract (``signing``) is a hand-over not taken yet; a decision whose answer the signer refused, that is
    void, or that could not be asked leaves the run waiting until a person looks. *notes* (team_note, outbox_note):
    what brain-kit 0d52e97's bridge holds about the run, e.g. the acceptance question held until CI is green. *now*,
    *stall_s* (bridge.json stall_minutes) and *session* (TeamRuntime.run_sessions): an answer that reached the run says
    the runner goes on until its session stays idle past stall_s (answered_text). *park_sha*: the sha256 of the
    run's park.json (read_facts): an answered question is the row's only while it is the park.json the question was
    asked from (its park_hash); another one is a new question the bridge has not posted yet."""
    st = run_row.get("state")
    notes = sorted(notes or [], key=lambda x: x.get("at") or 0)
    latest = {x["kind"]: x for x in notes}
    open_d = [d for d in decisions if d.get("state") == "open"]
    posting = [d for d in decisions if d.get("state") in NOT_POSTED]    # brain-kit: not on the MR yet
    mine = [d for d in decisions if not run_row.get("run_id") or d.get("run_id") in (None, run_row.get("run_id"))]

    def put(state: str, who: str, do: str, text: str, **kw: Any) -> None:
        row["state"], row["state_label"] = state, STATE_LABEL[state]
        row["waits"] = waits(who, do, text, **kw)

    row["open_questions"] = [d["id"] for d in open_d]
    if st == "merged":
        return put("merged", "nobody", "none", "MR 已合并，运行结束")
    if st == "closed":
        return put("closed", "nobody", "none", "MR 关了，运行结束")
    if st == "failed":     # 0d52e97: runnerd failed for good, or KiroCrew never took the hand-over
        return put("rejected", "people", "redo_handoff",
                   "没能开始（工作区没建成，或者接手消息一直送不进会话）：要人看一下，处理好以后重新交接", where="mr")
    if st == "signing":
        return put("handed_over", "bridge", "none", "签名服务在签接手合同")
    if "outbox_held" in latest:     # KiroCrew will not let the app send into the session until a person consents
        held = latest["outbox_held"]
        return put("handed_over" if st in ("spooled", "ready") else "parked" if park_waiting(park) else "running",
                   "people", "none", held["text"], since=held.get("at"))
    if st in ("spooled", "ready"):
        for k in ("runnerd_silent", "setup", "runnerd_retry", "queued", "gaveup", "outbox_unknown"):
            if k in latest:
                _, who, _ = NOTICE_KIND.get({"runnerd_silent": "runnerd-silent", "runnerd_retry": "runnerd-retry"}.get(
                    k, k), ("", "runner", ""))
                return put("handed_over", who if k != "outbox_unknown" else "bridge", "none", latest[k]["text"],
                           since=latest[k].get("at"))
        return put("handed_over", "runner", "none", "运行机在准备工作区")
    if st == "send_unknown":
        # the app's KiroCrew adapter shows the bridge a slot's messages only (no running / queue): brain-kit sees a send
        # that landed, never one that did not, so it does not send it again by itself
        return put("running", "people", "none",
                   "不知道接手消息送到运行机没有：桥每轮看一下它的会话，看到了就接着做；一直这样就要人去 KiroCrew 看一下")
    if "ready" in latest:       # accepted, its session done, and its MR told so (team/runwatch.py)
        return put("to_merge", "people", "merge", merge_text(str(row.get("owner") or "人")), where="mr",
                   since=latest["ready"].get("at"))
    if open_d:
        d = open_d[-1]
        since = lean_view.epoch(d.get("created"))
        if d.get("kind") == "acceptance":
            return put("acceptance", "product", "accept", mr_ask("product", "验收", d["id"], approval=True),
                       where="mr", since=since)
        # who answers: the decision's ask, else the question park.json asks it about (as a person's row says it); the
        # owner is named here, never 你 (the runner's page has no reader to be the owner)
        ask = str(d.get("ask") or (park.get("ask") if park_waiting(park) else "") or "")
        who = ASK_WHO.get(ask, "people")
        who = "people" if who == "you" else who
        return put("parked", who, "answer", mr_ask(who, KIND_LABEL.get(str(d.get("kind")), str(d.get("kind"))), d["id"],
                                                   approval=bool(d.get("lean_request")),
                                                   owner=row.get("owner") if ask == "owner" else None),
                   where="mr", since=since)
    if posting:
        return put("parked", "bridge", "none", "运行机停下来问人了：等桥把问题贴到 MR 上")
    last = mine[-1] if mine else None
    if last and last.get("state") in STUCK_DECISION and (park is None or park_waiting(park)) and \
            (not run_row.get("last_sha") or not last.get("sha") or last["sha"] == run_row["last_sha"]):
        return put("parked", "people", "answer", STUCK_DECISION[last["state"]] % last["id"], where="mr")
    answered = [d for d in mine if d.get("state") in ("answered", "delivered", "delivery_unknown")]
    if park_waiting(park) and answered and answered[-1] is last and asked_from(answered[-1], park_sha):
        # brain-kit 0d52e97's `answered`: the bridge has the answer, park.json still waits
        at = lean_view.epoch(answered[-1].get("updated") or answered[-1].get("created"))
        who, text = answered_text(answered[-1]["state"], at, now, stall_s, session)
        return put("parked", who, "none", text % answered[-1]["id"], since=at)
    if park_waiting(park):
        if "nobody" in latest:
            return put("parked", "people", "none", latest["nobody"]["text"], since=latest["nobody"].get("at"))
        return put("parked", "bridge", "none", "运行机停下来问人了：等桥把问题贴到 MR 上")
    for k in ("stopped", "ended", "ci_red", "ci_person", "ci_wait", "gaveup"):
        if k in latest:
            return put("running", NOTICE_KIND.get({"ci_red": "ciheld-red", "ci_person": "ciheld-person",
                                                   "ci_wait": "ciheld"}.get(k, k), ("", "runner", ""))[1], "none",
                       latest[k]["text"], since=latest[k].get("at"))
    return put("running", "runner", "none", "运行机在跑")


def asked_from(d: Mapping[str, Any], park_sha: str | None) -> bool:
    """The bridge asked decision *d* from the park.json whose sha256 is *park_sha* (brain-kit's park_hash); either
    one unknown: taken as so."""
    return not park_sha or not d.get("park_hash") or d["park_hash"] == park_sha


def runner_takes(f: dict[str, Any] | None, row: dict[str, Any] | None, runner_row: dict[str, Any]) -> bool:
    """Team mode lists each requirement once. One the runner's ledger has a run of is the runner's (its facts win:
    this machine's row is what it saw last), unless this machine's run of it is not the runner's (on_runner: never
    handed over, or taken back), or its run is over by both counts (merged or closed): then its repo's row reads the
    merge, the 14 days after it and the write-back into the Brain, which the ledger does not."""
    if f is None or row is None:
        return True
    run = f.get("run") or {}
    if run and not on_runner(run):
        return False
    ended = ("merged", "closed")
    return not (runner_row["state"] in ended and row["state"] in ended)


def path_base(spec: str) -> str:
    """The folder (or file) an expected path is about, brain-kit's rule (common.path_base): a glob (*, ?, [) is the
    folder before its first wildcard ('' at the top: the whole repo), since Lean's globs match below it; brain split
    writes each unit's Paths as globs."""
    s = str(spec or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    cut = min([s.find(c) for c in "*?[" if c in s] or [-1])
    if cut >= 0:
        s = s[:cut]
        s = s[:s.rfind("/")] if "/" in s else ""
    return s.strip("/")


def _covers(x: str, y: str) -> bool:
    """Could one file be under both bases (brain-kit's paths_overlap)?"""
    return not x or not y or x == y or x.startswith(y + "/") or y.startswith(x + "/")


def _paths_of(r: dict[str, Any]) -> str | None:
    """The repo a row's expected paths are in: a runner row's is its home, unknown (None) when this machine does not
    list that project."""
    return r.get("home") if r["repo"] == "runner" else r["repo"]


def overlap_pairs(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any], list[str]]]:
    """(row, row, the first one's paths they share, as written) for each two open requirements of one repo whose
    expected paths could hold the same file (path_base), as the bridge warns; each pair once, in the rows' order."""
    live = [r for r in rows if r["state"] in OPEN_STATES and r["expected_paths"] and _paths_of(r)]
    out = []
    for i, a in enumerate(live):
        mine = [(p.rstrip("/"), path_base(p)) for p in a["expected_paths"] if p]
        for b in live[i + 1:]:
            if _paths_of(a) != _paths_of(b) or a["key"] == b["key"]:
                continue
            theirs = [path_base(p) for p in b["expected_paths"] if p]
            both = sorted({said for said, x in mine for y in theirs if _covers(x, y)})
            if both:
                out.append((a, b, both))
    return out


def own_rows(rows: list[dict[str, Any]], me: dict[str, str | None]) -> list[dict[str, Any]]:
    """A person's 交付总览 (a personal install): their own requirements (*me*: repo id -> who they are there), the ones
    nobody owns yet (a claim filed for anyone, a small requirement nobody took: whoever starts one has it), and the
    small requirements of their big ones, whoever builds them (its parts). A repo where the app cannot tell who they are
    keeps every row: the page says it cannot tell. Everyone's requirements are the 团队运行机 tab's (状态中转)."""
    def mine(r: dict[str, Any]) -> bool:
        return r.get("owner") == me.get(r["repo"])
    big = {(r["repo"], r["key"]) for r in rows
           if me.get(r["repo"]) and mine(r) and (r.get("family") or {}).get("role") == "parent"}
    return [r for r in rows if not me.get(r["repo"]) or not r.get("owner") or mine(r)
            or ((r.get("family") or {}).get("role") == "child" and (r["repo"], (r.get("family") or {}).get("parent")) in big)]


def overlaps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The overlapping pairs as 交付总览 lists them, each row told the keys it shares a path with (its ``overlap``)."""
    out = []
    for a, b, both in overlap_pairs(rows):
        out.append({"keys": [a["key"], b["key"]], "paths": both[:10]})
        a["overlap"].append(b["key"])
        b["overlap"].append(a["key"])
    return out


ANSWERED = ("answered", "delivered", "delivery_unknown", "refused")   # brain-kit's states of a question answered


def questions_asked(f: dict[str, Any], mr: dict[str, Any] | None) -> dict[str, int]:
    """Person mode: the questions a requirement stopped and asked a person, {asked, answered, delivered}: the bridge's
    D-n on its MR once the runner has it (on_runner; one not posted, or that could not be asked, is not counted), else
    its local park.json."""
    out = {"asked": 0, "answered": 0, "delivered": 0}
    if on_runner(f.get("run")):
        for q in (mr or {}).get("questions") or []:
            if q.get("state") in ("invalid",) + NOT_POSTED:
                continue
            out["asked"] += 1
            out["answered"] += q.get("state") in ANSWERED
            out["delivered"] += q.get("state") == "delivered"
    elif isinstance(f.get("park"), dict) and not f["park"].get("invalid"):
        out["asked"] += 1
        out["answered"] += f["park"].get("status") == "answered"
    return out


def ledger_questions(decisions: list[dict[str, Any]]) -> dict[str, int]:
    """Team mode: the questions the runner's ledger asked people about a run, {asked, answered, delivered}, as
    questions_asked counts a person's run's on its MR: one not posted (yet), or that could not be asked, is not."""
    on_mr = [d for d in decisions if d.get("state") != "invalid" and d.get("state") not in NOT_POSTED]
    return {"asked": len(on_mr), "answered": sum(d.get("state") in ANSWERED for d in on_mr),
            "delivered": sum(d.get("state") == "delivered" for d in on_mr)}


def category(d: dict[str, Any]) -> str:
    """Who settled a decisions.md row (the app's fallback for brainkit.evaluate's funnel, the same order)."""
    if d.get("by") in ("person", "bridge"):
        return "person"
    if d.get("by") in ("check", "brain", "unclassified"):
        return d["by"]
    if d.get("cites"):
        return "brain"
    if d.get("by") == "agent":
        return "agent"
    return "unknown"


def funnel_app(decisions: list[dict[str, Any]], questions: dict[str, int]) -> dict[str, Any]:
    """*decisions*: detail.decisions rows, each with the "key" of its requirement."""
    counts = {c: 0 for c in CAT_ORDER}
    unclassified = []
    for d in decisions:
        c = category(d)
        counts[c] += 1
        if c == "unclassified":
            unclassified.append({"key": str(d.get("key") or ""), "id": str(d.get("id") or ""),
                                 "src": str(d.get("src") or "")})
    return {"source": "app", "total": sum(counts.values()),
            "rows": [{"id": c, "label": CAT_LABEL[c], "count": counts[c]} for c in CAT_ORDER],
            "questions": {"asked": int(questions.get("asked", 0)), "answered": int(questions.get("answered", 0)),
                          "delivered": int(questions.get("delivered", 0))},
            "unclassified": unclassified}


def _call(fn: Any, *args: Any, **kw: Any) -> Any:
    """Call a brain-kit function that is still growing with only the keyword arguments it takes."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args, **kw)
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kw)
    return fn(*args, **{k: v for k, v in kw.items() if k in params})


def _pair(x: Any) -> list[int] | None:
    if isinstance(x, (list, tuple)) and len(x) == 2 and all(isinstance(v, (int, float)) for v in x):
        return [int(x[0]), int(x[1])]
    return None


NO_EVALUATE = "这个 brain-kit 还没有交付评估：在设置里换新一点的 brain-kit"
REPEAT_RULE = "同样的纠正又出现的次数 ÷ 全部纠正（越低越好）"
# how brainkit.evaluate counts each number (its eval.md and its own rule texts), said in words
METRIC_RULE = {
    "autonomy": "交接以后没有人插手就合并的需求 ÷ 交接过、已经合并的需求（批准、验收这些必经的审批不算插手）",
    "delivery": "一次通过验收、合并后 14 天里没有回滚也没有修补的需求 ÷ 合并满 14 天的需求",
    "judgment": "人做的事里落在判断点的（批准、退回、回答停下来问的问题）÷ 人做的全部",
    "credits_per_success": "做完的需求花的 credits 合计 ÷ 正确交付的需求数（只用来看，不设上限）",
}


def evaluate(repo_path: str, cfg: dict[str, Any], ref: str | None, credits: dict[str, Any] | None,
             ledger_path: str | None = None, vouchers_dir: str | None = None,
             deploys: Any = None) -> tuple[dict[str, Any], dict | None]:
    """(EvalView, the funnel from brainkit.evaluate or None). Without the module: available false. *deploys*: the
    brainkit.deploys Source its traces and its 部署 numbers read the deploys from (deploys_view.Clients)."""
    view = {"available": False, "error": "", "raw": "", "ref": ref, "metrics": [], "queue": [], "skipped": [],
            "notes": [], "note_rows": [], "families": []}
    if not bk.has("evaluate"):
        view["error"] = NO_EVALUATE
        view["raw"] = str(bk.info()["module_errors"].get("evaluate") or "")[:2000]
        return view, None
    ev = bk.m("evaluate")
    try:
        data = _call(ev.collect, repo_path, cfg, ref=ref, credits=credits, ledger_path=ledger_path,
                     vouchers_dir=vouchers_dir, **({"deploys": deploys} if deploys is not None else {}))
    except Exception as exc:  # noqa: BLE001 - a module still being written must not break the overview
        view["error"], view["raw"] = "交付评估没算成：brain-kit 的原话在细节里", str(exc)[:2000]
        return view, None
    if not isinstance(data, dict):
        view["error"], view["raw"] = "交付评估的结果读不懂：brain-kit 的原话在细节里", repr(data)[:2000]
        return view, None

    def val(k: str) -> Any:
        v = data.get(k)
        return _pair(v.get("value")) if isinstance(v, dict) else _pair(v)

    cost = data.get("cost") if isinstance(data.get("cost"), dict) else {}
    stale = data.get("staleness") if isinstance(data.get("staleness"), dict) else {}
    view["metrics"] = [
        {"id": "autonomy", "label": "自主度", "value": val("autonomy"), "rule": METRIC_RULE["autonomy"]},
        {"id": "delivery", "label": "交付正确率", "value": val("delivery"), "rule": METRIC_RULE["delivery"]},
        {"id": "judgment", "label": "介入落在判断点", "value": val("judgment"), "rule": METRIC_RULE["judgment"]},
        {"id": "repeat_rate", "label": "重复纠正率", "value": _pair(data.get("repeat_rate")),
         "rule": REPEAT_RULE},
        {"id": "useful", "label": "知识有用率", "value": _pair(data.get("useful")),
         "rule": "已经合并进默认分支的需求引用过的条目 ÷ Brain 里现有的条目（还在分支上、没合并的需求引用的不算）"},
        {"id": "staleness", "label": "过时与冲突", "value": stale.get("total") if isinstance(stale.get("total"), int)
         else None, "rule": "过时引用 + 同名术语 + 本期覆盖或撤回"},
        {"id": "credits_per_success", "label": "每个正确交付的 credits",
         "value": cost.get("per_success") if isinstance(cost.get("per_success"), (int, float)) else None,
         "rule": METRIC_RULE["credits_per_success"]},
    ] + deploys_view.metrics(data.get("deploys"))
    queue = []
    for q in data.get("review_queue") or []:
        if isinstance(q, dict) and q.get("key"):
            rs = [r if isinstance(r, dict) else {"text": r} for r in q.get("reasons") or []][:10]
            queue.append({"key": str(q["key"]), "intent": q.get("intent"), "reasons": [eval_reason(r)[:200] for r in rs],
                          "todo": "；".join(dict.fromkeys(QUEUE_TODO.get(str(r.get("rule") or ""), QUEUE_TODO[""])
                                                         for r in rs))})
    skipped = [{"key": str(x.get("key") or ""), "why": skip_why(x), "raw": str(x.get("why") or "")[:300]}
               for x in data.get("skipped") or [] if isinstance(x, dict)][:50]
    d = data.get("delivery") if isinstance(data.get("delivery"), dict) else {}
    wrong_open = [str(k) for k in d.get("wrong_open") or []]
    # brain-kit 72b278e: a run whose acceptance was rejected waits for its merge and 14 days like a merged one
    # (autonomy.runs[].correct "wrong_open"); the merged ones are in wrong_open already
    a = data.get("autonomy") if isinstance(data.get("autonomy"), dict) else {}
    unmerged = sorted({str(r["key"]) for r in a.get("runs") or [] if isinstance(r, dict) and r.get("key")
                       and r.get("correct") == "wrong_open"} - set(wrong_open))
    rows = eval_notes(cost.get("note"), wrong_open, unmerged) + deploys_view.notes(data.get("deploys"),
                                                                                  d.get("unknown_after_merge"))
    view.update(available=True, queue=queue, ref=data.get("ref") or ref, skipped=skipped,
                notes=[x["text"] for x in rows], note_rows=rows, families=family_rows(data))
    view["_cto"] = cto_part(data)   # the 交付总览's numbers (the service takes it out before the page gets the view)
    f = data.get("funnel") if isinstance(data.get("funnel"), dict) else None
    funnel = None
    if f and isinstance(f.get("counts"), dict):
        counts = f["counts"]
        cats = [c for c in CAT_ORDER if c in counts] + [c for c in counts if c not in CAT_ORDER]
        funnel = {"source": "evaluate", "total": int(f.get("total") or 0),
                  "rows": [{"id": c, "label": CAT_LABEL.get(c, c), "count": int(counts[c] or 0)} for c in cats],
                  "questions": {"asked": 0, "answered": 0, "delivered": 0},
                  "unclassified": [{"key": str(x.get("key") or ""), "id": str(x.get("id") or ""),
                                    "src": str(x.get("src") or "")}
                                   for x in f.get("unclassified") or [] if isinstance(x, dict)][:100]}
    return view, funnel


def flow_stage(row: dict[str, Any]) -> str | None:
    """The column of 需求流动 a requirement is in, in 交付总览's words (FLOW_STAGES; ui/src/cto/Flow.tsx colOf, held to
    the same cases by ui/src/test/stage-cases.json): its state first (a hand-over, refused or not, is 交给运行机 whatever
    Lean's stage), else Lean's stage by its AI-DLC number: 需求 before 2.6 应用设计, 设计 before 3.5 代码生成, 构建 before
    ✓ 发布, then 发布 · 验收. A small requirement is in 构建 until it is handed over, a split big one in 构建 while its
    small ones are built. A fast run (its flow has no Lean intent) is in 构建 until its MR is open, then in 发布 · 验收,
    where people review and merge it. None for one closed or merged into its big one."""
    st = row["state"]
    if st in ("closed", "merged_into_parent"):
        return None
    if st == "merged":
        return "已合并"
    if row.get("flow") and not row["flow"]["intent"]:
        return "发布 · 验收" if row.get("mr") else "构建"
    if st in ("acceptance", "to_merge"):
        return "发布 · 验收"
    if st == "unclaimed":
        return "构建"
    n = str((row.get("lean") or {}).get("stage_n") or "")
    fam = row.get("family") or {}
    runner = st in RUNNER_STATES or (st == "parked" and (row.get("mr") is not None or bool(row.get("run_ids"))))
    if fam.get("role") == "child" and not runner:
        return "构建"
    if runner and not row.get("local_only"):
        return "交给运行机"
    if n == "✓" or n.startswith("4."):
        return "发布 · 验收"
    if fam.get("role") == "parent":
        return "发布 · 验收" if fam.get("family_state") == "ready_to_release" else "构建"
    try:
        at = float(n) if n else 0.0
    except ValueError:      # a number Lean's table does not have: past every bound, as Number() makes it NaN
        at = float("nan")
    if st == "claimed" or at < 2.6:
        return "需求"
    return "设计" if at < 3.5 else "构建"


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Every state, zeros included (the page draws a chip per state)."""
    out: dict[str, int] = {k: 0 for k in STATE_LABEL}
    for r in rows:
        out[r["state"]] = out.get(r["state"], 0) + 1
    return out


def updated_at(f: dict[str, Any], slot: dict[str, Any] | None) -> float | None:
    ats = [f.get("tip_at")] + [e.get("_at") for e in (f.get("events") or [])[-3:]]
    if slot:
        ats.append(slot.get("last_activity"))
    ats = [a for a in ats if isinstance(a, (int, float))]
    return max(ats) if ats else None


def now() -> float:
    return time.time()


# ---------------------------------------------------------------- the 交付总览's three numbers (the CTO 视图's)

# a handed-over run whose eval state ends it without a delivery (brain-kit evaluate.ENDED, 0d52e97)
ENDED = ("failed", "closed")
ACT_LABEL = {"approval": "批准", "rejection": "退回", "answer": "回答问题", "approval_refused": "批准的那一行没被接受",
             "push_after_handover": "交接后推代码", "allow_test_change": "允许改验收测试",
             # brain-kit 0d52e97: a handed-over run that ended without delivering is never autonomous
             "runner_failed": "运行机没能开始", "closed_unmerged": "MR 关了没合并"}
# brain-kit's eval states of a run (evaluate.STATE_LABEL, 0d52e97), its families' and its deliveries', in the app's
# words; a state the app does not know yet in brain-kit's own words
EVAL_STATE = {"merged": "已合并", "accepted": "验收过了、没合并", "waiting": "在等回答",
              "answered": "有了回答、运行机没接着做", "open": "进行中", "closed": "MR 关了（没合并）", "failed": "运行机失败",
              "unknown": "派单结果不明", "merged_not_here": "桥说已合并（这台机器的默认分支上还没有）",
              "not_readable": "读不到（只有桥上的记录）", "unreadable": "开工记录读不了", "merged_into_parent": "已合进大需求"}
EVAL_FAMILY = {"in_progress": "小需求在做", "ready_to_release": "小需求都合进了，等发布"}
EVAL_DELIVERY = {"correct": "对", "wrong": "不对", "pending": "14 天未满", "wrong_open": "有问题（14 天未满）",
                 "unknown": "没有验收记录", "open": "还没合并", "closed": "没合并",
                 "merged_not_here": "桥说合并了（这里读不到合并，对不对不知道）"}


def eval_words(name: str, mine: dict[str, str]) -> dict[str, str]:
    """The app's table of words over brain-kit's own (evaluate.STATE_LABEL …): brain-kit's for a value the app does
    not know."""
    got = getattr(bk.m("evaluate"), name, None) if bk.has("evaluate") else None
    return {**{str(k): str(v) for k, v in got.items()}, **mine} if isinstance(got, dict) else dict(mine)


def state_label(state: Any) -> str:
    """An eval state (or a family's) in words; another value as it is."""
    s = str(state or "")
    words = eval_words("STATE_LABEL", EVAL_STATE)
    words.update({k: v for k, v in eval_words("FAMILY_LABEL", EVAL_FAMILY).items() if k not in words})
    return words.get(s, s)


def delivery_label(delivery: Any) -> str:
    d = str(delivery or "")
    return eval_words("DELIVERY_LABEL", EVAL_DELIVERY).get(d, d)


def family_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """brain-kit's eval ``families`` (0d52e97): one row per big requirement split into small ones; [] without. Since
    1238919 (R1-89) ``total`` counts the small ones not closed, those not started included, as `brain intent list`
    does; ``not_started`` and ``closed`` name them (absent before)."""
    out = []
    for x in data.get("families") or []:
        if not isinstance(x, dict) or not x.get("key"):
            continue
        j = _pair(x.get("judgment")) or [0, 0]
        c = x.get("credits")
        out.append({"key": str(x["key"]), "repo": "", "children": [str(k) for k in x.get("children") or []][:50],
                    "merged": int(x.get("merged") or 0), "total": int(x.get("total") or 0),
                    "not_started": [str(k) for k in x.get("not_started") or [] if isinstance(k, str)][:50],
                    "closed": [str(k) for k in x.get("closed") or [] if isinstance(k, str)][:50],
                    "state": str(x.get("state") or ""), "state_label": state_label(x.get("state")),
                    "at_points": j[0], "outside": j[1], "questions": int(x.get("questions") or 0),
                    "credits": round(float(c), 2) if isinstance(c, (int, float)) and not isinstance(c, bool) else None})
    return out[:100]


def act_label(kind: str) -> str:
    """A person's act in brain-kit's words (trace humans[].kind), in Chinese."""
    k = str(kind or "")
    if k.startswith("platform_"):
        return "平台上的手动操作"
    return ACT_LABEL.get(k, k or "别的")


def acts_in_words(text: str) -> str:
    """brain-kit's act kinds in brackets (「判断点之外有人介入 2 次（push_after_handover）」) in words."""
    return re.sub(r"[（(]([a-z_]+(?:[、,，][a-z_]+)*)[）)]",
                  lambda m: "（%s）" % "、".join(act_label(k) for k in re.split(r"[、,，]", m.group(1))), text)


# brain-kit's review-queue reasons (evaluate.py) whose words carry code names, by their rule, said again; the rest keep
# brain-kit's Chinese with its act kinds in words
STUCK_ON = (("run 没接着做（park.json 还在等：去 KiroCrew 看 slot）", "运行机没接着做（它的问题还在等：去 KiroCrew 看一下它的会话）"),
            ("桥不知道送到没有（看桥的日志和 KiroCrew 的 slot）", "桥不知道回答送到没有（看桥的日志和 KiroCrew 里它的会话）"))


# what to do about a run on brain-kit's review queue (evaluate.review_reasons / open_reasons), by its rule
QUEUE_TODO = {
    "stuck": "打开它的运行过程，看它停在哪一步、在等谁，请那个人接着做；不做了就关掉它",
    "closed_unmerged": "确认它是不做了；还要做的话，在开需求里重新认领",
    "runner_failed": "请运行机负责人看一下运行机的记录，修好再交接一次",
    "state_unknown": "去 KiroCrew 看一下它的会话：没收到就再交接一次",
    "merge_not_here": "点上面的「从远端取最新」",
    "question_problem": "打开它的需求现状，看是哪个问题，在 MR 上重新回答，或者请运行机负责人看一下",
    "not_readable": "点上面的「从远端取最新」再看；还读不到就请运行机负责人看一下",
    "acceptance_rejected": "打开运行过程看产品为什么退回；学到的在合并以后回写 Brain，下次就不会再犯",
    "reverted_or_hotfixed": "看看合并以后为什么要回滚或修补，学到的回写 Brain",
    "verify_fail_rounds": "看看自动检查为什么老是没过：是检查的问题就修检查，不是就把原因写进 Brain",
    "repeat_corrections": "同一个纠正又来了：把它回写进 Brain，下次 AI 就照着做",
    "stale_citations": "在 Brain 里看看那一条是不是该换成新的",
    "outside_judgment": "看看为什么要在判断点之外插手：能写进 Brain 或检查里的，下次就不用人插手",
    "cost_outlier": "回放一遍看钱花在哪：会话绕了远路，或者需求太大，下次拆小一点",
    "": "打开它的运行过程看一遍",
}


def eval_reason(r: Any) -> str:
    """One reason brain-kit's review queue gives for a run, in words."""
    if not isinstance(r, dict):
        r = {"text": r}
    rule, text = str(r.get("rule") or ""), str(r.get("text") or "")
    if rule == "verify_fail_rounds":
        m = re.match(r"verify 失败 (\d+) 次（≥(\d+)）", text)
        return "自动检查没过 %s 次（%s 次就要人看一眼）" % m.groups() if m else "自动检查没过好几次"
    if rule == "state_unknown":     # what to do is the queue item's todo (QUEUE_TODO), not said twice
        return "不知道运行机收没收到这次派单"
    if rule == "runner_failed":
        return "运行机没能开始做它（工作区没建成）"
    if rule == "merge_not_here":
        return "桥说 MR 合并了，这台机器的默认分支上还没有"
    if rule == "question_problem":
        text = re.sub(r"（[a-z_]+）", "", text)
    if rule == "stuck":   # its last activity as a moment, not an ISO time
        text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", lambda m: time.strftime(
            "%m-%d %H:%M", time.localtime(lean_view.epoch(m.group(0)) or 0)), text)
    for was, now in STUCK_ON:
        text = text.replace(was, now)
    return acts_in_words(text.replace("驳回", "退回"))     # the board's and 需求现状's word for a rejection


def skip_why(x: dict[str, Any]) -> str:
    """Why brain-kit could not read a run (evaluate's skipped), in words; its own words go under 细节."""
    why = str(x.get("why") or "")
    if x.get("state") == "not_readable":
        return "运行机上有它，这台机器读不到它的记录：从远端取最新再看"
    if "run.json" in why:
        return "它的开工记录读不了"
    if re.search(r"[A-Za-z]{4,}", why):
        return "读它的记录时出错了"
    return why[:300]


def eval_note(text: str, todo: str, raw: str = "") -> dict[str, str]:
    return {"text": text, "todo": todo, "raw": raw}


def eval_notes(cost_note: Any, wrong_open: list[str], unmerged: list[str]) -> list[dict[str, str]]:
    """brain-kit's notes on the numbers, each in words with what to do (EvalNote); its own words under 细节."""
    out = []
    if cost_note:
        raw = str(cost_note)[:300]
        m = re.search(r"只有一条记录，却有 (\d+) 个需求", raw)
        out.append(eval_note("花费只有一个总数，却有 %s 个需求：分不出是谁的，没有算给任何一个" % m.group(1), "在这个 app 里开会话做需求，"
                             "花费就按需求分开记，下一次评估会算进来", raw) if m else
                   eval_note(raw, "看细节里的原话", raw))
    if wrong_open:
        out.append(eval_note("已知有问题、14 天还没满（满了再算进交付正确率）：%s" % "、".join(wrong_open[:20]),
                             "不用管：满 14 天会自动算进去；要看是什么问题，点开需求"))
    if unmerged:
        out.append(eval_note("已知有问题、还没合并（验收被退回过；合并满 14 天才算进自主度）：%s" % "、".join(unmerged[:20]),
                             "改好再请产品验收；合并满 14 天会自动算进来"))
    return out


def cto_part(data: dict[str, Any]) -> dict[str, Any]:
    """One repo's part of the numbers, from brainkit.evaluate's data: each run (how it went, what a person did, its
    credits, its merge), autonomy's [unattended, judged] and judgment's acts; and run by run (*acts*, *decided*: by
    key) the acts by kind and who settled its decisions (brain-kit's evaluate.category), so a person's own runs add up
    the way brain-kit adds up the repo's."""
    a = data.get("autonomy") if isinstance(data.get("autonomy"), dict) else {}
    rows = {str(r.get("key")): r for r in a.get("runs") or [] if isinstance(r, dict) and r.get("key")}
    # brain-kit 0d52e97: each run of the batch with its state, a split child's parent, what blocks its autonomy
    batch = {str(b.get("key")): b for b in data.get("batch") or [] if isinstance(b, dict) and b.get("key")}
    settled = getattr(bk.m("evaluate"), "category", None) if bk.has("evaluate") else None
    runs, acts, decided = [], {}, {}
    for t in data.get("traces") or []:
        if not isinstance(t, dict) or not t.get("key"):
            continue
        key = str(t["key"])
        r = rows.get(key) or {}
        b = batch.get(key) or {}
        o = t.get("outcome") if isinstance(t.get("outcome"), dict) else {}
        handed = bool((o.get("handed_over") or {}).get("value"))
        st = r.get("status")
        merged_at = lean_view.epoch(((o.get("merged_at") or {}).get("value")))
        landed = bool(merged_at) or b.get("state") in ("merged", "merged_into_parent")
        if handed and (b.get("state") in ENDED or st in ENDED):
            how = "ended"           # handed over, ended without a delivery: the runner failed, or the MR was closed
        elif not handed or st == "local only":
            # 本机做完 is a merged one (a small one: into its big one's branch); one still on its branch: 还没评
            how = "local" if landed else "pending"
        elif st == "counted":
            how = "unattended" if r.get("autonomous") and r.get("correct") == "correct" else "people"
        else:
            how = "pending"
        humans = [h for h in t.get("humans") or [] if isinstance(h, dict)]
        acts[key] = [(act_label(str(h.get("kind") or "")), bool(h.get("judgment_point"))) for h in humans]
        decided[key] = {}
        for d in t.get("decisions") or [] if settled else []:
            c = settled(d)      # brain-kit's funnel ran it over these very decisions
            if c:
                decided[key][c] = decided[key].get(c, 0) + 1
        beyond = sorted({act_label(str(x).split(" ", 1)[0]) for x in (r.get("beyond") or []) + (b.get("beyond") or [])})
        cost = t.get("cost") if isinstance(t.get("cost"), dict) else {}
        c = cost.get("credits")
        fam = t.get("family") if isinstance(t.get("family"), dict) else {}
        runs.append({"key": key, "repo": "", "how": how, "beyond": beyond,
                     "at_points": sum(1 for h in humans if h.get("judgment_point")),
                     "outside": sum(1 for h in humans if not h.get("judgment_point")),
                     "credits": round(float(c), 2) if isinstance(c, (int, float)) and not isinstance(c, bool) else None,
                     "merged_at": merged_at,
                     "state": str(b["state"]) if b.get("state") else None,
                     # 1238919 (R1-89): a small one whose claim was closed is `closed` too, closed_by "claim"
                     "state_label": ("需求关了（没合并）" if b.get("closed_by") == "claim" else state_label(b.get("state")))
                     if b.get("state") else "",
                     "stuck": b["stuck"] if isinstance(b.get("stuck"), bool) else None,
                     "delivery": str(b["delivery"]) if b.get("delivery") else None,
                     "delivery_label": delivery_label(b.get("delivery")) if b.get("delivery") else "",
                     "parent": str(b.get("parent") or fam.get("parent") or "") or None})
    j = data.get("judgment") if isinstance(data.get("judgment"), dict) else {}
    kinds: dict[tuple, int] = {}
    for k, n in (j.get("by_kind") or {}).items():
        point = "（判断点）" in str(k)
        kind = str(k).split("（", 1)[0]
        kinds[(act_label(kind), point)] = kinds.get((act_label(kind), point), 0) + int(n or 0)
    cost = data.get("cost") if isinstance(data.get("cost"), dict) else {}
    return {"unattended": _pair(a.get("value")), "judgment": _pair(j.get("value")),
            "kinds": [{"label": lab, "n": n, "point": pt} for (lab, pt), n in sorted(kinds.items(), key=lambda kv: (not kv[0][1], -kv[1]))],
            "runs": runs, "acts": acts, "decided": decided, "ref": data.get("ref"),
            # what 每个正确交付的 credits is made of, so several repos add up (an average does not)
            "credits_total": cost.get("credits_total") if isinstance(cost.get("credits_total"), (int, float)) else None,
            "correct": cost.get("correct_deliveries") if isinstance(cost.get("correct_deliveries"), int) else None,
            "lead_hours": deploys_view.lead_hours(data.get("deploys"))}


def _week(t: float) -> str:
    d = date(1970, 1, 1) + timedelta(seconds=t)
    return (d - timedelta(days=d.weekday())).isoformat()


def branch_words(refs: list[tuple[str, str | None]]) -> str | None:
    """[(repo name, the ref read)] in words: 「main 分支」, 「远端的 main 分支」, 「各仓库的 main 分支」,
    「demo 的 main 分支、oms-brain 的 master 分支」 (never refs/heads/…)."""
    def word(ref: str) -> tuple[str, str]:
        for pre, where in (("refs/remotes/origin/", "远端的 "), ("origin/", "远端的 "), ("refs/heads/", "")):
            if ref.startswith(pre):
                return where, "%s 分支" % ref[len(pre):]
        return "", "%s 分支" % ref

    def of(whose: str, w: tuple[str, str]) -> str:
        return "%s%s%s" % (whose, w[0] if w[0] else "的 ", w[1]) if whose else w[0] + w[1]
    got = [(name, word(ref)) for name, ref in refs if ref]
    if not got:
        return None
    if len(got) == 1:
        return of("", got[0][1])
    if len({w for _, w in got}) == 1:
        return of("各仓库", got[0][1])
    return "、".join(of(name + " ", w) for name, w in got)


def cto_credits(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """每个需求的 credits over the rows that have some: per requirement, the total, how many; *cut*: how many of those
    leave something out (credits_whole false: service._req_credits), so the numbers are at least these."""
    with_c = [r for r in rows if isinstance(r.get("credits"), (int, float)) and r.get("credits")]
    total = round(sum(float(r["credits"]) for r in with_c), 1) if with_c else None
    return {"per_req": round(total / len(with_c), 1) if with_c else None, "total": total, "reqs": len(with_c),
            "cut": sum(1 for r in with_c if r.get("credits_whole") is False)}


def cto_numbers(parts: list[tuple[str, dict[str, Any]]], rows: list[dict[str, Any]], *, available: bool, now: float,
                weeks: int = 12, names: dict[str, str] | None = None, local_repos: int = 0,
                repos: int = 0, mine: set[tuple[str, str]] | None = None) -> dict[str, Any]:
    """CtoNumbers for the page: the repos' parts added up; credits per requirement from the rows (the sessions this
    app opened); the merges of the last *weeks* weeks, by how they went. Without brainkit.evaluate: the rows only.
    *names*: repo id -> name (the ref is said with it); *local_repos* of *repos* are done only on this machine.
    *mine*: (repo id, key) of the requirements a person's 交付总览 lists: every number counts those runs alone, added up
    run by run the way brain-kit adds up a repo's (a run it judged unattended or not, its acts at and outside the
    judgment points, by kind), so a number and the list it filters agree."""
    runs = []
    for rid, p in parts:
        for r in p.get("runs") or []:
            if mine is None or (rid, r["key"]) in mine:
                runs.append(dict(r, repo=rid))
    if mine is None:
        pairs = [p["unattended"] for _, p in parts if p.get("unattended")]
        unattended = [sum(x[0] for x in pairs), sum(x[1] for x in pairs)] if pairs else None
        js = [p["judgment"] for _, p in parts if p.get("judgment")]
        judged = (sum(x[0] for x in js), sum(x[1] for x in js)) if js else None
        acts = [(k["label"], k["point"], int(k["n"])) for _, p in parts for k in p.get("kinds") or []]
    else:
        counted = [r for r in runs if r["how"] in ("unattended", "people")]
        unattended = [sum(r["how"] == "unattended" for r in counted), len(counted)] \
            if any(p.get("unattended") for _, p in parts) else None
        judged = (sum(r["at_points"] for r in runs), sum(r["at_points"] + r["outside"] for r in runs)) \
            if any(p.get("judgment") for _, p in parts) else None
        acts = [(lab, pt, 1) for rid, p in parts for key, did in (p.get("acts") or {}).items() if (rid, key) in mine
                for lab, pt in did]
    kinds: dict[tuple, int] = {}
    for lab, pt, n in acts:
        kinds[(lab, pt)] = kinds.get((lab, pt), 0) + n
    stepped = None
    if judged is not None:
        at_points, all_ = judged
        stepped = {"at_points": at_points, "outside": max(0, all_ - at_points),
                   "kinds": [{"label": lab, "n": n, "point": pt} for (lab, pt), n in
                             sorted(kinds.items(), key=lambda kv: (not kv[0][1], -kv[1]))]}
    credits = cto_credits(rows)
    # the weekly merges: a run brain-kit judged says how it went; a merged row it did not judge is counted as pending
    first = _week(now) if now else ""
    starts = []
    if first:
        y, m, d = (int(x) for x in first.split("-"))
        base = time.mktime((y, m, d, 12, 0, 0, 0, 0, 0))
        starts = [_week(base - 7 * 86400 * i) for i in range(weeks - 1, -1, -1)]
    weekly = {w: {"week": w, "unattended": 0, "people": 0, "local": 0, "pending": 0} for w in starts}
    judged = set()
    for r in runs:
        if r.get("merged_at"):
            judged.add((r["repo"], r["key"]))
            w = _week(r["merged_at"])
            if w in weekly and r["how"] in weekly[w]:
                weekly[w][r["how"]] += 1
    for row in rows:
        at = (row.get("waits") or {}).get("since") or row.get("updated_at")
        if row.get("state") == "merged" and (row.get("repo"), row.get("key")) not in judged and at:
            w = _week(float(at))
            if w in weekly:
                weekly[w]["pending"] += 1
    ref = branch_words([((names or {}).get(rid, rid), p.get("ref")) for rid, p in parts])
    return {"available": bool(available and parts),
            "sentence": cto_sentence(unattended, stepped, credits, local_repos=local_repos, repos=repos),
            "ref": ref, "unattended": unattended, "stepped_in": stepped, "credits": credits, "runs": runs,
            "weekly": list(weekly.values()), "mine": mine is not None}


def own_funnel(funnel: dict[str, Any], parts: list[tuple[str, dict[str, Any]]],
               mine: set[tuple[str, str]]) -> dict[str, Any]:
    """brain-kit's funnel over a person's own requirements (*mine*, as cto_numbers takes it): who settled their runs'
    decisions, added up run by run (cto_part's decided), and the unclassified rows of theirs."""
    counts: dict[str, int] = {}
    for rid, p in parts:
        for key, cats in (p.get("decided") or {}).items():
            if (rid, key) in mine:
                for c, n in cats.items():
                    counts[c] = counts.get(c, 0) + n
    keys = {key for _, key in mine}
    out = [dict(r, count=counts.get(r["id"], 0)) for r in funnel.get("rows") or []]
    return dict(funnel, rows=out, total=sum(r["count"] for r in out),
                unclassified=[x for x in funnel.get("unclassified") or [] if x.get("key") in keys])


def cto_sentence(unattended: list[int] | None, stepped: dict[str, Any] | None, credits: dict[str, Any], *,
                 local_repos: int = 0, repos: int = 0) -> str:
    """The sentence over the three numbers, each part a whole sentence. 人介入 counts what people did on every
    requirement, on this machine too (brain-kit's judgment metric); 无人值守 only the handed-over ones."""
    parts = []
    if repos and local_repos == repos:
        parts.append("这个仓库只在本机做，不交给运行机" if repos == 1 else "这 %d 个仓库都只在本机做，不交给运行机" % repos)
    elif unattended and unattended[1]:
        parts.append("交给运行机的 %d 个需求里，%d 个交接以后没人插手就做完了" % (unattended[1], unattended[0]))
    elif unattended is not None:
        parts.append("还没有交给运行机、已经评完的需求（交接以后合并满 14 天才评）")
    if stepped is not None:
        n = stepped["at_points"] + stepped["outside"]
        parts.append("人介入了 %d 次（本机做的也算），%d 次落在判断点上" % (n, stepped["at_points"]) if n else "人还没有介入过")
    if credits.get("per_req") is not None:
        parts.append("有 credits 的 %d 个需求，平均每个 %s credits%s" % (
            credits["reqs"], credits["per_req"], "（%d 个还有没算进来的，实际更多）" % credits["cut"] if credits["cut"] else ""))
    return ("。".join(parts) + "。") if parts else "还没有可以算的数：需求合并以后，这里会说它们是怎么交付的。"
