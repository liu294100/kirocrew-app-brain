"""Agents as Kiro Crew chat sessions, opened by this app through Kiro Crew's HTTP API (``gateway.py``); the app never
reaches into the Crew process. Kept from the aidlc-team sample (its session runner was proven live on Kiro Crew 0.11.2)
and extended for brain-kit:

- a requirement's ``brain-dev`` session on this machine sits in a folder of the requirement, in its repo's folder under
  「Brain 需求」, with the requirement's worktree as its project directory; a team-runner ``brain-run`` session
  (dispatched by the bridge through ``KiroCrewAdapter`` in team/crewadapter.py) sits under 「Brain 运行机」 and keeps
  the slot name the bridge chose (the run id);
- *strict_agent*: the session boots exactly that template of ~/.kiro/agents (brain-dev / brain-run carry Lean's hooks)
  or is not opened at all: Crew's default agent would run without the hooks;
- *resend* / *nudge*: a bridge message is delivered once (no automatic resend), and a brain session is never told to
  "carry on" by the app (the sample's team-engine nudge text means nothing to it);
- per-slot stats (``slot_stats``): credits summed over the whole transcript (people type into a brain-dev session
  directly, not only the turns the app sent), turns, busy, awaiting approval.

``SessionManager`` keeps the sample's surface (``spawn_session``, ``get``, ``all_agents``, ``cancel``,
``continue_conversation_async``, ``recent``, ``history``, ``credits_of`` …). What a session takes:
``POST /api/chat/slots`` in its folder, then its project directory, then ``trust`` for that one slot (the app holds
``permissions.sessionApproval``, granted by the owner), then the first message. A turn is over when the slot is idle
twice in a row and the transcript has the reply. State lives in ``sessions.json`` in the app's data dir.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from . import filelock
from .constants import LOCAL_AGENT, QUESTION_ID
from .gateway import PAGE, GatewayError, said
from .problems import AGENT_NEW, FOREIGN_INSIDE, folder_root, folder_stuck

PREFIX = "s-"
ROOT_FOLDER = "Brain 需求"  # the default root folder (constants.LOCAL_FOLDER)
IDLE_POLLS = 2          # idle this many polls in a row (after the reply is in) = the turn is over
MISSING_POLLS = 3       # gone from this many listings in a row = closed or deleted by someone
FOLDER_LOCK_WAIT_S = 30.0  # another app process may hold the folder allocation lock this long
RESENDS = 2             # a turn KiroCrew refused to start is sent again at most this often
NO_START_S = 90.0       # sent, idle and no row of it in the whole transcript for this long: send again
STALL_S = 180.0         # busy with no new transcript row for this long: shown as 卡住
STUCK_S = 60.0          # busy with nothing new for this long: the turn is stopped and the agent told to carry on (K3 demo: 60 s)
TEMPLATE_SUFFIX = "-template"  # the member templates scripts/install-example.sh writes (<member>-template)
NUDGES = 4              # a turn cut short (a transient model error, or stuck) is continued at most this often
TRANSIENT = re.compile(r"transient|5\d\d|runtime failed|timed? ?out|overloaded|rate.?limit|throttl|temporarily|unavailable",
                       re.I)
HISTORY = 400
ACTIVITY_ROWS = 4       # a runner slot's newest rows adapter_activity reads: past what KiroCrew writes after a turn
STATS_EVERY = 5         # a tracked slot's credits and turns are read every this many polls (its new rows: Tally)
TRANSCRIPT_PAGES = 40   # pages of a transcript read at most (KiroCrew's 500 rows each): a turn, a slot's stats, 产出
WAIT_S = 60.0           # a session quiet this long between a turn's end and the next message waited for a person
SETTLE_BACK = 100       # rows this far back from a transcript's newest are final: KiroCrew changes only its newest ones
                        # (the reply it streams, the credits it adds at the turn's end); a later read starts there
KEPT_ROWS = 10_000      # final rows kept_transcript keeps of all transcripts (a KiroCrew row is about 8 KB in memory)
_FIELDS = ("id", "task", "parent_session_key", "slot", "title", "folder", "cwd", "model", "conv_root", "send_ids",
           "requested", "started", "sent_at", "done", "queued", "queued_reason", "result", "streaming_text", "error",
           "user_stopped", "turns", "tool_count", "last_tool", "last_activity", "stalled", "credits", "calls",
           "resends", "seen_busy", "idle", "missing", "sig", "agent", "agent_kind", "nudges", "root_folder", "repo_folder",
           "project_dir", "slot_name", "first_send_id", "strict_agent", "resend_ok", "nudge_ok", "trust_ok", "kind",
           "key", "memory_mode", "shown")
KNOWLEDGE_TOOL = "local_knowledge_search"  # kirocrew-core's knowledge search: shown as 查知识库
SPAWN_TOOLS = ("spawn_run", "spawn_sub_agents")   # kirocrew-core's calls that start subagents

# What a bridge message into a runner session shows on the 产出 drawer, by the words brain-kit's bridge starts each kind
# with (bridge/handoff.py message; decisions.py answer_message and the notices): its cause, and whether it is shown
# whole. The hand-over is ids and hashes only; an answer's later lines carry the person's note and a CI notice's quote a
# CI log, so only their first line is shown. Any other message is not shown at all (default deny).
TASK_KINDS: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str], bool], ...] = (
    (re.compile(r"接手合同 "), lambda m: "合同", True),
    (re.compile(r"CI 没过：MR 的流水线 #(\d+)"), lambda m: "CI 没过 #" + m.group(1), False),
    (re.compile(r"决策 (%s) 已答（[^）\n]*）：(\S+?)。" % QUESTION_ID),
     lambda m: m.group(1) + (" 退回" if m.group(2) == "reject" else " 已答"), False),
    (re.compile(r"问题没发出："), lambda m: "问题没发出", False),
    (re.compile(r"问题作废："), lambda m: "问题作废", False),
)


def bridge_shown(message: str) -> dict[str, str] | None:
    """What the 产出 drawer shows of a bridge message (TASK_KINDS), or None."""
    for rx, cause, whole in TASK_KINDS:
        m = rx.match(message)
        if m:
            return {"by": "bridge", "cause": cause(m), "text": message if whole else message.split("\n", 1)[0]}
    return None


def _num(val: Any, default: float = 0) -> float:
    return val if isinstance(val, (int, float)) and not isinstance(val, bool) else default


def first_line(text: Any) -> str:
    return str(text or "").split("\n", 1)[0].strip()


def find_agent(mgr: Any, agent_id: str | None) -> Any | None:
    """A role's agent by id, else None."""
    if mgr is None or not agent_id:
        return None
    try:
        return mgr.get(agent_id)
    except Exception:  # noqa: BLE001
        return None


def find_by_tag(mgr: Any, parent: str, match: Callable[[str], bool]) -> Any | None:
    """The newest agent of *parent* whose task's first line passes *match*: finds one whose id never reached run.json
    (the app stopped between the start and the save), so it is adopted instead of started twice."""
    try:
        infos = list(mgr.all_agents)
    except Exception:  # noqa: BLE001
        infos = []
    hits = [i for i in infos if getattr(i, "parent_session_key", "") == parent and match(first_line(getattr(i, "task", "")))]
    return max(hits, key=lambda i: _num(getattr(i, "started", 0))) if hits else None


async def cancel(mgr: Any, agent_id: str) -> bool:
    try:
        return bool(await mgr.cancel(agent_id))
    except Exception:  # noqa: BLE001
        return False


async def cancel_parent(mgr: Any, parent: str) -> None:
    """Every agent of *parent* still going (catches one started while the run was being stopped)."""
    try:
        await mgr.cancel_for_parent(parent)
    except Exception:  # noqa: BLE001
        pass


