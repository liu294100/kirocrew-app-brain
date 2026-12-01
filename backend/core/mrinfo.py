"""On a person's machine: the MR of each handed-over run, read from GitLab with the person's own token (read the way
brainkit.rest.read_token reads it: $GITLAB_TOKEN, else ~/.brain/gitlab-token, only if no one else can read the file).

What the bridge wrote on the MR is parsed back: its questions (the first line brain-kit's ``decisions.Q_HEAD_RE``
reads: ``**Q-5 · 澄清 · RUN-PAY-3-1** · 提交 <sha12> · park <hash12> · 需要 @… 回答``, or D-5 as a bridge before
brain-kit 81380eb asked it; a question of an older bridge without commit and park counts for nothing and is asked
again), their answers, stale (a new push), void (not bound to its push or park.json, or its question note deleted),
refused (the signer would not sign the answer), answered (the bridge has the answer but could not sign it this round:
it sends it later, nobody answers again) and invalid ones, and the hand-over refusal. The bridge's 「变更说明」 comment
(brain-kit 48b6b97: runs/<KEY>/MR.md posted before an acceptance question, first line ``decisions.DESC_TITLE``) is none
of these and is skipped whole: the MR.md text in it is the run's, whatever it looks like.
Only the notes of the bridge's account count when kit.json names it (``bridge_user``): a look-alike posted by a person
is not a question. The token never leaves brain-kit's GitLab client: it is not logged, stored or returned. Refreshed
in the background (``refresh``), at most every TTL_S per MR; the overview only reads the cache.

brain-kit 0d52e97 (QA rounds 3 and 4) tells the MR more, and every new note is read by its first words like the old
ones: a held reply (「D-n：GitLab 现在查不到回复有没有被别人改过…」: the answer waits, nobody replies again), an answer
whose delivery is not known (「D-n 的回答（凭证 V-…）不知道送到 run 没有」), 「收到了回答，但桥这一轮没能…」 in both its
wordings, and the run's own notes, which start with its run id: runnerd silent, runnerd retrying, the run that could
not start (it also gets the rejected label), KiroCrew not opening the session, queued, a hand-over send not known,
sends that keep failing, an acceptance question held until the head pipeline is green (running, red, or waiting for a
person), a question nobody may answer, and (769efc7) a run accepted and done that can be merged, a session told to go
on that still did not push (stopped) and one that ended its turn without a push (ended). The newest such note since
the last 「AI 已接手」 is ``runner``: {kind, text in short Chinese, raw, at}.

The same refresh reads the MR's newest pipelines (``pipelines``, parse_pipelines): one more GET with the same token, so
the 运行过程 can say a round happened because CI failed (「CI 没过 #1234」). None when they could not be read (CI off, no
access): the board then says what it said before.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any
from urllib.parse import quote

from . import bk, problems, tokens
from .constants import QUESTION_ID

TTL_S = 60.0
MAX_PIPELINES = 20     # the MR's newest pipelines read per refresh (one page)
FINISHED = ("success", "failed", "canceled", "skipped")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
# the answerer: a GitLab username (brain-kit's decisions.USER), as the bridge writes it (lower case)
DELIVERED_FMT = r"^(" + QUESTION_ID + r") 已收到 @(%s) 的回答：([A-Za-z]+)[^（(]*[（(]凭证 (V-[0-9a-f]{10})"
VOID_RE = re.compile(r"^(%s) 作废(：|（)" % QUESTION_ID)      # 作废：a new push (stale); 作废（why）: not bound (void)
REFUSED_RE = re.compile(r"^(%s) 的回答没有送回 run：签名服务不签" % QUESTION_ID)
# DecisionLoop._tell_not_signed: 「…没能签名…」, 0d52e97 also 「…没能把签好的回答存进 brain-intake…」
NOT_SIGNED_RE = re.compile(r"^(%s) 收到了回答，但桥这一轮没能" % QUESTION_ID)
# 0d52e97: GitLab GraphQL cannot say whether a reply was edited: the answer waits (not counted, not lost)
HELD_RE = re.compile(r"^(%s)：GitLab 现在查不到回复有没有被别人改过" % QUESTION_ID)
DELIVERY_UNKNOWN_RE = re.compile(r"^(%s) 的回答（凭证 (V-[0-9a-f]{10})）不知道送到 run 没有" % QUESTION_ID)
INVALID_RE = re.compile(r"^(%s) 无法发出" % QUESTION_ID)
# an item of an acceptance question's checklist (brain-kit's question_text: 「- [ ] D-7 …」, ticked 「- [x]」)
REVIEW_ITEM_RE = re.compile(r"^- \[[ xX]\] ([AD]-[1-9][0-9]{0,3}) ", re.M)
REJECT_HEAD = "AI 接手被拒"
RUN = r"(RUN-[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}-[1-9][0-9]{0,5})"
# a run accepted and done, a session told to go on that did not push, one that ended its turn without a push: as the
# run's MR notes say them here and the ledger's notices on the runner (deliveries.NOTICE_KIND)
READY_TEXT = "验收通过了，会话也做完了：MR 上说了可以合并、谁来合并"
STOPPED_TEXT = "会话停住了：桥让它接着做，它还是没推送：请负责人到 KiroCrew 看一下这个会话（工作区里可能有它没提交的改动）"
ENDED_TEXT = ("会话这一轮结束了，可是没有推送，也没有问题在等人回答：桥不会让它接着做，请负责人到 KiroCrew 看一下这个会话"
              "（工作区里可能有它没提交的改动）")
# the run's own notes (brain-kit 0d52e97 handoff.py, delivery.py, decisions.py), newest first wins: (rx, kind, text)
RUNNER_NOTES: list[tuple[re.Pattern, str, Any]] = [(re.compile(rx), kind, text) for rx, kind, text in (
    (r"^%s 还没开始：运行机（brain-runnerd）(?P<m>\d+) 分钟里没有准备好工作区" % RUN, "runnerd_silent",
     "运行机 {m} 分钟没准备好工作区，也没报错：请运行机负责人看一下 brain-runnerd（桥接着等，不用重新交接）"),
    (r"^%s 的工作区还没建成：运行机这几次都没做成" % RUN, "runnerd_retry", "运行机建工作区没成，过一会儿再试（不用做什么）"),
    (r"^%s 没能开始：(?P<why>.+?)。处理好以后" % RUN, "failed", "运行机没能开始：{why}。处理好以后在分支上重新交接"),
    (r"^%s 还没开始：KiroCrew 开会话失败" % RUN, "setup", "运行机开会话失败，桥每轮重试：一直这样就请负责人看一下 KiroCrew"),
    (r"^%s 在排队：(?P<where>.*?)已经有 (?P<n>\d+) 个 run 在跑（上限 (?P<max>\d+)）" % RUN, "queued",
     "在排队：运行机上已经有 {n} 个运行在跑（上限 {max}），有空位就开始"),
    (r"^%s 的接手消息不知道送到没有" % RUN, "send_unknown", "接手消息送没送到不清楚：桥每轮看一下会话，确认没送到才再送；一直这样就要人去 KiroCrew 看一下"),
    (r"^%s：桥把消息 \S+（(?P<what>[^）]*)）送了 (?P<n>\d+) 次" % RUN, "gaveup",
     "桥送了 {n} 次消息，运行机的会话一直没收到：桥接着送；一直不行就请负责人看一下 KiroCrew"),
    (r"^%s 的验收问题（提交 \w+）在等 MR 的流水线 #(?P<p>\d+) 跑完" % RUN, "ci_wait",
     "验收问题等流水线 #{p} 跑完才发（通过以后桥自动发）"),
    (r"^%s 的验收问题（提交 \w+）等 MR 的流水线通过才发：流水线 #(?P<p>\d+) 现在是 (?P<st>[^，,]+)" % RUN, "ci_person",
     "验收问题等流水线通过才发：流水线 #{p} 是 {st}，要有人处理（重新运行，或跑完手动的 job）"),
    (r"^%s 的验收问题（提交 \w+）没有发：流水线 #(?P<p>\d+) 没过" % RUN, "ci_red",
     "验收问题没发：流水线 #{p} 没过，运行机已经收到过多次 CI 失败：请负责人看一下"),
    (r"^%s 的问题（提交 \w+ 的 park\.json）现在发不出：没有人被配置为可以回答「(?P<kind>[^」]*)」" % RUN, "nobody",
     "问题发不出：没人能回答「{kind}」类决定（在 brain-kit 设置里配上谁来回答，配好就自动发）"),
    # brain-kit 769efc7 (team/runwatch.py before it): accepted, its records pushed; kit.json accepted_label may be ""
    (r"^%s 做完了：产品在提交 \w+ 上验收通过" % RUN, "ready", READY_TEXT),
    # ... its watchdog: told twice to go on at one head, nothing pushed; a turn that ended without a push
    (r"^%s 的会话停住了：KiroCrew 会话 " % RUN, "stopped", STOPPED_TEXT),
    (r"^%s 的会话这一轮结束了，可是没有推送" % RUN, "ended", ENDED_TEXT),
)]
LABEL_KIND = {"澄清": "clarify", "设计": "design", "计划": "plan", "验收": "acceptance", "危险动作": "action", "其他": "other",
              "需求批准": "requirements"}
OPT_RE = re.compile(r"^([A-H])\. (.*)$")


def client(base: str, transport: Any = None) -> Any | None:
    """brain-kit's GitLab client with this machine's token (the person's own), None without a GitLab address or a
    token; brain-kit's error for a token file others can read."""
    rest = bk.m("rest")
    tok = tokens.read(rest)
    return rest.GitLab(base, tok, transport) if base and tok else None


def runner_note(first: str, at: Any = None) -> dict[str, Any] | None:
    """One of the run's own notes (RUNNER_NOTES) as {kind, text, raw, at}; None for any other line."""
    for rx, kind, text in RUNNER_NOTES:
        m = rx.match(first)
        if m:
            g = {k: (v or "")[:120] for k, v in m.groupdict().items()}
            return {"kind": kind, "text": text.format(**g), "raw": first[:500], "at": at}
    return None


def same_question(named: str, did: str) -> bool:
    """brain-kit 81380eb's decisions.same_question: one ledger counts D-<n> and Q-<n> alike, so `answer D-12`, the way
    people answered before the bridge asked Q-<n>, names question Q-12. The app runs on a brain-kit before 81380eb
    too, which has none."""
    return int(named.split("-", 1)[1]) == int(did.split("-", 1)[1])


def answers(reply: str, question: dict[str, Any], body: str) -> bool:
    """Does the first line *reply* answer *question* (parse_notes) whose note is *body*, as brain-kit's check_answer
    reads replies: `answer <id> …` naming the question (same_question), except a D-<n> that is one of an acceptance
    question's review items."""
    m = bk.m("bridge.decisions").ANSWER_RE.match(reply)
    if not m or not same_question(m.group(1), question["id"]):
        return False
    review = REVIEW_ITEM_RE.findall(body.rsplit("```", 1)[-1]) if question.get("kind") == "acceptance" else []
    return m.group(1).upper() == question["id"] or m.group(1).upper() not in review


def parse_notes(notes: list[dict[str, Any]], bridge_user: str | None = None) -> dict[str, Any]:
    """{questions: [...], rejected_reason, rejected_todo, rejected_raw, rejected_at, runner} from an MR's notes, oldest
    first. *bridge_user*: kit.json's bridge_user (only its notes count); unknown: every note is read. rejected_reason:
    the bridge's reasons in short Chinese (problems.reason), rejected_todo: what to do about them (each rule's 做什么),
    rejected_raw: as the bridge wrote them, rejected_at: when. runner: the newest of the run's own notes since the last
    hand-over was taken (runner_note), None when there is none."""
    dec = bk.m("bridge.decisions")
    head_re = dec.Q_HEAD_RE
    desc_title = str(getattr(dec, "DESC_TITLE", "") or "**变更说明**")
    delivered_re = re.compile(DELIVERED_FMT % getattr(dec, "USER", r"[a-z0-9][a-z0-9._-]*"))
    qs: dict[str, dict[str, Any]] = {}
    rejected, rejected_raw, rejected_at, rejected_todo = None, None, None, None
    runner: dict[str, Any] | None = None
    for n in notes:
        if n.get("system"):
            continue
        body = str(n.get("body") or "")
        first = body.split("\n", 1)[0].rstrip("\r")
        author = ((n.get("author") or {}).get("username") or "").lower()
        if bridge_user and author != bridge_user.lower():
            continue
        if first.startswith(desc_title):          # the bridge's 变更说明 comment: not a question, answer or status
            continue
        m = head_re.match(first)
        if m:
            text = ""
            block = re.search(r"```text\n(.*?)\n```", body, re.S)
            if block:
                text = block.group(1)
            lines = text.split("\n")
            opts, rec, lean, refs, qlines = [], None, None, [], []
            for line in lines:
                om = OPT_RE.match(line)
                if om:
                    opts.append({"id": om.group(1), "text": om.group(2)[:500]})
                elif line.startswith("推荐："):
                    rec = line[3:].strip()[:10]
                elif line.startswith("审批："):
                    lean = line[3:].strip()[:80]
                elif line.startswith("依据："):
                    refs = [x.strip() for x in line[3:].split(",") if x.strip()][:10]
                elif not opts:
                    qlines.append(line)
            label = m.group(2).strip()
            qs[m.group(1)] = {"id": m.group(1), "kind": LABEL_KIND.get(label, "other"), "kind_label": label,
                              "run_id": m.group(3), "question": "\n".join(qlines).strip()[:2000], "options": opts,
                              "recommend": rec, "lean_request": lean, "refs": refs, "state": "open", "answer": None,
                              "answerer": None, "voucher_id": None, "note_id": n.get("id"),
                              "at": n.get("created_at"),
                              # the commit and park.json the bridge asked at (12 hex each, Q_HEAD_RE)
                              "sha": m.group(4) if m.re.groups >= 5 else None,
                              "park": m.group(5) if m.re.groups >= 5 else None,
                              # who may answer it (需要 @alice、@carol 回答), lower case
                              "who": [u.lstrip("@").lower() for u in m.group(6).split("、")]
                              if m.re.groups >= 6 else []}
            continue
        m = delivered_re.match(first)
        if m and m.group(1) in qs:
            qs[m.group(1)].update(state="delivered", answer=m.group(3), answerer=m.group(2), voucher_id=m.group(4),
                                  delivered_at=n.get("created_at"))
            continue
        m = NOT_SIGNED_RE.match(first)
        if m and m.group(1) in qs and qs[m.group(1)]["state"] in ("open", "held"):
            qs[m.group(1)]["state"] = "answered"
            continue
        m = HELD_RE.match(first)
        if m and m.group(1) in qs and qs[m.group(1)]["state"] == "open":
            qs[m.group(1)]["state"] = "held"     # a reply waits for GitLab GraphQL: nobody answers again
            continue
        m = DELIVERY_UNKNOWN_RE.match(first)
        if m and m.group(1) in qs and qs[m.group(1)]["state"] in ("open", "held", "answered"):
            qs[m.group(1)].update(state="delivery_unknown", voucher_id=m.group(2))
            continue
        m = VOID_RE.match(first)
        if m and m.group(1) in qs:
            qs[m.group(1)]["state"] = "stale" if m.group(2) == "：" else "void"
            continue
        m = REFUSED_RE.match(first)
        if m and m.group(1) in qs:
            qs[m.group(1)]["state"] = "refused"
            continue
        m = INVALID_RE.match(first)
        if m:
            qs.setdefault(m.group(1), {"id": m.group(1), "kind": "other", "kind_label": "其他", "run_id": None,
                                       "question": "", "options": [], "recommend": None, "lean_request": None,
                                       "refs": [], "answer": None, "answerer": None, "voucher_id": None,
                                       "note_id": n.get("id"), "at": n.get("created_at")})["state"] = "invalid"
            continue
        if first.startswith(REJECT_HEAD):
            reasons = [x[2:].strip() for x in body.split("\n")[1:] if x.startswith("- ")]
            rejected, rejected_raw = problems.reasons_text(reasons, 500)
            rejected, rejected_at = rejected or None, n.get("created_at")
            rejected_todo = problems.reasons_todo(reasons) or None
            runner = None
        elif first.startswith("AI 已接手"):
            rejected, rejected_raw, rejected_at, rejected_todo, runner = None, None, None, None, None
        else:
            got = runner_note(first, n.get("created_at"))
            if got:
                runner = got
                if got["kind"] == "failed":       # brain-kit labels it rejected too: the reason is this note's
                    rejected, rejected_raw, rejected_at = got["text"], first[:2000], n.get("created_at")
                    rejected_todo = None
    return {"questions": list(qs.values()), "rejected_reason": rejected, "rejected_todo": rejected_todo,
            "rejected_raw": rejected_raw, "rejected_at": rejected_at, "runner": runner}


def parse_pipelines(rows: Any, base: str, project: str) -> list[dict[str, Any]]:
    """The MR's pipelines (GET /projects/:id/merge_requests/:iid/pipelines) as the board reads them, newest first, at most
    MAX_PIPELINES: {id, status, sha, at, url}. *at*: when it finished, GitLab's finished_at, else its updated_at once it
    has finished (the MR's list has no finish time; a finished pipeline was last updated when it finished), else None.
    *url*: its page, GitLab's web_url when it is on *base*, else made from *base*. A row without a number or a full
    commit sha is left out."""
    when = bk.m("rest").gl_time
    home = base.rstrip("/")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or isinstance(r.get("id"), bool) or not isinstance(r.get("id"), int) or r["id"] <= 0:
            continue
        sha, status = str(r.get("sha") or "").lower(), str(r.get("status") or "")[:20]
        if not SHA40_RE.match(sha):
            continue
        done = when(r.get("finished_at") or (r.get("updated_at") if status in FINISHED else None))
        web = str(r.get("web_url") or "")
        out.append({"id": r["id"], "status": status, "sha": sha, "at": done.timestamp() if done else None,
                    "url": web if web.startswith(home + "/") else "%s/%s/-/pipelines/%d" % (home, project, r["id"])})
    return sorted(out, key=lambda p: -p["id"])[:MAX_PIPELINES]


def pipelines(gl: Any, base: str, project: str, iid: int, last: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The MR's newest pipelines (parse_pipelines), read with *gl*'s token. None when GitLab serves none for it (403,
    404: CI off, or the token may not read them); any other failure keeps *last*'s (the same MR's last read: its
    pipelines): the MR and its notes still count."""
    try:
        rows = gl.call("GET", "/projects/%s/merge_requests/%d/pipelines" % (quote(str(project), safe=""), iid),
                       {"per_page": MAX_PIPELINES})
    except Exception as exc:  # noqa: BLE001 - GitLab down halfway through the refresh
        kept = (last or {}).get("pipelines") if (last or {}).get("iid") == iid else None
        return None if getattr(exc, "status", None) in (403, 404) else kept
    return parse_pipelines(rows, base, str(project))


class MrCache:
    """Per (project, branch): {at, read_at (when a read last worked), mr: {iid, url, state, labels, questions,
    rejected_reason, rejected_raw, pipelines}}, with an error when the last read failed (mr is then the copy before)."""

    def __init__(self) -> None:
        self._rows: dict[tuple, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, project: str, branch: str) -> dict[str, Any] | None:
        row = self._rows.get((project, branch))
        return row.get("mr") if row else None

    def due(self, project: str, branch: str) -> bool:
        row = self._rows.get((project, branch))
        return row is None or time.monotonic() - row["at"] > TTL_S

    def stale_since(self, project: str, branch: str) -> float | None:
        """When the MR get() gives was read, if every read since failed (GitLab down, the token refused); None when the
        last read worked."""
        row = self._rows.get((project, branch)) or {}
        return row.get("read_at") if row.get("error") and row.get("mr") is not None else None

    def refresh(self, base: str, project: str, branch: str, *, transport: Any = None,
                bridge_user: str | None = None) -> dict[str, Any] | None:
        """Read the branch's MR, its notes and its newest pipelines (blocking: call it in a thread). None when GitLab is
        not set up here."""
        gl = client(base, transport) if project else None
        if gl is None:
            return None
        with self._lock:
            old = self._rows.get((project, branch)) or {}
        try:
            rows = gl.call("GET", "/projects/%s/merge_requests" % quote(str(project), safe=""),
                           {"source_branch": branch, "state": "all", "per_page": 5}) or []
            rows = sorted([r for r in rows if isinstance(r, dict)], key=lambda r: int(r.get("iid") or 0))
            mr = rows[-1] if rows else None
            info: dict[str, Any] | None = None
            if mr:
                parsed = parse_notes(gl.mr_notes(project, mr["iid"]), bridge_user)
                info = {"iid": int(mr["iid"]), "url": mr.get("web_url"), "state": mr.get("state"),
                        "labels": list(mr.get("labels") or []), "sha": mr.get("sha"), **parsed,
                        "pipelines": pipelines(gl, base, project, int(mr["iid"]), old.get("mr"))}
            with self._lock:
                self._rows[(project, branch)] = {"at": time.monotonic(), "mr": info, "read_at": time.time()}
            return info
        except Exception as exc:  # noqa: BLE001 - GitLab down or SSO expired: keep the last copy
            with self._lock:
                self._rows[(project, branch)] = {"at": time.monotonic(), "mr": old.get("mr"),
                                                 "read_at": old.get("read_at"),
                                                 "error": str(exc).split("\n", 1)[0][:200]}
            return old.get("mr")

    def post_answer(self, base: str, project: str, iid: int, did: str, choice: str, note: str, *,
                    transport: Any = None) -> dict[str, Any]:
        """The person's own answer, as their own MR comment (their token): the bridge checks it like any other."""
        gl = client(base, transport) if project else None
        if gl is None:
            raise RuntimeError("这台机器上没有 GitLab 的令牌：去 MR 上回答")
        line = "answer %s %s" % (did, choice) + ((" " + note) if note else "")
        return gl.comment(project, int(iid), line) or {}


def mr_url(base: str, project: str, iid: int | None) -> str | None:
    if not base or not project or not iid:
        return None
    return "%s/%s/-/merge_requests/%d" % (base.rstrip("/"), project, int(iid))
