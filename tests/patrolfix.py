"""MR 巡检 (team/patrol.py), offline: GitLab in memory, the session surface in memory, and a clock both read.

PatrolGitLab answers what patrol and the bridge's hand-over poll ask: projects and their kit.json on the default branch,
MRs (paged; by state, all of them included, the label filter the bridge uses, updated_after), an MR with its head
pipeline, a pipeline's failed jobs and their logs, a commit's statuses (its pipelines' jobs, and what external CI posted
into them, as measured on a GitLab CE with Jenkins' GitLab plugin), discussions (paged), an MR's notes (paged, oldest
first, as GitLab's notes API lists the discussions' notes), the notes posted, and the commits a push brought (ref_name
old..new, with who committed them, a merge commit's other side too; a ref is a commit or the default branch main).
Its times are the clock's, so "before patrol started" is the same moment for both.
A request to JENKINS_BASE goes to its FakeJenkins. FakeSessions is crewadapter's patrol surface (open_patrol …
patrol_stop): a turn runs until a test ends it.
"""

from __future__ import annotations

import base64
import gzip
import itertools
import json
import random
import re
import secrets
import struct
from datetime import datetime, timezone
from urllib.parse import parse_qsl, unquote, urlsplit

from appkit import mod

BASE = "https://gitlab.example.com"
API = "/api/v4"
SHA = {n: ("%x" % n) * 40 for n in range(1, 16)}      # a head sha per number: SHA[1] = "111…", SHA[10] = "aaa…"
RUNNER = "brain-bot@noreply.invalid"                   # the runner's git email (brain-kit's default kit.json bot_emails)
JENKINS_BASE = "https://jenkins.example.com"
JENKINS_ROOT_URL = "http://jenkins:8080"


def sent(helper: str, workspace: str, tail: str) -> str:
    """The reply command a patrol or staging message gives for *tail* (``--note``, ``--discussion <讨论号>``, …):
    the text on stdin (``-``); on Windows from the UTF-8 file next to the workspace (patrol.replying)."""
    import os
    if os.name != "nt":
        return "%s %s -" % (helper, tail)
    return "%s --text-file %s-reply.txt %s" % (helper, os.path.normpath(workspace), tail)


def note(n: int) -> bytes:
    """Console note *n* as a Jenkins build's log keeps it (ConsoleNote.encode): ESC[8mha:, the base64 of its MAC, its
    length first and negative (the "////4" every note starts with, as measured), and of its gzipped object, then ESC[0m.
    Pipeline writes one before each [Pipeline] line, a link one before the text it links."""
    rnd = random.Random(n)
    obj = gzip.compress(bytes(rnd.randrange(256) for _ in range(140)), mtime=0)
    mac = bytes(rnd.randrange(256) for _ in range(32))
    payload = struct.pack(">i", -32) + mac + struct.pack(">i", len(obj)) + obj
    return b"\x1b[8mha:" + base64.b64encode(payload) + b"\x1b[0m"


NOTE = b"\x00"     # in pipeline_lines: where Jenkins put a console note


def pipeline_lines(output: list[bytes]) -> list[tuple[bytes, bytes]]:
    """A failed Pipeline build's log, line by line: (as Jenkins keeps it, console notes in it; as its consoleText reads,
    without them). An upstream build's two links on one line, the node's link, each [Pipeline] line after its step's
    note, *output* the sh step's, its exit code failing the build. Its end is the one measured on the test server's
    Jenkins (orders build 15: nine [Pipeline] lines, each after a note); the upstream line is UpstreamCause's."""
    step = [NOTE + b"[Pipeline] " + s for s in (b"Start of Pipeline", b"node")]
    step.append(b"Running on " + NOTE + b"Jenkins in /var/jenkins_home/workspace/orders")
    step += [NOTE + b"[Pipeline] " + s for s in (b"{", b"withEnv", b"{", b"stage", b"{ (unit-tests)",
                                                 b"gitlabCommitStatus", b"{", b"sh")]
    lines = [b'Started by upstream project "' + NOTE + b'orders-ci" build number ' + NOTE + b"14",
             b"originally caused by:", b" Started by GitLab push by alice",
             b"Obtained Jenkinsfile from git http://gitlab:8929/team/orders.git", *step, b"+ python3 -m unittest -v",
             *output, *[NOTE + b"[Pipeline] " + s for s in (b"}", b"// gitlabCommitStatus", b"}", b"// stage", b"}",
                                                          b"// withEnv", b"}", b"// node", b"End of Pipeline")],
             b"ERROR: script returned exit code 1", b"Finished: FAILURE"]
    n = itertools.count(1)
    return [(re.sub(re.escape(NOTE), lambda _m: note(next(n)), line) + b"\n", line.replace(NOTE, b"") + b"\n")
            for line in lines]