def agent_fields(info: Any) -> dict[str, Any]:
    """What the sequencer and the board read of a role's agent, read defensively."""
    def g(name: str, default: Any = None) -> Any:
        return getattr(info, name, default)

    error, stopped = str(g("error", "") or ""), bool(g("user_stopped", False))
    queued = bool(g("queued", False))
    return {
        "id": str(g("id", "") or ""), "done": bool(g("done", False)), "queued": queued,
        "queued_reason": str(g("queued_reason", "") or "") or ("在排队，等 KiroCrew 开始这个会话" if queued else "") or None,
        "result": str(g("result", "") or ""), "text": str(g("streaming_text", "") or ""), "error": error or None,
        "outcome": "stopped" if stopped else ("failed" if error else "completed"),
        "turns": int(_num(g("turns"))), "tool_count": int(_num(g("tool_count"))), "last_tool": str(g("last_tool", "") or ""),
        "last_activity": _num(g("last_activity"), 0) or None, "started": _num(g("started"), 0) or None,
        "stalled": bool(g("stalled", False)), "awaiting": bool(g("_awaiting_approval", False)),
    }


class SessionInfo:
    """What ``agent_fields`` reads of a role's agent, plus what a session needs."""

    conversation_key = ""
    result_path = ""
    _awaiting_approval = False

    def __init__(self, **kw: Any) -> None:
        self.id = ""
        self.task = ""
        self.parent_session_key = ""
        self.slot: str | None = None
        self.title = ""
        self.folder = ""
        self.cwd = ""
        self.model = ""
        self.conv_root: str | None = None  # the session's first info: what a fix round continues
        self.send_ids: list[str] = []
        self.requested = time.time()
        self.started: float | None = None
        self.sent_at: float | None = None
        self.done = False
        self.queued = True
        self.queued_reason: str | None = "正在开 KiroCrew 会话"
        self.result = ""
        self.streaming_text = ""
        self.error: str | None = None
        self.user_stopped = False
        self.turns = 0
        self.tool_count = 0
        self.last_tool = ""
        self.last_activity: float | None = None
        self.stalled = False
        self.credits: float | None = None
        self.calls: list[dict[str, Any]] = []
        self.resends = 0
        self.seen_busy = False
        self.idle = 0
        self.missing = 0
        self.sig = ""
        self.agent = ""        # the Crew member asked for
        self.agent_kind = ""   # what the session got: member, template, or "" (Crew's default agent)
        self.nudges = 0        # times a cut-short turn was continued
        self.root_folder = ROOT_FOLDER  # the sidebar folder its requirement's folder goes under
        self.repo_folder = ""  # the folder between root_folder and the requirement's: its repo ("": none)
        self.project_dir: str | None = None  # the folder's project directory (default: the session's cwd)
        self.slot_name = ""    # an exact slot name (the bridge names runner slots after the run id)
        self.first_send_id = ""  # the first message's sendId (the bridge uses the voucher id)
        self.strict_agent = False  # boot exactly this template of ~/.kiro/agents, or fail
        self.resend_ok = True  # a turn Kiro Crew refused to start may be sent again
        self.nudge_ok = True   # a cut-short turn may be told to carry on (the sample's team engine only)
        self.trust_ok = True   # set the slot to trust (permissions.sessionApproval)
        self.kind = ""         # local | runner (brain sessions)
        self.key = ""          # the requirement key or run id it belongs to
        self.memory_mode = "incognito"
        # what the 产出 drawer shows of this message, set by the code that wrote it ({by, cause, text}); None: nothing
        # (default deny: a message nobody vouched for, a person's words inside it, a message written before this field)
        self.shown: dict[str, str] | None = None
        for k, v in kw.items():
            setattr(self, k, v)

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in _FIELDS}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SessionInfo":
        return cls(**{k: d[k] for k in _FIELDS if k in d})


def tool_call(m: dict[str, Any], scrub: Callable[[str], str]) -> dict[str, Any]:
    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
    name = str(meta.get("tool_name") or "") or "tool"
    detail = str(m.get("content") or "").replace("🔧", "").strip()
    raw = meta.get("input")
    try:
        args = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else raw
    except ValueError:
        args = None
    if isinstance(args, dict):
        edit = name in ("write", "fs_write") or meta.get("kind") == "edit"     # an edit's command is create / strReplace
        for k in ("path", "file_path", "command") if edit else ("command", "path", "file_path", "pattern", "query"):
            if isinstance(args.get(k), str) and args[k].strip():
                detail = args[k]
                break
    tool = {"shell": "Running", "execute_bash": "Running", "write": "Writing", "fs_write": "Writing", "read": "Reading",
            "fs_read": "Reading", "glob": "Finding", "grep": "Searching", KNOWLEDGE_TOOL: "查知识库",
            "knowledge_list_sources": "看知识库来源"}.get(name, name[:1].upper() + name[1:])
    for word in (tool, name):  # KiroCrew's row text often starts with the tool's own word ("Reading a.md:1")
        if detail.lower().startswith(word.lower() + " "):
            detail = detail[len(word) + 1:]
            break
    detail = " ".join(scrub(detail).split())
    return {"at": _epoch(m.get("ts")), "tool": tool, "kind": str(meta.get("kind") or "") or None,
            "detail": (detail[:119] + "…") if len(detail) > 120 else (detail or None)}


CALL_KIND = {"read": "读文件", "edit": "写文件", "execute": "跑命令", "search": "搜索"}   # KiroCrew's meta.kind
KNOWLEDGE = ("查知识库", "看知识库来源")


def call_name(c: dict[str, Any]) -> str:
    """A call (tool_call's) in a word a person reads: 读文件 · 写文件 · 跑命令 · 搜索 · 查知识库, else 其他."""
    return c["tool"] if c["tool"] in KNOWLEDGE else CALL_KIND.get(c["kind"] or "", "其他")


def under_cwd(text: str, cwd: str) -> str:
    """A call's path or command with the session's project folder *cwd* left out of the paths in it. On Windows an
    agent writes such a path with '\\' or '/' and any letter case (C:\\Users\\me\\pay\\AGENTS.md), so either
    separator and case match there, and what follows the folder up to a space or quote is said with '/', as the
    repo's paths are on every system."""
    if not cwd:
        return text
    if os.name != "nt":
        return text.replace(cwd.rstrip("/") + "/", "")
    base = cwd.rstrip("\\/")
    if not base:
        return text
    folder = "".join(r"[\\/]+" if i % 2 else re.escape(p) for i, p in enumerate(re.split(r"([\\/]+)", base)))
    rx = re.compile(folder + r"[\\/]+([^\s\"'`]*)", re.IGNORECASE)
    return rx.sub(lambda m: m.group(1).replace("\\", "/"), text)


def tail(msgs: list[dict[str, Any]], scrub: Callable[[str], str], cwd: str = "") -> dict[str, Any] | None:
    """What a session did last, for the board's ticker: its newest tool call (its path said relative to the session's
    project *cwd*, scrubbed and cut by tool_call) and the last line of the agent's newest text, uncut (the board cuts it
    at a line end and the route scrubs it). Only tool and assistant rows are read: a person's typed words are user
    rows, never here."""
    call = next((m for m in reversed(msgs) if m.get("role") == "tool"), None)
    said = next((m for m in reversed(msgs) if m.get("role") == "assistant" and str(m.get("content") or "").strip()), None)
    if call is None and said is None:
        return None
    c = tool_call(call, lambda x: scrub(under_cwd(x, cwd))) if call is not None else None
    line = next((x.strip() for x in reversed(str(said.get("content")).splitlines()) if x.strip()), "") if said else ""
    return {"call": {"at": c["at"] or None, "tool": call_name(c), "detail": c["detail"]} if c else None,
            "said": line or None, "said_at": (_epoch(said.get("ts")) or None) if said else None}


def turn_count(rows: list[dict[str, Any]]) -> int:
    """The turns in *rows*, as 产出 cuts them (turns.py): a user row and the agent's work after it, up to the next user
    row. Not its replies: one turn often has several."""
    return sum(1 for m in rows if m.get("role") == "user")


def _credits(m: dict[str, Any]) -> float | None:
    v = ((m.get("meta") if isinstance(m.get("meta"), dict) else {}).get("turn_stats") or {}).get("credits")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class Spent:
    """What a transcript says it cost (spend) and where its time went, added up a row at a time, oldest first: a
    transcript read in parts adds up to what it says read whole."""

    def __init__(self) -> None:
        self.credits, self.reported, self.turns, self.subagents, self.unpaid = 0.0, 0, 0, 0, 0
        self.work = self.paid = False      # the turn the rows so far end in: the agent worked in it, it reported credits
        self.work_s, self.wait_s, self.waits = 0.0, 0.0, 0
        self.first_at: float | None = None     # the first message's time
        self.turn_at: float | None = None      # the message of the turn the rows so far end in
        self.last_at: float | None = None      # the newest row's time

    def add(self, rows: list[dict[str, Any]]) -> "Spent":
        for m in rows:
            role, c = m.get("role"), _credits(m)
            at = _epoch(m.get("ts")) or None if m.get("ts") else None
            if role == "user" and at is not None:
                if self.turn_at is not None and self.last_at is not None:
                    self.work_s += max(0.0, self.last_at - self.turn_at)
                    gap = at - self.last_at
                    self.wait_s += max(0.0, gap)
                    self.waits += gap >= WAIT_S
                self.first_at = self.first_at or at
                self.turn_at = self.last_at = at
            elif at is not None and self.turn_at is not None:
                self.last_at = max(self.last_at or at, at)
            if role == "user":
                self.unpaid += self.work and not self.paid
                self.turns += 1
                self.work = self.paid = False
            elif role in ("assistant", "tool"):
                self.work = True
            if c is not None:
                self.credits += c
                self.reported += 1
                self.paid = self.paid or role != "user"
            if role == "tool" and str((m.get("meta") if isinstance(m.get("meta"), dict) else {}).get("tool_name")
                                      or "") in SPAWN_TOOLS:
                self.subagents += 1
        return self

    def copy(self) -> "Spent":
        out = Spent()
        out.__dict__.update(self.__dict__)
        return out

    def result(self, busy: bool) -> dict[str, Any]:
        return {"credits": round(self.credits, 3) if self.reported else None, "turns": self.turns,
                "subagents": self.subagents, "unreported": self.unpaid + (self.work and not self.paid and not busy)}

    def times(self) -> dict[str, Any]:
        """The transcript's time: *work_s*, each turn from its message to its last row (the turn still going: so far);
        *wait_s* and *waits*, from a turn's end to the next message (each WAIT_S or longer counted once); *first_at*
        and *last_at*, its first message and its newest row."""
        open_turn = self.last_at - self.turn_at if self.turn_at is not None and self.last_at is not None else 0.0
        return {"work_s": round(self.work_s + max(0.0, open_turn), 1), "wait_s": round(self.wait_s, 1),
                "waits": self.waits, "first_at": self.first_at, "last_at": self.last_at}


def spend(rows: list[dict[str, Any]], busy: bool) -> dict[str, Any]:
    """What a transcript (oldest first) says it cost: *credits*, its replies' added up (None: none reported); *turns*
    (turn_count); *subagents*, the calls that started one (SPAWN_TOOLS: a subagent's credits are in no transcript this
    app reads); *unreported*, the turns the agent worked in that reported no credits (most often one cut short), the
    last one left out while the slot is *busy*: it is still at work."""
    return Spent().add(rows).result(busy)


def _ident(m: dict[str, Any]) -> tuple | None:
    """What tells a transcript row from another one at the same index (the transcript rewound or replaced, or the row
    edited): KiroCrew's id of it and what it says. None for a row without an id: its look-alike in another transcript
    (same words, same second) cannot be told from it."""
    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
    return (meta["mid"], m.get("role"), m.get("ts"), str(m.get("content") or "")) if meta.get("mid") else None


@dataclass(frozen=True)
class Mark:
    """Row *at* of a transcript as it was read: what is kept of the rows before it starts at row *start* (0: the
    transcript's first), and the next read starts at it (*ident* None: it never holds)."""
    at: int
    ident: tuple | None
    start: int


def _newest(at: float | None, rows: list[dict[str, Any]]) -> float | None:
    got = [x for x in [at] + [_epoch(m.get("ts")) for m in rows if m.get("ts")] if x]
    return max(got) if got else None


@dataclass
class Tally:
    """A slot's transcript before *mark*, added up for slot_stats: its spend, its last call and reply (tail reads
    them) and its newest time."""
    mark: Mark
    spent: Spent
    seen: list[dict[str, Any]]
    last_at: float | None

    @staticmethod
    def empty(start: int) -> "Tally":
        """Nothing kept: a read that starts at row *start*."""
        return Tally(Mark(start, None, start), Spent(), [], None)

    def settled(self, rows: list[dict[str, Any]], first: int) -> "Tally":
        """This tally with *rows* (the transcript from row *first* on) added to it, all but their newest SETTLE_BACK."""
        cut = len(rows) - SETTLE_BACK
        if cut <= 0:
            return self
        seen = self.seen + rows[:cut]
        last = [next((m for m in reversed(seen) if m.get("role") == "tool"), None),
                next((m for m in reversed(seen) if m.get("role") == "assistant" and str(m.get("content") or "").strip()),
                     None)]
        return Tally(Mark(first + cut, _ident(rows[cut]), self.mark.start), self.spent.copy().add(rows[:cut]),
                     [m for m in last if m is not None], _newest(self.last_at, rows[:cut]))


def requirement_credits(rows: list[dict[str, Any]], elsewhere: str | None = None) -> dict[str, Any]:
    """A requirement's credits from its sessions this machine reads (*rows*: service._sessions_snapshot's, each session
    once): {total, whole, missing}. *missing*: what the total leaves out, a line each (*elsewhere*: sessions this
    machine cannot read, said by the caller); *whole*: nothing is. The total is never shown as whole when it is not."""
    got = [float(r["credits"]) for r in rows if r.get("credits") is not None]
    missing = ["「%s」太长，最早的部分没读到，没算进来" % (r.get("title") or r.get("slot")) for r in rows if r.get("whole") is False]
    n = sum(int(r.get("subagents") or 0) for r in rows)
    if n:
        missing.append("起过 %d 次子代理（比如审查）：子代理的 credits KiroCrew 不报给这里，没算进来" % n)
    n = sum(int(r.get("unreported") or 0) for r in rows)
    if n:
        missing.append("%d 轮没报 credits（多半是中途被停了），没算进来" % n)
    if elsewhere:
        missing.append(elsewhere)
    return {"total": round(sum(got), 3) if got else None, "whole": not missing, "missing": missing}


def _epoch(stamp: Any) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _inside(by_id: dict[str, dict[str, Any]], f: dict[str, Any], top: str) -> bool:
    """*f* lies somewhere under the folder *top* (a parent chain with a loop ends the walk)."""
    seen: set[str] = set()
    cur = str(f.get("parent_id") or "")
    while cur and cur not in seen:
        if cur == top:
            return True
        seen.add(cur)
        cur = str((by_id.get(cur) or {}).get("parent_id") or "")
    return False


def _path(folders: list[dict[str, Any]], fid: str) -> str:
    """Where the folder *fid* is in the sidebar: its names from the top, 「A › B」."""
    by_id = {str(f.get("id")): f for f in folders}
    names: list[str] = []
    while fid in by_id and len(names) < len(by_id):
        names.insert(0, str(by_id[fid].get("name") or ""))
        fid = str(by_id[fid].get("parent_id") or "")
    return " › ".join(names)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")[:40] or "run"