def pipeline(output: list[bytes]) -> tuple[bytes, bytes]:
    """pipeline_lines put together: (the log as Jenkins keeps it, its consoleText)."""
    rows = pipeline_lines(output)
    return b"".join(k for k, _ in rows), b"".join(p for _, p in rows)


class FakeJenkins:
    """Jenkins at JENKINS_BASE, its root URL configured as JENKINS_ROOT_URL: a build's log from a byte on
    (logText/progressiveText?start=, its length in X-Text-Size; a start past its end gives all of it, as Jenkins
    does) as progressiveText sends it, unlike consoleText: the console notes the log keeps are in it (note()), and
    each line end comes as CRLF (Jenkins' LineEndNormalizingWriter: measured, a CR before every LF), so N bytes of
    the log come as N bytes and one more per line; X-More-Data: true while the build is *running*
    (LargeText.doProgressText); for its read-only user signed in with its token (basic auth); 401 to a wrong token;
    403 to no one signed in (anonymous read off, as measured) and to a user without Overall/Read; 404 to one without
    Job/Read (Jenkins hides the job from it) and to a build it does not have. Called as jenkins.urllib_fetch is.
    Every request is kept in calls: (method, url, user). *wait*: each request takes this long on *clock* (a timeout
    cuts it short); *down*: no request gets through, each one taking its whole timeout."""

    def __init__(self, user: str = "brain-reader", clock: "Clock | None" = None) -> None:
        self.user, self.token = user, "fake-" + secrets.token_hex(8)
        self.overall_read = self.job_read = True
        self.logs: dict[str, bytes] = {}
        self.running: set[str] = set()      # the builds Jenkins is still writing the log of
        self.calls: list[tuple[str, str, str]] = []
        self.clock, self.wait, self.down = clock, 0.0, False

    def build(self, path: str, log: bytes) -> str:
        """A build at *path* (/job/<…>/<number>) with its console. -> its link, as the GitLab plugin posts it."""
        self.logs[path] = log
        return JENKINS_ROOT_URL + path + "/display/redirect"

    def __call__(self, method, url, headers, cap, timeout):
        auth = str(headers.get("Authorization") or "")
        signed = base64.b64decode(auth[6:]).decode() if auth.startswith("Basic ") else ""
        user, _, token = signed.partition(":")
        self.calls.append((method, url, user))
        took = timeout if self.down else min(self.wait, timeout)
        if self.clock is not None:
            self.clock.t += took
        if self.down or self.wait > timeout:
            raise mod("bk").brain_error()("cannot reach %s: timed out" % urlsplit(url).netloc)
        if user and (user, token) != (self.user, self.token):
            return 401, b"Unauthorized", {}
        if not user or not self.overall_read:
            return 403, b"<html><body>Access Denied: missing the Overall/Read permission</body></html>", {}
        u = urlsplit(url)
        m = re.fullmatch(r"(/job/.+/\d+)/logText/progressiveText", u.path)
        if method != "GET" or m is None or m.group(1) not in self.logs or not self.job_read:
            return 404, b"Not Found", {}
        log = self.logs[m.group(1)]
        start = int(dict(parse_qsl(u.query)).get("start") or 0)
        sent = re.sub(rb"(?<!\r)\n", b"\r\n", log[start if start <= len(log) else 0:])
        more = {"X-More-Data": "true"} if m.group(1) in self.running else {}
        return 200, sent[:cap], {"X-Text-Size": str(len(log)), **more}

    def reads(self) -> list[str]:
        """The path and query of every request, in order."""
        return [urlsplit(url).path + "?" + urlsplit(url).query for _, url, _ in self.calls]


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def iso(self, t: float | None = None) -> str:
        return datetime.fromtimestamp(self.t if t is None else t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class PatrolGitLab:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.projects: dict[str, dict] = {}
        self.mrs: dict[tuple[str, int], dict] = {}
        self.discussions: dict[tuple[str, int], list[dict]] = {}
        self.jobs: dict[int, list[dict]] = {}
        self.bridges: dict[int, list[dict]] = {}       # a pipeline's trigger jobs (GitLab's bridges)
        self.pipes: dict[int, dict] = {}
        self.external_statuses: dict[int, list[dict]] = {}
        self.jenkins: FakeJenkins | None = None
        self.commits: dict[tuple[str, str], tuple[str, str]] = {}    # (project, sha) -> (its parent, its committer)
        self.merges: dict[tuple[str, str], list[str]] = {}           # (project, merge commit) -> its parents
        self.merged_in: dict[tuple[str, str], str] = {}              # (project, a push's merge commit) -> its other parent
        self.heads: dict[tuple[str, str], str] = {}                  # (project, branch) -> its head: main's commits
        self.ranges = True          # False: GitLab will not list a range of commits (ref_name old..new is a 400)
        self.traces: dict[int, bytes] = {}
        self.calls: list[tuple] = []
        self.who = {"bridge-tok": "brain-bridge"}
        self.ids = itertools.count(5000)

    # ---- the world ------------------------------------------------------------------------------------------- #

    def project(self, path: str, pid: int, kit: dict | None = None) -> None:
        self.projects[path] = {"id": pid, "default_branch": "main", "kit": kit if kit is not None else {}}

    def mr(self, path: str, iid: int, sha: str = SHA[1], source: str = "feature", created: float | None = None,
           **over) -> dict:
        p = self.projects[path]
        at = self.clock.iso(created)
        m = {"iid": iid, "project_id": p["id"], "title": "MR %d" % iid, "state": "opened",
             "web_url": "%s/%s/-/merge_requests/%d" % (BASE, path, iid), "author": {"username": "alice"},
             "source_branch": source, "target_branch": "main", "sha": sha, "created_at": at, "updated_at": at,
             "labels": [], "source_project_id": p["id"], "target_project_id": p["id"], "has_conflicts": False,
             "detailed_merge_status": "mergeable", "_pipeline": None}
        m.update(over)
        self.mrs[(path, iid)] = m
        self.discussions.setdefault((path, iid), [])
        return m

    def touch(self, path: str, iid: int) -> None:
        self.mrs[(path, iid)]["updated_at"] = self.clock.iso()

    def fail(self, path: str, iid: int, jobs: dict[str, bytes] | None = None, allowed: tuple[str, ...] = ()) -> int:
        """A new pipeline at the MR head that failed: its failed jobs with their logs (*allowed*: allowed to fail)."""
        m = self.mrs[(path, iid)]
        pid = next(self.ids)
        self.jobs[pid] = []
        for name, log in (jobs or {"test": b"FAILED test_discount\n"}).items():
            jid = next(self.ids)
            self.jobs[pid].append({"id": jid, "name": name, "status": "failed", "allow_failure": name in allowed})
            self.traces[jid] = log
        m["_pipeline"] = self.pipes[pid] = {"id": pid, "status": "failed", "sha": m["sha"]}
        return pid

    def pipeline(self, path: str, iid: int, status: str) -> int:
        m = self.mrs[(path, iid)]
        pid = next(self.ids)
        self.jobs[pid] = []
        m["_pipeline"] = self.pipes[pid] = {"id": pid, "status": status, "sha": m["sha"]}
        return pid

    def merged_result(self, path: str, iid: int, jobs: dict[str, bytes]) -> int:
        """A failed pipeline GitLab ran for the MR on the merge of its head into the target branch (merged results): on
        a merge commit of its own, whose parents are the target's head and the MR's, ref refs/merge-requests/<iid>/merge,
        its failed jobs with these logs. -> its id."""
        m = self.mrs[(path, iid)]
        merge = "%040x" % next(self.ids)
        self.merges[(path, merge)] = [SHA[9], m["sha"]]
        pid = self.fail(path, iid, jobs)
        m["_pipeline"].update(sha=merge, ref="refs/merge-requests/%d/merge" % iid, source="merge_request_event")
        return pid

    def trigger(self, path: str, pid: int, name: str, status: str = "failed", child: int | None = None,
                allow_failure: bool = False, reason: str = "") -> int:
        """A trigger job in pipeline *pid*, as GitLab has it: a bridge (pipelines/:id/bridges lists it, pipelines/:id/jobs
        does not) and a commit status of that pipeline; *child*: the pipeline it started (None: GitLab started none,
        *reason* its failure_reason). A failed one that may not fail fails the pipeline (strategy: depend). -> its id."""
        bid = next(self.ids)
        down = self.pipes[child] if child is not None else None
        self.bridges.setdefault(pid, []).append({
            "id": bid, "name": name, "status": status, "allow_failure": allow_failure, "failure_reason": reason or None,
            "pipeline": {"id": pid}, "downstream_pipeline": {"id": down["id"], "project_id": down["project_id"],
                                                             "sha": down["sha"], "status": down["status"]} if down else None})
        if status == "failed" and not allow_failure:
            self.pipes[pid]["status"] = "failed"
        return bid

    def child(self, path: str, sha: str, jobs: dict[str, bytes]) -> int:
        """A pipeline a trigger job started in *path* (a child pipeline: source parent_pipeline) on *sha*, whose jobs all
        failed with these logs. -> its id."""
        pid = next(self.ids)
        self.jobs[pid] = []
        for name, log in jobs.items():
            jid = next(self.ids)
            self.jobs[pid].append({"id": jid, "name": name, "status": "failed", "allow_failure": False})
            self.traces[jid] = log
        self.pipes[pid] = {"id": pid, "status": "failed", "sha": sha, "source": "parent_pipeline",
                           "project_id": self.projects[path]["id"]}
        return pid

    def check(self, path: str, iid: int, name: str, status: str, target_url: str) -> int:
        """External CI (Jenkins' GitLab plugin) posts commit status *name* on the MR head, as GitLab takes it: into the
        head's pipeline (one of source external made when the head has none); the status of that name that is still
        running gets the new state, one that ended is retried and a new one made. The pipeline's status is GitLab's
        composite of its jobs and latest statuses: running while one runs, else failed when one failed, else passed.
        -> the status' id."""
        m = self.mrs[(path, iid)]
        if m["_pipeline"] is None:
            pid = next(self.ids)
            self.jobs[pid] = []
            m["_pipeline"] = self.pipes[pid] = {"id": pid, "status": "pending", "sha": m["sha"], "source": "external"}
        pipe = m["_pipeline"]
        rows = self.external_statuses.setdefault(pipe["id"], [])
        last = next((r for r in rows if r["name"] == name and not r["retried"]), None)
        if last is not None and last["status"] in ("pending", "running"):
            last.update(status=status, target_url=target_url)
        else:
            if last is not None:
                last["retried"] = True
            last = {"id": next(self.ids), "sha": m["sha"], "name": name, "status": status, "target_url": target_url,
                    "allow_failure": False, "pipeline_id": pipe["id"], "retried": False}
            rows.append(last)
        now = [r["status"] for r in rows if not r["retried"]] + ["failed" for j in self.jobs[pipe["id"]]
                                                                  if not j["allow_failure"]]
        pipe["status"] = "running" if {"pending", "running"} & set(now) else "failed" if "failed" in now else "success"
        return last["id"]

    def commit_statuses(self, path: str, sha: str, pipeline_id: str | None) -> list[dict]:
        """GET …/repository/commits/:sha/statuses, its latest ones: each pipeline's jobs and trigger jobs as statuses
        (GitLab lists them so, with the job's id), then what external CI posted."""
        out = []
        for pid, pipe in sorted(self.pipes.items()):
            if pipe["sha"] == sha and pipeline_id in (None, str(pid)):
                out += [{"id": j["id"], "sha": sha, "name": j["name"], "status": j["status"],
                         "target_url": "%s/%s/-/jobs/%d" % (BASE, path, j["id"]), "allow_failure": j["allow_failure"],
                         "pipeline_id": pid} for j in self.jobs[pid] + self.bridges.get(pid, [])]
                out += [{k: v for k, v in r.items() if k != "retried"}
                        for r in self.external_statuses.get(pid, []) if not r["retried"]]
        return out

    def thread(self, path: str, iid: int, author: str, body: str, file: str | None = None, line: int | None = None,
               resolvable: bool = True, resolved: bool = False) -> dict:
        """A review thread (a diff note on *file*:*line*, or a thread on the MR), or a plain comment (resolvable=False:
        GitLab's individual note). GitLab moves the MR's updated_at with every note."""
        n = self._note(author, body, resolvable, resolved)
        if file:
            n["type"], n["position"] = "DiffNote", {"new_path": file, "new_line": line, "old_path": file, "old_line": None}
        d = {"id": "%040x" % next(self.ids), "individual_note": not resolvable, "notes": [n]}
        self.discussions[(path, iid)].append(d)
        self.touch(path, iid)
        return d

    def reply(self, path: str, iid: int, d: dict, author: str, body: str) -> dict:
        """A note in thread *d*: a diff thread's is a DiffNote on the same place, as GitLab has it."""
        n = self._note(author, body, d["notes"][0]["resolvable"], False)
        n.update({k: d["notes"][0][k] for k in ("type", "position") if k in d["notes"][0]})
        d["notes"].append(n)
        self.touch(path, iid)
        return n

    def system(self, path: str, iid: int, body: str) -> None:
        n = dict(self._note("alice", body, False, False), system=True)
        self.discussions[(path, iid)].append({"id": "%040x" % next(self.ids), "individual_note": True, "notes": [n]})

    def push(self, path: str, iid: int, sha: str, by: str = RUNNER, merged: str | None = None, **over) -> None:
        """A new head, a commit *by* committed on the old one (*merged*: a merge commit, that commit its other parent):
        GitLab moves updated_at; the head has no pipeline until one is made."""
        m = self.mrs[(path, iid)]
        self.commits[(path, sha)] = (m["sha"], by)
        if merged:
            self.merged_in[(path, sha)] = merged
        m.update(sha=sha, _pipeline=None, **over)
        self.touch(path, iid)

    def main(self, path: str, sha: str, by: str = "alice@example.com") -> None:
        """A commit *by* on the default branch main, on top of it (another MR merged, say)."""
        self.commits[(path, sha)] = (self.heads.get((path, "main"), ""), by)
        self.heads[(path, "main")] = sha

    def _reach(self, path: str, ref: str) -> list[str]:
        """The commits *ref* (a commit, or main) has, through every parent, newest first."""
        out, todo = [], [self.heads.get((path, ref), ref)]
        while todo:
            sha = todo.pop()
            if (path, sha) in self.commits and sha not in out:
                out.append(sha)
                todo += [x for x in (self.merged_in.get((path, sha)), self.commits[(path, sha)][0]) if x]
        return out

    def _line(self, path: str, sha: str) -> list[str]:
        out = []
        while (path, sha) in self.commits and sha not in out:
            out.append(sha)
            sha = self.commits[(path, sha)][0]
        return out

    def close(self, path: str, iid: int) -> None:
        self.mrs[(path, iid)]["state"] = "merged"

    def _note(self, author: str, body: str, resolvable: bool, resolved: bool) -> dict:
        return {"id": next(self.ids), "body": body, "author": {"username": author}, "system": False,
                "resolvable": resolvable, "resolved": resolved, "created_at": self.clock.iso()}

    def posted(self, kind: str = "notes") -> list[dict]:
        """The bodies of the notes POSTed: on the MR itself (notes) or as replies in a thread (replies)."""
        want = re.compile(r".*/merge_requests/\d+/notes$" if kind == "notes" else r".*/discussions/[0-9a-f]+/notes$")
        return [c[3] for c in self.calls if c[0] == "POST" and want.match(c[1])]

    def asked(self, pattern: str) -> int:
        return sum(1 for c in self.calls if c[0] == "GET" and re.search(pattern, c[1]))

    # ---- GitLab ---------------------------------------------------------------------------------------------- #

    @staticmethod
    def page(rows: list, q: dict) -> list:
        n, p = int(q.get("per_page", 20)), int(q.get("page", 1))
        return rows[(p - 1) * n: p * n]

    def _project(self, key: str) -> tuple[str, dict] | None:
        """The project *key* names: by its id, or by its path in any case (GitLab's paths are not case-sensitive)."""
        for path, p in self.projects.items():
            if key.lower() in (path.lower(), str(p["id"])):
                return path, p
        return None

    @staticmethod
    def shown(m: dict) -> dict:
        return {k: v for k, v in m.items() if not k.startswith("_")}

    def __call__(self, method, url, headers, body, timeout=None):
        if self.jenkins is not None and url.startswith(JENKINS_BASE + "/"):
            return self.jenkins(method, url, headers, body, timeout)
        u = urlsplit(url)
        path, q = unquote(u.path), dict(parse_qsl(u.query))
        data = json.loads(body.decode()) if body else None
        self.calls.append((method, path, q, data))
        ok = lambda o, s=200: (s, json.dumps(o).encode())  # noqa: E731
        tok = headers.get("PRIVATE-TOKEN")
        if tok not in self.who:
            return ok({"message": "401 Unauthorized"}, 401)
        if path == API + "/user":
            return ok({"id": 9, "username": self.who[tok]})
        m = re.fullmatch(API + r"/projects/(.+?)(/(?:merge_requests|repository|pipelines|jobs)(?:/.*)?)?", path)
        hit = self._project(m.group(1)) if m else None
        if hit is None:
            return ok({"message": "404 Project Not Found"}, 404)
        name, p = hit
        rest = m.group(2) or ""
        if rest == "" and method == "GET":
            return ok({"id": p["id"], "path_with_namespace": name, "default_branch": p["default_branch"]})
        if rest == "/repository/files/.brain/kit.json/raw" and q.get("ref") == p["default_branch"]:
            return 200, json.dumps(p["kit"]).encode()
        s = re.fullmatch(r"/repository/commits/([0-9a-f]{40})/statuses", rest)
        if s and method == "GET":
            return ok(self.page(self.commit_statuses(name, s.group(1), q.get("pipeline_id")), q))
        c = re.fullmatch(r"/repository/commits/([0-9a-f]{40})", rest)
        if c and method == "GET" and (name, c.group(1)) in self.merges:
            return ok({"id": c.group(1), "parent_ids": self.merges[(name, c.group(1))], "committer_email": ""})
        if c and method == "GET" and (name, c.group(1)) in self.commits:
            parent, by = self.commits[(name, c.group(1))]
            other = [self.merged_in[(name, c.group(1))]] if (name, c.group(1)) in self.merged_in else []
            return ok({"id": c.group(1), "parent_ids": [parent] + other, "committer_email": by})
        if rest == "/repository/commits" and method == "GET" and ".." in q.get("ref_name", ""):
            if not self.ranges:
                return ok({"message": "400 Bad request - ref_name is invalid"}, 400)
            old, new = q["ref_name"].split("..", 1)
            seen = set(self._reach(name, old))
            return ok([{"id": c, "committer_email": self.commits[(name, c)][1]} for c in self._reach(name, new)
                       if c not in seen])
        if rest == "/merge_requests" and method == "GET":
            since = q.get("updated_after")
            rows = [self.shown(x) for (pp, _), x in sorted(self.mrs.items()) if pp == name
                    and q.get("state", "all") in ("all", x["state"])
                    and (not q.get("labels") or q["labels"] in x["labels"])
                    and (not since or _when(x["updated_at"]) >= _when(since))]
            return ok(self.page(rows, q))
        m = re.fullmatch(r"/merge_requests/(\d+)(/.*)?", rest)
        mr = self.mrs.get((name, int(m.group(1)))) if m else None
        if m and mr is None:
            return ok({"message": "404 Not Found"}, 404)
        sub = (m.group(2) or "") if m else None
        if sub == "" and method == "GET":
            return ok(dict(self.shown(mr), head_pipeline=mr["_pipeline"]))
        if sub == "/discussions" and method == "GET":
            return ok(self.page(self.discussions[(name, mr["iid"])], q))
        if sub == "/commits" and method == "GET":
            return ok(self.page([{"id": c, "short_id": c[:8], "author_email": self.commits[(name, c)][1],
                                  "committer_email": self.commits[(name, c)][1]} for c in self._line(name, mr["sha"])], q))
        if sub == "/notes" and method == "GET":
            notes = sorted((n for x in self.discussions[(name, mr["iid"])] for n in x["notes"]),
                           key=lambda n: (_when(n["created_at"]), n["id"]))
            return ok(self.page(notes, q))
        if sub == "/notes" and method == "POST":
            n = self._note(self.who[tok], data["body"], False, False)
            self.discussions[(name, mr["iid"])].append({"id": "%040x" % next(self.ids), "individual_note": True,
                                                        "notes": [n]})
            self.touch(name, mr["iid"])
            return ok(n, 201)
        d = re.fullmatch(r"/discussions/([0-9a-f]+)/notes", sub or "")
        if d and method == "POST":
            thread = next((x for x in self.discussions[(name, mr["iid"])] if x["id"] == d.group(1)), None)
            if thread is None:
                return ok({"message": "404 Discussion Not Found"}, 404)
            return ok(self.reply(name, mr["iid"], thread, self.who[tok], data["body"]), 201)
        j = re.fullmatch(r"/pipelines/(\d+)/(jobs|bridges)", rest)
        if j and method == "GET":
            want = q.get("scope[]")
            rows = (self.jobs if j.group(2) == "jobs" else self.bridges).get(int(j.group(1)), [])
            return ok([x for x in rows if not want or x["status"] == want])
        t = re.fullmatch(r"/jobs/(\d+)/trace", rest)
        if t and method == "GET":
            raw = self.traces.get(int(t.group(1)))
            return (200, raw) if raw is not None else ok({"message": "404"}, 404)
        return ok({"message": "404 (fake)"}, 404)


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


class FakeSessions:
    """crewadapter's patrol surface in memory, answering as the session runner does. A turn is running from its send
    until end() or a stop. *refuse*: KiroCrew answers no to every message (patrol.Refused: nothing goes in). *lose*: it
    answers none, and the message never lands; the session runner follows such a turn as running until it is stopped."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, str, str, str]] = []
        self.projects: dict[str, str] = {}
        self.asked: list[str] = []                      # the slot of every message patrol handed over
        self.sent: list[tuple[str, str, str]] = []      # (slot, message, send_id): the ones that landed
        self.turns: dict[str, str] = {}                 # send_id -> running | ended | failed
        self.slot_of: dict[str, str] = {}
        self.stopped: list[str] = []
        self.refuse = self.lose = False

    def open_patrol(self, name, agent, model, label):
        if any(o[0] == name for o in self.opened):
            raise mod("bk").brain_error()("slot %s exists" % name)
        self.opened.append((name, agent, model, label))

    def patrol_project(self, name, path):
        self.projects[name] = path

    def patrol_send(self, name, message, send_id):
        self.asked.append(name)
        if self.refuse:
            raise mod("team.patrol").Refused("KiroCrew 没收下：HTTP 409 slot_busy")
        self.turns[send_id], self.slot_of[send_id] = "running", name
        if self.lose:
            raise mod("bk").brain_error()("KiroCrew 90 秒内没有回应")
        self.sent.append((name, message, send_id))

    def patrol_turn(self, name, send_id):
        return self.turns.get(send_id, "unknown")

    def patrol_stop(self, name):
        self.stopped.append(name)
        for sid, slot in self.slot_of.items():
            if slot == name and self.turns[sid] == "running":
                self.turns[sid] = "failed"

    def running(self) -> list[str]:
        """The slot of every turn at work now."""
        return [self.slot_of[sid] for sid, st in self.turns.items() if st == "running"]

    def end(self, how: str = "ended") -> None:
        """Every running turn ends (*how*: ended, or failed: KiroCrew's error)."""
        for sid, st in list(self.turns.items()):
            if st == "running":
                self.turns[sid] = how

    def messages(self, slot: str | None = None) -> list[str]:
        return [m for s, m, _ in self.sent if slot is None or s == slot]


class FakeWorkspaces:
    """Workspaces without git: a path per MR (an Issue, for 测试环境报错); *moved*: the MRs whose origin head is not the
    one read; *locked*: those whose clone holds a young git lock; *broken*: those whose git fails, with what it says;
    *tried*: every prepare asked for; *dropped*: the clones deleted, (project id, iid)."""

    ident = (("user.name", "brain-bot"), ("user.email", RUNNER))

    def __init__(self, root: str = "/Users/alice/workplace/brain-team/patrol") -> None:
        self.root, self.prepared, self.moved, self.dropped = root, [], set(), []
        self.locked: set[tuple[str, int]] = set()
        self.broken: dict[tuple[str, int], str] = {}
        self.tried: list[tuple[str, int]] = []

    def prepare(self, item):
        self.tried.append((item.project, item.iid))
        if (item.project, item.iid) in self.moved:
            raise mod("team.patrol").Moved("origin moved")
        if (item.project, item.iid) in self.locked:
            raise mod("team.patrol").Locked(".git/index.lock（30 秒前留下的）")
        if (item.project, item.iid) in self.broken:
            raise mod("bk").brain_error()(self.broken[(item.project, item.iid)])
        self.prepared.append((item.project, item.iid, item.head_sha))
        return "%s/%d-%d" % (self.root, item.project_id, item.iid)

    def drop(self, project_id, iid):
        self.dropped.append((project_id, iid))