class SessionManager:
    sessions = True

    def __init__(self, gw: Any, *, app: str, state_file: Path, log: Any, now: Callable[[], float] = time.time,
                 scrub: Callable[[str], str] = lambda s: s) -> None:
        self.gw, self.app, self.state_file, self.log, self.now, self.scrub = gw, app, Path(state_file), log, now, scrub
        self._infos: dict[str, SessionInfo] = {}
        self._folders: dict[str, dict[str, Any]] = {}  # parent → {id, name, root, root_name, repo, repo_name}
        self._stats: dict[str, dict[str, Any]] = {}    # slot → what slot_stats() answers
        self._tails: dict[str, dict[str, Any] | None] = {}   # slot → what it did last (tail): live only, never saved
        self._tally: dict[str, Tally] = {}             # slot → its transcript's final rows, added up: live only
        self._kept: "collections.OrderedDict[str, tuple[Mark, list[dict[str, Any]]]]" = collections.OrderedDict()
        self._folder_lock: asyncio.Lock | None = None  # made on the loop (Python 3.9 binds a Lock at creation)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._dirty = False
        self._polls = 0
        self.max_concurrent = 16

    # ---- persistence ----------------------------------------------------------------------------------- #

    def load(self) -> None:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for d in data.get("infos", []):
            if isinstance(d, dict) and str(d.get("id", "")).startswith(PREFIX):
                info = SessionInfo.from_dict(d)
                if not info.done and info.queued and not info.slot:  # it was being opened when the app stopped
                    info.done, info.error = True, "app 重启时这个会话还没开好：再点一次「打开会话」"
                self._infos[info.id] = info
        self._folders = {k: v for k, v in (data.get("folders") or {}).items() if isinstance(v, dict)}
        self._stats = {k: v for k, v in (data.get("stats") or {}).items() if isinstance(v, dict)}

    def _save_now(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        keep = sorted(self._infos.values(), key=lambda i: i.requested)[-400:]
        slots = {i.slot for i in keep if i.slot}
        text = json.dumps({"infos": [i.to_dict() for i in keep], "folders": self._folders,
                           "stats": {k: v for k, v in self._stats.items() if k in slots}}, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=self.state_file.parent, prefix=".sessions.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_file)

    async def save(self) -> None:
        if self._dirty:
            self._dirty = False
            await asyncio.to_thread(self._save_now)

    # ---- the agent manager surface ----------------------------------------------------------------------- #

    def get(self, agent_id: str) -> SessionInfo | None:
        return self._infos.get(agent_id)

    @property
    def all_agents(self) -> list[SessionInfo]:
        return list(self._infos.values())

    @property
    def running_count(self) -> int:
        return sum(1 for i in self._infos.values() if not i.done and not i.queued)

    @property
    def queued_count(self) -> int:
        return sum(1 for i in self._infos.values() if not i.done and i.queued)

    def spawn_session(self, task: str, *, parent_session_key: str, cwd: str, model: str | None = None, title: str = "",
                      folder: str = "", agent: str = "", **opts: Any) -> SessionInfo:
        """A new session (synchronous: it is opened in the background, on the next poll). *opts*: SessionInfo fields
        (root_folder, project_dir, strict_agent, resend_ok, nudge_ok, trust_ok, kind, key …)."""
        info = self._new_info(task, parent_session_key, cwd, model, title, folder, agent, opts)
        self._background(self._open(info))
        return info

    async def open_session(self, task: str, *, parent_session_key: str, cwd: str, model: str | None = None,
                           title: str = "", folder: str = "", agent: str = "", **opts: Any) -> SessionInfo:
        """Like spawn_session, but opened now: the answer has the slot key (or the error)."""
        info = self._new_info(task, parent_session_key, cwd, model, title, folder, agent, opts)
        await self._open(info)
        return info

    def _new_info(self, task: str, parent: str, cwd: str, model: str | None, title: str, folder: str, agent: str,
                  opts: dict[str, Any]) -> SessionInfo:
        known = set(_FIELDS)
        info = SessionInfo(id=PREFIX + secrets.token_hex(5), task=task, parent_session_key=parent, cwd=cwd,
                           model=model or "", title=title or "agent", folder=folder or parent,
                           requested=self.now(), agent=agent or "", **{k: v for k, v in opts.items() if k in known})
        info.conv_root = info.id
        self._infos[info.id] = info
        self._dirty = True
        return info

    async def continue_conversation_async(self, conv_id: str, task: str, *, parent_session_key: str,
                                          shown: dict[str, str] | None = None, **_: Any) -> SessionInfo:
        """The next turn in the session of *conv_id* (a later message keeps the session's whole conversation). *shown*:
        what the 产出 drawer may show of *task* (SessionInfo.shown)."""
        root = self._infos.get(conv_id)
        info = SessionInfo(id=PREFIX + secrets.token_hex(5), task=task, parent_session_key=parent_session_key,
                           requested=self.now(), conv_root=conv_id, shown=shown)
        self._infos[info.id] = info
        self._dirty = True
        if root is None or not root.slot:
            info.done, info.error = True, "找不到这个会话了：先点「打开会话」，再试一次"
            return info
        busy = [i for i in self._infos.values() if i.slot == root.slot and not i.done and i is not info]
        if busy:
            info.done, info.error = True, "这个会话还在做上一轮：等它做完再试一次"
            return info
        self._inherit(info, root)
        try:
            await self._send(info)
        except Exception as exc:  # noqa: BLE001
            info.done, info.error = True, f"没送进会话：{said(exc)}"[:300]
            self.log.warning(self.app + ": sending to session %s failed: %s", root.slot, exc)
            return info
        info.queued, info.queued_reason, info.started = False, None, self.now()
        return info

    @staticmethod
    def _inherit(info: SessionInfo, root: SessionInfo) -> None:
        info.slot, info.title, info.folder, info.cwd, info.model = root.slot, root.title, root.folder, root.cwd, root.model
        info.agent, info.agent_kind = root.agent, root.agent_kind
        info.resend_ok, info.nudge_ok, info.kind, info.key = root.resend_ok, root.nudge_ok, root.kind, root.key
        info.root_folder, info.strict_agent = root.root_folder, root.strict_agent

    async def cancel(self, agent_id: str) -> bool:
        info = self._infos.get(agent_id)
        if info is None or info.done:
            return False
        if info.slot:
            try:
                await self.gw.stop(info.slot)
            except Exception as exc:  # noqa: BLE001
                self.log.info(self.app + ": stopping session %s: %s", info.slot, exc)
        info.done, info.user_stopped = True, True
        self._dirty = True
        return True

    async def cancel_for_parent(self, parent: str) -> None:
        await asyncio.gather(*(self.cancel(i.id) for i in list(self._infos.values()) if i.parent_session_key == parent))

    # ---- what the views read --------------------------------------------------------------------------- #

    def credits_of(self, agent_id: str) -> float | None:
        info = self._infos.get(agent_id)
        return info.credits if info is not None else None

    def slot_of(self, agent_id: str | None) -> str | None:
        info = self._infos.get(agent_id or "")
        return info.slot if info is not None else None

    def recent(self, agent_id: str | None) -> list[dict[str, Any]]:
        info = self._infos.get(agent_id or "")
        return list(info.calls[-8:]) if info is not None else []

    def history(self, agent_id: str) -> list[dict[str, Any]]:
        info = self._infos.get(agent_id)
        return list(info.calls) if info is not None else []

    def folder_of(self, parent: str) -> dict[str, Any] | None:
        return self._folders.get(parent)

    def roots(self, *, key: str | None = None, kind: str | None = None) -> list[SessionInfo]:
        """The sessions this app opened (their first info), newest last; of one requirement / run, of one kind."""
        out = [i for i in self._infos.values() if i.conv_root == i.id and (key is None or i.key == key)
               and (kind is None or i.kind == kind)]
        return sorted(out, key=lambda i: i.requested)

    def slot_stats(self, slot: str | None) -> dict[str, Any] | None:
        """{credits, turns, subagents, unreported (spend), busy, awaiting, last_activity, missing, error, whole} of a slot
        this app opened (None: unknown); *whole*: they are its whole transcript's (False: past TRANSCRIPT_PAGES pages)."""
        return dict(self._stats[slot]) if slot and slot in self._stats else None

    def slot_tail(self, slot: str | None) -> dict[str, Any] | None:
        """What a slot this app opened did last (tail), as of its latest read; None before one."""
        return self._tails.get(slot or "")

    def slot_credits(self, slot: str | None) -> float | None:
        """The credits of one session (slot): its whole transcript's (slot_stats) once read, else the sum of the turns
        this app sent to it (each its own info); None while none of them has reported any. The one number a session's
        row shows and its requirement's total adds up."""
        if not slot:
            return None
        c = (self._stats.get(slot) or {}).get("credits")
        if c is not None:
            return round(float(c), 3)
        got = [float(x.credits) for x in self._infos.values() if x.slot == slot and x.credits is not None]
        return round(sum(got), 3) if got else None

    def credits_by_key(self) -> dict[str, float]:
        """Credits per requirement key / run id over every slot this app opened for it (each slot counted once, as
        slot_credits says it)."""
        out: dict[str, float] = {}
        seen: set[str] = set()
        for i in self._infos.values():
            if not i.key or not i.slot or i.slot in seen:
                continue
            seen.add(i.slot)
            c = self.slot_credits(i.slot)
            if c is not None:
                out[i.key] = round(out.get(i.key, 0.0) + c, 3)
        return out

    async def transcript(self, slot: str, until: Callable[[dict[str, Any]], bool] | None = None
                         ) -> tuple[list[dict[str, Any]], bool]:
        """A slot's whole transcript, oldest first, read a page at a time from its newest row back; and whether it is
        whole (read to its first row: past TRANSCRIPT_PAGES pages its oldest rows are left out). *until*: stop after
        the first page with a row it passes (the rows before that page are not read: not whole). A row added while it
        is read is after the first page's end, so nothing is read twice or skipped."""
        rows, start = await self._pages(slot, until=until)
        return rows, start == 0

    async def _pages(self, slot: str, until: Callable[[dict[str, Any]], bool] | None = None, since: int | None = None
                     ) -> tuple[list[dict[str, Any]], int]:
        """transcript()'s read, and the index of its first row (0: the transcript's first). *since*: stop after the
        page that holds row *since*."""
        pages: list[list[dict[str, Any]]] = []
        before: int | None = None
        start = 0
        for _ in range(TRANSCRIPT_PAGES):
            page, nxt = await self.gw.page(slot, before)
            pages.append(page)
            if nxt is None:
                start = 0
                break
            start = nxt
            if since is not None and nxt <= since:
                break
            if until is not None and any(until(m) for m in page):
                break
            if before is not None and nxt >= before:   # a cursor that does not move back: stop rather than loop
                break
            before = nxt
        return [m for p in reversed(pages) for m in p], start

    async def kept_transcript(self, slot: str) -> tuple[list[dict[str, Any]], bool]:
        """transcript(slot), its final rows (all but the newest SETTLE_BACK) kept from the last read of it: a read
        goes back only to them. Kept for the slots read last, KEPT_ROWS rows in all: one with more is read whole."""
        kept = self._kept.get(slot)
        rows, first, mark = await self._after(slot, kept[0] if kept else None)
        start = mark.start if mark is not None else first
        rows = (kept[1] if kept and mark is not None else []) + rows
        cut = len(rows) - SETTLE_BACK
        self._kept.pop(slot, None)
        if 0 < cut <= KEPT_ROWS:
            self._kept[slot] = (Mark(start + cut, _ident(rows[cut]), start), rows[:cut])
            while sum(len(k[1]) for k in self._kept.values()) > KEPT_ROWS:
                self._kept.popitem(last=False)
        return rows, start == 0

    async def _after(self, slot: str, mark: Mark | None) -> tuple[list[dict[str, Any]], int, Mark | None]:
        """The rows of *slot*'s transcript from *mark* on, and the index of the first. With no mark, or one that no
        longer holds (the row there is another one), as far back as transcript() reads, and no mark."""
        if mark is not None and mark.ident is not None:
            rows, start = await self._pages(slot, since=mark.at)
            i = mark.at - start
            if 0 <= i < len(rows) and _ident(rows[i]) == mark.ident:
                return rows[i:], mark.at, mark
        rows, start = await self._pages(slot)
        return rows, start, None

    def sent(self, slot: str) -> dict[str, dict[str, str] | None]:
        """What this app showed of each message it sent into *slot*, by sendId (SessionInfo.shown; None: nothing)."""
        return {sid: i.shown for i in self._infos.values() if i.slot == slot for sid in i.send_ids}

    # ---- opening, sending, watching -------------------------------------------------------------------- #

    def _background(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @contextlib.asynccontextmanager
    async def _folders_held(self) -> AsyncIterator[None]:
        """One change to KiroCrew's folders at a time, in this process and across starts of this app on its data dir
        (a file lock, polled so the loop never waits on it; it goes with the process): two starts at once make one
        repo folder, the second finding the first's."""
        if self._folder_lock is None:
            self._folder_lock = asyncio.Lock()
        async with self._folder_lock:
            try:
                self.state_file.parent.mkdir(parents=True, exist_ok=True)
                fh = open(self.state_file.with_name(".folders.lock"), "a+b")
            except OSError:     # a data dir the app cannot write (it saves nothing either): this process's lock only
                yield
                return
            with fh:
                deadline = time.monotonic() + FOLDER_LOCK_WAIT_S
                while not filelock.try_lock(fh):
                    if time.monotonic() >= deadline:
                        raise filelock.LockTimeout("另一个 Brain 进程正在整理 KiroCrew 文件夹：等它结束后再试一次")
                    await asyncio.sleep(0.05)
                try:
                    yield
                finally:
                    filelock.unlock(fh)

    async def _folder_for(self, info: SessionInfo) -> str:
        async with self._folders_held():
            have = self._folders.get(info.parent_session_key)
            if have and have.get("id"):
                return str(have["id"])
            root_name = info.root_folder or ROOT_FOLDER
            folders = await self.gw.folders()
            root = next((f for f in folders if f.get("name") == root_name and not f.get("parent_id")
                         and f.get("owner_app") in (self.app, None, "")), None)
            if root is None:
                root = await self.gw.create_folder(root_name)
            at = str(root.get("id") or "")
            repo = await self._repo_folder(folders, root_name, at, info.repo_folder) if info.repo_folder else ""
            if info.project_dir is not None:
                project_dir = info.project_dir or None
            else:  # the sample's layout: <run>/wt/<role> → the run's folder
                run_dir = str(Path(info.cwd).parents[1]) if info.cwd and len(Path(info.cwd).parents) > 1 else None
                project_dir = run_dir
            sub = await self.gw.create_folder(info.folder[:60], parent_id=repo or at,
                                              project_dir=project_dir if project_dir and Path(project_dir).is_dir() else None)
            rec = {"id": str(sub.get("id") or ""), "name": info.folder[:60], "root": at, "root_name": root_name}
            if repo:
                rec.update(repo=repo, repo_name=info.repo_folder[:60])
            self._folders[info.parent_session_key] = rec
            self._dirty = True
            return rec["id"]

    def _repo_known(self, folders: list[dict[str, Any]], root_name: str, root_id: str,
                    name: str) -> dict[str, Any] | None:
        """This app's folder of repo *name*: the one its records name while it is there (a person may have renamed or
        moved it), else its folder of that name right under *root_id* (a person's of that name is not it: KiroCrew
        lets an app nest only in its own); None for neither."""
        mine = {str(f.get("id")): f for f in folders if f.get("owner_app") == self.app}
        got = next((mine[r["repo"]] for r in self._folders.values() if r.get("repo_name") == name
                    and r.get("root_name") == root_name and r.get("repo") in mine), None)
        return got or next((f for f in mine.values() if str(f.get("parent_id") or "") == root_id
                            and f.get("name") == name), None)

    async def _repo_folder(self, folders: list[dict[str, Any]], root_name: str, root_id: str, name: str) -> str:
        """The id of this app's folder of repo *name* (_repo_known), made right under *root_id* when there is none.
        *folders* gets the new one."""
        name = name[:60]
        got = self._repo_known(folders, root_name, root_id, name)
        if got is None:
            got = await self.gw.create_folder(name, parent_id=root_id)
            folders.append(got)
        return str(got.get("id") or "")

    async def regroup(self, repo_of: Callable[[str], str]) -> list[dict[str, Any]]:
        """Each requirement folder this app made before it had repo folders, or whose repo folder a person deleted
        (KiroCrew put it at the top level), moved into its repo's folder (*repo_of*: a session key's repo name, "" for
        none); one already in place (a person dragged it in: it counts), hidden, somewhere a person moved it, in a root
        that is a person's or holding a folder that is not this app's is left as it is (KiroCrew would refuse the last
        two; the repo folder is made for it all the same). Rerun on every start and while some stay. The ones that
        stay: 设置's rows saying so, one for a person's root. GatewayError: KiroCrew was not read."""
        async with self._folders_held():
            todo = [(rec, repo_of(k)[:60]) for k, rec in self._folders.items() if rec.get("root")]
            todo = [(rec, name) for rec, name in todo if name]
            if not todo:
                return []
            folders = await self.gw.folders()
            by_id = {str(f.get("id")): f for f in folders}
            stuck: list[dict[str, Any]] = []
            for rec, name in todo:
                f = by_id.get(str(rec.get("id")))
                if f is None or f.get("owner_app") != self.app or f.get("hidden") or rec.get("repo") in by_id:
                    continue
                root, root_name = by_id.get(rec["root"]) or {}, rec.get("root_name") or ROOT_FOLDER
                parent, known = str(f.get("parent_id") or ""), self._repo_known(folders, root_name, rec["root"], name)
                if known is not None and parent == str(known.get("id")):
                    rec.update(repo=parent, repo_name=name)
                    self._dirty = True
                    continue
                stranded = bool(rec.get("repo")) and not parent     # its repo folder deleted: KiroCrew put it on top
                if parent != rec["root"] and not stranded:
                    continue
                if root.get("owner_app") != self.app:   # a person's: KiroCrew lets the app make nothing in it
                    in_use = not root.get("parent_id") and root.get("name") == root_name   # new sessions go in it
                    if in_use and folder_root(root_name) not in stuck:
                        stuck.append(folder_root(root_name))
                    continue
                into = _path(folders, rec["root"]) + " › " + name
                try:
                    repo = await self._repo_folder(folders, root_name, rec["root"], name)
                    into = _path(folders, repo)
                    if any(g.get("owner_app") != self.app and _inside(by_id, g, rec["id"]) for g in folders):
                        why = FOREIGN_INSIDE
                    else:
                        await self.gw.move_folder(rec["id"], repo)
                        rec.update(repo=repo, repo_name=name)
                        self._dirty = True
                        continue
                except GatewayError as exc:
                    why = said(exc)
                    self.log.info(self.app + ": moving folder %s into %s: %s", rec["id"], name, exc)
                stuck.append(folder_stuck(str(f.get("name") or rec.get("name") or ""), into, why))
            return stuck

    async def _open(self, info: SessionInfo) -> None:
        try:
            folder_id = await self._folder_for(info)
            if info.slot_name:
                name = info.slot_name
            else:
                n = sum(1 for i in self._infos.values() if i.parent_session_key == info.parent_session_key and i.slot) + 1
                name = f"{self.app}-{_slug(info.parent_session_key.split(':')[-1])}-{n}-{secrets.token_hex(2)}"
            row = await self._create(info, name, folder_id)
            key = str(row.get("key") or row.get("name") or "")
            if not key:
                raise GatewayError(0, "KiroCrew 开了会话，却没回它的名字：再试一次", "no_key")
            info.slot = key
            self._stats.setdefault(key, {"credits": None, "turns": 0, "busy": False, "awaiting": False,
                                         "last_activity": None, "missing": False, "error": None,
                                         "opened_at": self.now()})
            if info.cwd:
                await self.gw.set_project(key, info.cwd)
            if info.trust_ok:
                await self.gw.trust(key)
            if info.task:
                await self._send(info)
                info.queued, info.queued_reason, info.started = False, None, self.now()
            else:  # opened without a first message: nothing to wait for
                info.queued, info.queued_reason, info.started, info.done = False, None, self.now(), True
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            info.done, info.error = True, f"开不了 KiroCrew 会话：{said(exc)}"[:300]
            self.log.warning(self.app + ": opening a session for %s failed: %s", info.title, exc)
        self._dirty = True

    async def _create(self, info: SessionInfo, name: str, folder_id: str) -> dict[str, Any]:
        """The slot. *strict_agent*: exactly the template ``info.agent`` of ~/.kiro/agents, or an error (a brain
        session must not fall back to an agent without Lean's hooks). Otherwise the sample's order: the member template
        ``<member>-template``, the Crew member, its template file of the same name, Crew's default agent."""
        if info.strict_agent:
            try:
                row = await self.gw.create_slot(name=name, title=info.title, folder_id=folder_id, model=info.model,
                                                memory_mode=info.memory_mode or "incognito", agent=info.agent,
                                                agent_kind="template")
            except GatewayError as exc:
                if exc.status in (400, 404, 409):
                    fix = "在设置里点「%s」" % AGENT_NEW if info.agent == LOCAL_AGENT else "先在这台机器上装上它"
                    raise GatewayError(exc.status, f"KiroCrew 里没有 {info.agent}：{fix}，再试一次",
                                       exc.code or "agent_choice_unavailable", exc.path) from None
                raise
            info.agent_kind = "template"
            return row
        tries = ([("template", info.agent + TEMPLATE_SUFFIX), ("member", info.agent), ("template", info.agent)]
                 if info.agent else []) + [("", "")]
        for kind, agent in tries:
            try:
                row = await self.gw.create_slot(name=name, title=info.title, folder_id=folder_id, model=info.model,
                                                agent=agent, agent_kind=kind)
            except GatewayError as exc:
                if kind and exc.status in (400, 404, 409):
                    self.log.info(self.app + ": %s as a %s is not there (%s), trying the next", agent, kind, exc.code)
                    continue
                raise
            info.agent_kind = kind
            return row
        raise GatewayError(409, f"开不了 {info.agent} 的会话", "agent_choice_unavailable")  # pragma: no cover

    def knowledge_hits(self, agent_id: str | None) -> list[dict[str, Any]]:
        info = self._infos.get(agent_id or "")
        return [c for c in (info.calls if info is not None else []) if c.get("tool") == "查知识库"]

    def agent_of(self, agent_id: str | None) -> dict[str, str] | None:
        info = self._infos.get(agent_id or "")
        return {"name": info.agent, "kind": info.agent_kind} if info is not None and info.agent else None

    async def _send(self, info: SessionInfo) -> None:
        sid = info.first_send_id if info.first_send_id and not info.send_ids else f"{info.id}-{len(info.send_ids)}"
        info.send_ids.append(sid)
        info.sent_at, info.idle, info.seen_busy, info.sig = self.now(), 0, False, ""
        info.last_activity = info.sent_at
        self._dirty = True
        await self.gw.send(str(info.slot), info.task, sid)

    async def _nudge(self, info: SessionInfo, why: str) -> None:
        """The sample's team engine only (``nudge_ok``): a cut-short turn is told to carry on."""
        info.nudges += 1
        sid = f"{info.id}-{len(info.send_ids)}"
        info.send_ids.append(sid)
        info.sent_at, info.idle, info.seen_busy, info.sig = self.now(), 0, False, ""
        info.last_activity = info.sent_at
        info.last_tool = f"中断了（{why}），编排器让它接着做（第 {info.nudges} 次）"
        self._dirty = True
        self.log.info(self.app + ": session %s was cut short (%s), continuing (%d)", info.slot, why, info.nudges)
        await self.gw.send(str(info.slot), "（编排器）你上一轮被中断了：" + why + "。你已经做的改动都在工作目录里：先 `git status`、"
                           "`git log --oneline -3` 看一眼做到哪了，再接着把原来的任务做完；做完照原来的要求提交，最后一条回复的第一行写 `DONE: ` 加一句话总结。", sid)

    async def poll(self) -> None:
        """One look: a single listing, then the transcript of each live turn; every STATS_EVERY polls also the whole
        transcript of every slot this app opened (credits, turns)."""
        self._polls += 1
        live = [i for i in self._infos.values() if not i.done and i.slot and not i.queued]
        tracked = [k for k, st in self._stats.items() if not st.get("missing")]
        deep = bool(tracked) and self._polls % STATS_EVERY == 1
        if live or deep:
            try:
                rows = {str(r.get("key") or ""): r for r in await self.gw.slots()}
            except Exception as exc:  # noqa: BLE001
                self.log.info(self.app + ": listing sessions failed: %s", exc)
                rows = None
            if rows is not None:
                await asyncio.gather(*(self._update(i, rows.get(str(i.slot))) for i in live), return_exceptions=True)
                if deep:
                    await asyncio.gather(*(self._stat(k, rows.get(k)) for k in tracked), return_exceptions=True)
        await self.save()

    async def _stat(self, slot: str, row: dict[str, Any] | None) -> None:
        st = self._stats.setdefault(slot, {})
        if row is None:
            st["misses"] = int(st.get("misses") or 0) + 1
            if st["misses"] >= MISSING_POLLS:
                st["missing"], st["busy"] = True, False
            self._dirty = True
            return
        st["misses"] = 0
        st["busy"] = bool(row.get("running") or row.get("pending_approval") or int(row.get("queue_depth") or 0))
        st["awaiting"] = bool(row.get("pending_approval"))
        kept = self._tally.get(slot)
        try:
            msgs, first, mark = await self._after(slot, kept.mark if kept else None)
        except Exception as exc:  # noqa: BLE001
            st["error"] = f"{exc}"[:200]
            self._dirty = True
            return
        kept = kept if mark is not None else Tally.empty(first)
        spent = kept.spent.copy().add(msgs)
        got = spent.result(st["busy"])
        st.update(got, **spent.times(), credits=got["credits"] if got["credits"] is not None else st.get("credits"),
                  whole=kept.mark.start == 0, last_activity=_newest(kept.last_at, msgs) or st.get("last_activity"),
                  error=None)
        self._tails[slot] = tail(kept.seen + msgs, self.scrub, (self.by_slot(slot) or SessionInfo()).cwd)
        later = kept.settled(msgs, first)
        if later is not kept:
            self._tally[slot] = later
        self._dirty = True

    async def _update(self, info: SessionInfo, row: dict[str, Any] | None) -> None:
        now = self.now()
        if row is None:
            info.missing += 1
            if info.missing >= MISSING_POLLS:
                info.done, info.error = True, "KiroCrew 里找不到这个会话了（被关掉或删掉了）：要接着做，点「此刻」里的「打开会话」开一个新的"
                self._dirty = True
            return
        info.missing = 0
        busy = bool(row.get("running") or row.get("pending_approval") or int(row.get("queue_depth") or 0))
        info._awaiting_approval = bool(row.get("pending_approval"))

        def ours(m: dict[str, Any]) -> bool:
            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            return m.get("role") == "user" and meta.get("sendId") in info.send_ids

        try:
            msgs, whole = await self.transcript(str(info.slot), until=ours)
        except Exception as exc:  # noqa: BLE001
            self.log.info(self.app + ": reading session %s failed: %s", info.slot, exc)
            return
        mine = next((idx for idx in range(len(msgs) - 1, -1, -1) if ours(msgs[idx])), None)
        after = msgs[mine + 1:] if mine is not None else []
        self._tails[str(info.slot)] = tail(msgs, self.scrub, info.cwd)
        calls = [tool_call(m, self.scrub) for m in after if m.get("role") == "tool"]
        replies = [m for m in after if m.get("role") == "assistant" and str(m.get("content") or "").strip()]
        errors = [m for m in after if m.get("role") == "error"]
        info.calls, info.tool_count = calls[-HISTORY:], len(calls)
        info.turns = turn_count(msgs[mine:]) if mine is not None else 0
        if calls:
            info.last_tool = f"{calls[-1]['tool']} {calls[-1]['detail'] or ''}".strip()
        spent = [((m.get("meta") or {}).get("turn_stats") or {}).get("credits") for m in replies]
        vals = [float(v) for v in spent if isinstance(v, (int, float))]
        info.credits = round(sum(vals), 3) if vals else info.credits
        sig = f"{len(after)}:{len(str(after[-1].get('content') or '')) if after else 0}"
        if sig != info.sig:
            info.sig, info.last_activity = sig, now
        info.stalled = busy and now - float(info.last_activity or now) > STALL_S
        self._dirty = True
        quiet = now - float(info.last_activity or now)
        if info.nudge_ok and busy and quiet > STUCK_S and info.nudges < NUDGES:  # hung: stop the turn, then carry on
            try:
                await self.gw.stop(str(info.slot))
            except Exception as exc:  # noqa: BLE001
                self.log.info(self.app + ": stopping stuck session %s: %s", info.slot, exc)
            await self._nudge(info, f"{int(quiet)} 秒没有任何动静")
            return
        last = after[-1] if after else None
        if (info.nudge_ok and not busy and last is not None and last.get("role") == "error" and (calls or replies)
                and info.nudges < NUDGES
                and TRANSIENT.search(f"{last.get('content') or ''} {(last.get('meta') or {}).get('code') or ''}")):
            await self._nudge(info, "模型后端临时出错")
            return
        if errors and not replies and not calls and not busy:
            if info.resend_ok and info.resends < RESENDS:  # Kiro Crew did not start the turn (memory_unavailable …)
                info.resends += 1
                self.log.info(self.app + ": session %s refused the turn (%s), sending again", info.slot,
                              ((errors[-1].get("meta") or {}).get("code") or "error"))
                await self._send(info)
                return
        # sent again only when the whole transcript has no row of it: a session that took the message never gets it twice
        if (mine is None and whole and not busy and now - float(info.sent_at or now) > NO_START_S and info.resend_ok
                and info.resends < RESENDS):
            info.resends += 1
            await self._send(info)
            return
        if busy:
            info.seen_busy, info.idle = True, 0
            return
        info.idle += 1
        if info.idle < IDLE_POLLS or not (replies or errors or (info.seen_busy and info.idle >= IDLE_POLLS + 1)):
            return
        # a runner's turn whose last row is KiroCrew's error was cut short, whatever it wrote before (adapter_turn)
        cut = info.kind == "runner" and last is not None and last.get("role") == "error"
        if replies:
            info.result = str(replies[-1].get("content") or "")
            info.streaming_text = "\n\n".join(str(m.get("content") or "") for m in replies)[-20000:]
        if errors and (cut or not replies):   # KiroCrew's own words stay in the session (and the log)
            info.error = "这一轮 KiroCrew 报错了：打开会话看它的原话"
            self.log.info(self.app + ": session %s ended its turn with an error: %s", info.slot,
                          str(errors[-1].get("content") or "")[:300])
        elif not replies:
            info.error = "这一轮结束了，但没有回复"
        info.done = True

    # ---- the bridge's KiroCrew surface (team/crewadapter.py calls these on the event loop) ----------------- #

    def by_slot(self, slot: str) -> SessionInfo | None:
        """The first info of the session in *slot*."""
        hits = [i for i in self._infos.values() if i.slot == slot and i.conv_root == i.id]
        return min(hits, key=lambda i: i.requested) if hits else None

    async def adapter_create(self, name: str, *, agent: str, model: str, memory_mode: str, title: str, folder: str,
                             parent: str, key: str, root_folder: str) -> dict[str, Any]:
        """Create the slot *name* (exactly) booting the template *agent*, in *folder* under *root_folder*; no message
        yet (the bridge sets the project, then sends). Raises GatewayError."""
        if self.by_slot(name) is not None:
            raise GatewayError(409, f"会话 {name} 已经开过了", "slot_exists")
        info = self._new_info("", parent, "", model, title, folder, agent,
                              {"slot_name": name, "strict_agent": True, "resend_ok": False, "nudge_ok": False,
                               "trust_ok": False, "kind": "runner", "key": key, "root_folder": root_folder,
                               "project_dir": "", "memory_mode": memory_mode or "incognito"})
        await self._open(info)
        if info.error:
            self._infos.pop(info.id, None)
            raise GatewayError(0, info.error, "open_failed")
        return {"key": info.slot}

    def _runner_slot(self, name: str) -> SessionInfo:
        info = self.by_slot(name)
        if info is None or info.kind != "runner":
            raise GatewayError(409, "会话 %s 不是桥开的" % name, "not_a_runner_slot")
        return info

    async def adapter_set_project(self, name: str, path: str) -> dict[str, Any]:
        """The project directory, then trust for this one slot: nobody is at the runner to approve tool calls."""
        info = self._runner_slot(name)
        await self.gw.set_project(name, path)
        await self.gw.trust(name)
        info.cwd = path
        self._dirty = True
        return {"ok": True}

    async def adapter_send(self, name: str, message: str, send_id: str) -> dict[str, Any]:
        """One message, delivered once (no automatic resend): a new turn of the slot, its sendId the bridge's. Only a
        runner slot opened through adapter_create. A message KiroCrew refused is a turn that failed at once. One it did
        not answer (cut off, timed out, a 5xx) may have landed: its turn is followed like any other, running until the
        transcript shows how it went, or until it is stopped."""
        root = self._runner_slot(name)
        info = SessionInfo(id=PREFIX + secrets.token_hex(5), task=message, parent_session_key=root.parent_session_key,
                           requested=self.now(), conv_root=root.id, first_send_id=send_id)
        self._inherit(info, root)
        info.resend_ok, info.nudge_ok, info.shown = False, False, bridge_shown(message)
        self._infos[info.id] = info
        self._dirty = True
        try:
            await self._send(info)
        except GatewayError as exc:
            if exc.refused:
                info.done, info.error = True, "KiroCrew 没收下这条消息：" + said(exc)
            raise
        finally:
            if not info.done:
                info.queued, info.queued_reason, info.started = False, None, self.now()
        return {"ok": True}

    async def adapter_stop(self, name: str) -> dict[str, Any]:
        self._runner_slot(name)
        await self.gw.stop(name)
        for i in self._infos.values():
            if i.slot == name and not i.done:
                i.done, i.user_stopped = True, True
        self._dirty = True
        return {"ok": True}

    async def adapter_slot(self, name: str) -> dict[str, Any]:
        self._runner_slot(name)
        return {"key": name, "messages": await self.gw.messages(name, limit=PAGE)}

    async def adapter_activity(self, name: str) -> dict[str, Any]:
        """Runner slot *name* as KiroCrew reads it with its newest ACTIVITY_ROWS rows: whether a turn runs, what is
        queued, how its newest turn ended (crewadapter.cut_off); and user_stopped: the app stopped the slot's newest
        turn (a person's 停止, or the bridge's stop)."""
        self._runner_slot(name)
        data = await self.gw.slot(name, limit=ACTIVITY_ROWS)
        last = next((i for i in reversed(list(self._infos.values())) if i.slot == name and i.task), None)
        return dict(data, user_stopped=last is not None and last.user_stopped)

    async def adapter_trust(self, name: str) -> dict[str, Any]:
        """Trust for runner slot *name* again: KiroCrew keeps it in memory, so a restart ends it."""
        self._runner_slot(name)
        await self.gw.trust(name)
        return {"ok": True}

    async def adapter_turn(self, name: str, send_id: str) -> str:
        """The turn the message *send_id* started in runner slot *name*: running; ended (the reply is in and the slot
        went idle); failed (it never went in, ended without a reply or with KiroCrew's error, was stopped, or the
        session is gone); unknown (no message of that sendId here)."""
        info = next((i for i in self._infos.values() if i.slot == name and i.kind == "runner"
                     and send_id in i.send_ids), None)
        if info is None:
            return "unknown"
        if info.done:
            return "failed" if info.error or info.user_stopped else "ended"
        return "failed" if info.queued else "running"

    # ---- cleaning up ----------------------------------------------------------------------------------- #

    async def cleanup(self, keep_parents: set[str]) -> dict[str, int]:
        """Delete every session this app opened, except those of *keep_parents*, and hide the folders they leave empty
        under this app's root folders, at any depth (a repo folder holding a kept one stays): Kiro Crew lets only a
        person delete a folder."""
        keep_slots = {i.slot for i in self._infos.values() if i.parent_session_key in keep_parents and i.slot}
        keep_folders = {str(v.get("id")) for k, v in self._folders.items() if k in keep_parents}
        roots = {v.get("root_name") or ROOT_FOLDER for v in self._folders.values()} | {ROOT_FOLDER}
        slots = [r for r in await self.gw.slots() if r.get("app") == self.app and str(r.get("key")) not in keep_slots]
        deleted = 0
        for r in slots:
            try:
                await self.gw.delete_slot(str(r.get("key")))
                deleted += 1
            except Exception as exc:  # noqa: BLE001
                self.log.info(self.app + ": deleting session %s: %s", r.get("key"), exc)
        folders = await self.gw.folders()
        by_id = {str(f.get("id")): f for f in folders}
        root_ids = {str(f.get("id")) for f in folders if f.get("name") in roots and not f.get("parent_id")}
        gone = 0
        for f in folders:
            fid = str(f.get("id"))
            holds_kept = any(_inside(by_id, by_id[k], fid) for k in keep_folders if k in by_id)
            if (any(_inside(by_id, f, r) for r in root_ids) and fid not in keep_folders and not holds_kept
                    and f.get("owner_app") == self.app and not f.get("hidden")):
                try:
                    await self.gw.hide_folder(fid)
                    gone += 1
                except Exception as exc:  # noqa: BLE001
                    self.log.info(self.app + ": hiding folder %s: %s", fid, exc)
        for parent in [k for k in self._folders if k not in keep_parents]:
            self._folders.pop(parent, None)
        for info in self._infos.values():
            if info.parent_session_key not in keep_parents and info.slot:
                if not info.done:
                    info.done, info.user_stopped = True, True
                self._stats.pop(info.slot, None)
                info.slot = None
        self._dirty = True
        await self.save()
        return {"sessions": deleted, "folders": gone}
