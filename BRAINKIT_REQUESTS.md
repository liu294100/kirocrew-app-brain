# What the Brain app needs from brain-kit

The app imports brain-kit and never edits or patches it. This list says where it still leans on internals, copies a
flow, or works around a constraint, and what would let it stop. Checked against brain-kit `0d52e97` (2026-11-09: QA
rounds 3 and 4, the split of a big requirement, phase 1; the app needs `72b278e` or newer and keeps working with
`48b6b97`, the split features off).

## Items 1–9 of the first list, against 48b6b97

| # | Ask | Status | What the app does now |
| --- | --- | --- | --- |
| 1 | Pluggable signing; voucher builders | Signing **done**. Builders **still needed**: 21 | Runs brain-kit's `Bridge` with brain-kit's `SpoolSigner`. |
| 2 | One answer verifier | **Done** (`decisions.check_answer -> Verdict`; 9935b11: bound to the recorded question note, approve/reject for a question without options, a batch review's item list whole; 72b278e: `edits`, the edit signal from GitLab GraphQL's lastEditedBy and a per-reply text hash, a reply that does not count holding the round) | The signer decides every answer with it, bound to the voucher's `question_note`, with `edits` from brain-kit's own `DecisionLoop.reply_states` on its ledger and its own GitLab token (28, 29). |
| 3 | bridge.json without a key | **Done** | Team mode loads bridge.json with `load_bridge_config` and refuses one that names a `signing_key`. |
| 4 | Ledger shared by threads | **Done** | The page reads the bridge's own `Ledger` from any thread; stop closes it. |
| 5 | The bridge's GitLab account | **Done** (kit.json `bridge_user`) | The MR reader on a person's machine and the signer go by it. |
| 6 | Hand-over bound to the labelled commit | **Done**; 9935b11 adds the hand-over commit rule (`Bridge.handoff_commit_problems`: the head has one parent and changes run.json) and `brain handoff` labels only its own pushed commit | Nothing to copy: the signer gets the rule through `Bridge.verify`. The test fixtures make real `brain handoff` commits and serve `parent_ids`. |
| 7 | Answer bound to its question and push | **Done**; 9935b11 binds it to the question note id the ledger recorded (`question_note` in the answer voucher; a deleted question voids the decision). "Questions posted by the signer's own account" **still needed**: 23 | The signer requires `question_note`, passes it to `check_answer`, rebuilds it, and keeps its own record (23). |
| 8 | CI's DESIGN approval | **Done** | Nothing in the app. |
| 9 | `mr_notes` stops at the page cap | **Done** (9935b11: an exact page cap, `GitLab.pages`) | A flood of notes gets no answer from the signer, the same as brain-kit's `collect`. |

9935b11 interfaces the app relies on (`bk.NEEDS`; an older checkout is refused): `ledger.RESERVED` and
`Ledger.is_reservation_for` (the signer's reservation while it signs a contract again), `Ledger.pending_voucher`
and the `pending_vouchers` table (the team page lists vouchers waiting for a late signature),
`DecisionLoop.sign_voucher`, `decisions.VOUCHER_TIME_FIELDS`, `Bridge.handoff_commit_problems`, `GitLab.commit`.
72b278e (`bk.NEEDS` and the signer's): `GitLab.note_edits`, `decisions.edit_state`, `DecisionLoop.reply_states`,
`decisions.SCHEMA` (the signer creates brain-kit's `replies` table in its own ledger with it) and check_answer's
`edits`. Also used when present: `trace.classify_who` and `trace.audit_labels` (the app's own decisions.md reader and
Lean timeline follow them when trace is missing), `decisions.USER` (the MR reader's usernames),
`decisions.DESC_TITLE` (48b6b97: the bridge's 变更说明 comment, skipped by the MR reader), `mrdesc.build` / `render`
/ `inert` / `MR_FILE` / `write_problem` / `exclude_fix`, `cli.crew_agent_custom`, trace's `committed_at` and
`merged_at.how`, and from `evaluate.collect`: `skipped`, `delivery.wrong_open`, `autonomy.runs[].correct`,
`cost.note`, `funnel.unclassified`.

## Windows compatibility requests

### Windows ACL-aware `read_token`

brain-kit currently treats POSIX mode bits as permission evidence. On Windows these bits are inert, so `read_token` should
preserve its current signature (`env_name`, `file_env`, `default_file`) while checking the selected token file's ACL:
allow the current user, SYSTEM, Administrators and owner rights; refuse any other allow ACE. The Brain app keeps this
logic in its own token reader until brain-kit exposes it, and does not monkey-patch `brainkit.rest.read_token`.
Until then the `brain` subprocesses the app starts (claim, start, handoff, sync, split, install, reflect) get the
token the app read with that check as `GITLAB_TOKEN` (`tokens.brain_env`), so they never reach brain-kit's file check;
brain run by hand in a terminal still refuses every token file on Windows.

### A Lean install without bash

`lean.install` runs `["bash", "<lean>/install.sh", repo]`, and install.sh needs `python3`. A Windows machine usually
has neither (or its `bash` is WSL's, which cannot use Windows paths). Wanted: an install that runs with the Python
running brain-kit (`sys.executable`), e.g. Lean's install.sh logic as a Python script next to it, which install.sh
could then call too. Until then the app runs brain-kit's CLI on Windows through `backend/core/brain_win.py`, which
sets `brainkit.lean.install` to `backend/core/leaninstall.py`: install.sh's own kit_step program, read from the
checkout's install.sh and run with that Python, and the shell steps redone in Python (no options; `--with-pstack`,
`--regulated`, `--multi-team` and `--team` are refused there). It goes once brain-kit has its own.

### A configurable Python command in the hooks brain-kit writes

`cli.add_lean_hooks` and `crew/brain-dev-crew.json` write `python3 .kiro/brain/lean-hook.py <event>`; the runner's
`brain-run.json` and Lean's own `.kiro/hooks/aidlc-lean-*.json` (Kiro CLI's) write `python3` too. python.org's Windows
installer makes no `python3.exe`, and on many machines `python3` is the Microsoft Store's alias. KiroCrew 0.14 runs a
spec hook on Windows as `%ComSpec% /c "<command>"` and lets the tool call through when the hook cannot start (only
exit 2 blocks), so Lean's gates would silently not hold. Wanted: the Python of these commands configurable (a
`--python` for `brain crew-agent` / `add_lean_hooks`, defaulting to `python3`), and quoted for the platform's shell.
Until then the app's crew check fails a Lean hook on Windows whose program is not an absolute path to a Python that
exists (and not a WindowsApps alias), and 「补上 Lean 的拦截」 rewrites it to start with the app's Python
(`crewcheck.windows_lean_commands`).

### Repository paths joined with `/`, not `os.path.join`

Paths inside a repository that go to git or GitLab (`git show <sha>:<path>`, GitLab's files API) must use `/`.
`runrec.path` is `os.path.join(runs_dir, key, "run.json")`, which is `runs\PAY-1\run.json` on Windows, so the bridge
the app hosts there reads no run.json at the MR's head and rejects every hand-over ("run.json missing at …"). Wanted:
`posixpath.join` (or `"/".join`) for every repository path, `os.path.join` only for paths on this machine's disk.
Until then, on Windows only, the app sets `runrec.path` to a `posixpath.join` of the same parts
(`backend/core/bkwin.py`), in its own process (`bk.load`), in every `brain` it starts (`brain_win.py`) and in its
signer (`brain_signer._windows_brainkit`). Every caller reads it as `runrec.path`, and the file on disk opens with `/`
too. Other `os.path.join` repository paths, if any, are not covered: the team-runner tests on Windows are the check.

### Text-mode stdin in `common.run` (Windows)

`common.run(cmd, input_text=...)` passes `input_text` with `text=True`. On Windows Python's text-mode stdin turns each
`\n` into `\r\n`, so `claims._commit`'s `git mktree` input names the claim's file `claim.json\r`, and every claim
then reads back as missing (`PAY-1 has no claim`, `claim/PAY-1 is not alice's`): claim, start and hand-over all fail.
Its output is also decoded in the locale's encoding (GBK, cp1252) where git writes UTF-8. Wanted: `input=` as UTF-8
bytes and `encoding="utf-8", errors="replace"` for the output (or `text=True, encoding="utf-8"` with the input's line
ends kept). Until then, on Windows only, `backend/core/bkwin.py` puts that `run` in place of `brainkit.common.run`
before the rest of brain-kit is imported (same three places as `runrec.path` above).

### Line ends in the hashes of approved pages (Windows, `core.autocrlf`)

Git for Windows' installer sets `core.autocrlf=true` system-wide. Lean hashes the checked-out file (CRLF there) when a
page is requested and approved; git stores the LF blob. `ci.lean_hashes` already accepts the blob, its LF and its CRLF
form, but other places compare one exact hash of a blob: `split.approved_units` (so `brain split` calls an approved
DESIGN stale), `mrdesc` (evidence, lines 259 and 1380) and `bridge.decisions` (park.json, line 591). Wanted: every
comparison of a Lean hash with a blob through `lean_hashes`. The app accepts both forms where it reads Lean's hashes
itself (`outputs.GitReader.forms`); the rest is listed as a known limitation of native Windows in INSTALL.md.

### Hook commands that name their script with the platform's separator (Windows)

`cli._is_lean` looks for `.kiro/brain/lean-hook.py` in a hook command, and `runnerd.runner_spec` writes the command
with `shlex.quote` and an `os.path.join` path, so on Windows brain-runnerd's own check finds no Lean hook in the
spec it wrote (`kit\.kiro\brain\lean-hook.py`), and brain-kit's later `shlex.split` of a `C:\x\python.exe` word
drops its backslashes. Wanted: the script matched with either separator, and the command quoted for the platform's
shell (cmd.exe on Windows). Until then the app runs brain-runnerd on Windows through a wrapper that writes the hook
commands with `/` and cmd.exe quoting (`setup._RUNNERD_WINDOWS`).

### Lean's ledger lock on Windows (AI-DLC Lean)

`aidlc_lean.py` appends to the ledger (`aidlc-docs/audit/*.jsonl`) under `fcntl.flock`, and skips the lock when
`fcntl` cannot be imported, which is always the case on Windows. Two sessions or subagents of one clone can then
interleave their writes. Wanted: `msvcrt.locking` (or a lock file) when `fcntl` is missing. The app does not work
around this; it is listed as a known limitation of native Windows in INSTALL.md.

### Branch-selection and integration-target policy

Wanted: brain-kit should expose an explicit start base branch and a hand-off / parent integration target. The App can safely
select a verified local or origin branch before `brain start`, but cannot change brain-kit's later default-branch merge
semantics without a public interface. The desired policy is: task branches start from a configured development branch,
children merge into their parent/integration branch, and `main` / `master` require a human MR merge by default.

## Still needed

### Must-have: the signer is the boundary and still copies these

21. **Voucher builders** (left from 1). Wanted: `handoff_voucher(project, mr, facts, run_id, issued_at, expires_at)` and
    `answer_voucher(decision, verdict, answerer, issued_at)`, used by `Bridge._process` / `DecisionLoop.deliver`.
    - The release-order trap happened in 9935b11: `deliver` added `question_note`, and the signer refused every answer
      until it learned the field. `brain_signer.answer_voucher` now copies it (from the note `check_answer` bound to).
22. **The service half of the spool protocol.** `SpoolSigner` is only the client. The signer re-implements the other
    half (a safe read of at most `MAX_SPOOL_FILE` bytes without following a symlink or blocking on a FIFO; `schema` 1,
    `req_id` = file name = `SpoolSigner.req_id(voucher)`; the `signed/` and `refused/` layouts; "already answered",
    which is now also what makes a late signature reusable), and the app has its own copy of the safe read for the
    page. Wanted: e.g. `sign.SpoolService(spool)` with `requests()`, `sign(req_id, voucher, sig)`,
    `refuse(req_id, reasons)` and `status()`.
23. **What a signer signed, kept by brain-kit** (left from 7). `check_answer` is pure and sees the MR as it is now, and
    the bridge account's token is readable by the agents' OS user, so whoever has it can delete, edit and post the
    bridge's notes. The signer's own ledger keeps one answer per (run, sha, park.json) and binds a D-n to one question
    and, now, one question note. It also refuses a question note that an allowed person's reply to its D-n comes
    before (a copy posted later, with or without the first one deleted, would drop that reply, as `check_answer`
    counts the replies after the note it is bound to). What it cannot see: a conflict note posted with the bridge's
    token, which ends a round for `check_answer` (the bridge's own `collect` too) and drops an answer given before it.
    - Wanted, best first: questions and conflict notes posted by the signer's own account (the bridge asks, the
      signer posts); or the ledger's round start (`note_id`) in the answer voucher with `check_answer` ignoring
      conflict notes after the bound question that the round does not name; or a brain-kit `SignedAnswers` record
      next to `check_answer` that any signer uses.
24. **`Bridge.verify` for a contract signed again.** **Done** in 9935b11: the signer moves the run it signs again to
    brain-kit's reservation state (`ledger.RESERVED`, "signing"), which `verify` does not count as another open run
    for the same hand-over (`Ledger.is_reservation_for`). The signer's private `reissue` state is gone (old rows are
    migrated to `spooled`).
25. **Reserve a given run id.** The signer reserves the run id the request names, before it checks it, as one step with
    "no other open run" (the bridge does the same with `Ledger.reserve_run`). `reserve_run` picks the next id itself,
    and the signer's numbering may differ from the bridge's (a signer ledger set up again), so the signer copies its
    SQL (`BEGIN IMMEDIATE`, drop stale reservations, insert in `RESERVED`). Wanted: `reserve_run(..., run_id=None)`.
28. **`reply_states` that stops instead of "cannot tell" for good** (72b278e). **Done in 0d52e97** (QA round 3): a touched
    reply whose edits GraphQL cannot read is `pending`, not recorded, read again next round, and holds the whole
    decision (`Verdict.pending`); the MR is told once after `edit_check_rounds`. The signer treats a verdict with
    pending replies as a check it cannot make (no answer, the bridge asks again), and keeps `EditsOrNothing` for an
    older brain-kit, where the same failure is still "cannot tell" for good. Still wanted: the replies table made by
    `Ledger` (or `DecisionLoop.ensure_schema()`). What it was: When GitLab GraphQL fails,
    `DecisionLoop._note_edits` catches the BrainError and `reply_states` records the touched reply as `unknown` for
    good: right for the bridge (it tells the person once, they reply again), wrong for a signer, where a passing
    GraphQL outage would refuse an answer for good (the bridge then marks the decision `refused`: the run must push
    again). The signer gives its Bridge a GitLab client whose `note_edits` raises a non-BrainError instead
    (`brain_signer.EditsOrNothing`): reply_states stops before recording that reply, the request gets no answer, the
    bridge asks again. It also creates brain-kit's `replies` table itself (`executescript(decisions.SCHEMA)`: the table
    is made in the private `_ddb`). Wanted: `reply_states(d, notes, strict=True)` raising a public `EditsUnknown`, and
    the schema made by `Ledger` (or a public `DecisionLoop.ensure_schema()`).
29. **A held reply alone ends no round** (new, 72b278e). An allowed person's reply that does not count (edited by
    someone else, or unknown) holds the round only against a valid reply in the same `collect`: alone, the verdict is
    `none` and the bridge's round start moves past it, invisibly. The signer knows no rounds but the bridge's conflict
    notes, so it still sees that reply and refuses the next valid answer by another person (a conflict); the bridge
    then marks the decision `refused` for good. The signer is the stricter side (safe, but a decision is lost). Wanted:
    `check_answer` returning `conflict` (or `held`) for held replies even without a valid one, so the bridge posts a
    conflict note that ends the round on the MR, for the signer too.

### Should-have: the app copies a small flow

10. **Lean read API.** Still the same: the app reads pending approvals and stages from the audit ledger itself
    (`backend/core/lean_view.py`). The overview's current stage is now never empty once Lean recorded one (all done:
    the last stage, done). Wanted: `brainkit.lean.approvals(...)` and `stages(...)`, pure functions over the records.
11. **Reflect preview as one function.** Still the same (the app repeats the planning half of cmd_reflect). Wanted:
    `reflect.preview(repo, cfg, key, ref=None, vouchers_dir=None) -> {ops, gaps, notes, warnings, problems,
    substantive}`.
12. **Structured crew checks.** Partly done. 9935b11 adds `crew_agent_update` and the PreToolUse matcher rule (a
    Lean guard must see every tool); the app gets the matcher rule through `missing_lean_hooks` / `add_lean_hooks`.
    The app keeps its own policy (only Lean's hooks are added, the rest of the spec stays). 72b278e's
    `crew_agent_custom` is shown as an OK row (the person's own fields, `--reset` takes brain-kit's), and
    `mrdesc.write_problem` / `exclude_fix` as a FAIL row per repo (48b6b97's doctor row: lean.json must leave `runs/**`
    out). Still wanted: `crew_checks(repo, kirocrew_bin=None)` with ids, and `runner_kit_problems` with ids rather
    than text.
13. **`brain start` for a worktree, with JSON out.** Still the same. Wanted: `brain start --worktree DIR` and `--json`.
26. **`brain reflect --apply --json`** (new): the reply's worktree was null although brain-kit printed it. The app now
    takes it from `git worktree list` (the worktree that has the new branch checked out), else from the printed line.
    Wanted: `--json` with `{branch, worktree, mr_url, gaps}`.
14. **Intake dry run before a key exists.** Still the same: the app passes the next free key it computes. Wanted:
    `key=None` for a dry run.
15. **Public names for what the app calls.** Still private: `cli._store`, `decisions._neutral_note` and
    `trace.build(_usage=)`. (`trace.classify_who`, `trace.audit_labels` and `decisions.ANSWER_RE` are public.)
35. **The intake store's place without making it** (new). `cli._store` creates `~/.brain/intake/packages`, so a dry
    run (`package.build(dry_run=True)` only reads the store, for the next package id) left a folder behind on a
    machine that never published anything. The app's 先检查（不写入） now copies `_store`'s lookup (BRAIN_INTAKE_DIR,
    git config brain.intake, ~/.brain/intake) without the `makedirs`. Wanted: `cli.store_path(repo, override)` that
    finds it, with `_store` (or the publish) the one that creates it.
27. **`Bridge.poll` with each MR's result** (new, 72b278e). `process()` now says `unlabelled` and `waiting`, but
    `poll()` returns nothing, so the app runs poll's loop itself (each project, `mrs_with_label`, `process`, a
    BrainError logged and the next MR looked at) to show each labelled MR's result on the team page. Wanted: `poll()
    -> [{"project", "iid", "sha", "result", "error"}]`.
30. **The 变更说明 at a commit** (new, 72b278e / 48b6b97). The app shows runs/<KEY>/MR.md at the row's commit, else
    `mrdesc.build(ref=<commit>)` + `render`: never the working tree, where `build` runs the project's own Lean (it is
    agent-writable) for the code fingerprint. It reads MR.md itself (`git ls-tree -l` for a regular file and its
    size, then `cat-file`), cuts it like the bridge's `description_note` (60000 characters) and makes it inert, and it
    takes the first line from render()'s `**一句话**：` line. Wanted: `mrdesc.committed(repo, cfg, key, ref) -> text or
    None` (the safe read, inert and cut), and `one_line` in build()'s data (render's first line as data).
32. **`brain install` on a new branch, with JSON out** (new, the app's 导入仓库). The app copies the flow: a worktree
    of a new branch (`brain/install`) from `origin/<default branch>`, `brain install <worktree> --prefix … --team …`,
    then it writes the rest of the values `brain install` asks you to check into kit.json itself (tracker, jira.base,
    default_branch, gitlab.base / project: `kit_data`, checked with `config.validate`), runs `brain doctor --offline`,
    reads `git status` for the changed files and commits. Wanted: `brain install --branch NAME [--worktree DIR]
    [--tracker none|jira] [--jira BASE] [--gitlab BASE PROJECT] [--default-branch B] [--commit] --json` →
    `{branch, worktree, kit, files, doctor: [{level, text}], commit}`; and kit.json values as flags at least. Installs
    now go in place by default (in the checkout, on its branch): the app commits only the paths the install wrote,
    found by `git status` before and after within what `brain install` writes (brain-kit's `kit/` and Lean's, `.brain`,
    `aidlc-docs/lean.json`, `aidlc-docs/audit`, the Brain, `AGENTS.md`, `.gitignore`). Wanted with `--json`: the list
    of paths it wrote (`files`), so nothing has to be guessed.
34. **Who the person is, as data** (new, 91e2fee). The app shows the name brain-kit goes by in each repo and asks for
    「你的 GitLab 用户名」 where brain-kit would refuse. It copies `cli._me`'s rule (a token with gitlab.base; BRAIN_USER;
    git config brain.user; the login name without GitLab) and tells 91e2fee from 48b6b97 by `cli._login_name`
    being there. Wanted: a public `identity(repo, cfg, ask_gitlab=False) -> {name, source, needs}` (no GitLab call
    unless asked), and the "who are you?" errors as a BrainError subclass (`NoIdentity`, with `gitlab_base`).


### Wanted for 大需求拆成小需求 (the split, phase 1) and QA round 4

35. **`brain intent list` without fetching.** The listing (`intents.listing` + `split.enrich`) always fetches: the claims,
    `git ls-remote origin` for the run branches, the default branch, each parent's branch. So the app runs `brain intent
    list --all --json` in the background, at most every minute per repo that has split requirements (and after each
    拆 / 认领 / 放弃认领 / 开工 / 同步 / 从远端取最新), with its own time limit, and shows this machine's claims until it
    answered. The JSON also leaves out the "cannot fetch claims" warning, so the page cannot tell a stale copy. Wanted:
    `--offline` (or `listing(repo, cfg, fetch=False)`) that reads the refs as last fetched, so the polled page can use
    it on every poll; and the warning in the JSON (e.g. `{"docs": […], "warning": …}`).
36. **What a page needs about a family, as data.** In `intent list --json`: whether a child may be started on a
    dependency's branch now (`--on`): the app offers 「在 <DEP> 的分支上先做」 when `blocked_by == [DEP]` and DEP is
    `in_progress`, which is not quite `start_child`'s rule (blocked_by counts a merge into main, start only one into the
    parent's branch; start recomputes the dependencies from the split on the parent's branch); `blocked_by` with each
    dependency's state and owner (keys only now: the app joins them itself); on the parent its run branch (only on the
    children's `split.branch`); on a child its run branch, `built_on` and whether it asked for its merge (`mr`).
37. **`--json` for `brain claim`, `brain start --key`, `brain sync` (and `brain handoff`).** The app reads English text:
    the holder (`is claimed by X` / `was just claimed by X`), the branch (`Started … on …`), the worktree (`Worktree:
    …`), the files left with conflicts (`Merged … with conflicts left for you:`), the dependencies a start waits for
    (`depends on PAY-2 (unit api, claimed by alice), …`), and maps each refusal to Chinese by its words
    (`backend/core/family.py` RULES). Wanted: `{ok, code, holder, branch, worktree, built_on, conflicts, blocked: [{key,
    unit, state, owner}]}` and a code per refusal.
38. **`brain claim <KEY>` files a claim for any key, and `--release` of a claim nobody has prints success.** The app only
    claims a child `brain split` filed and checks the owner before a release. Wanted: claiming a key nobody filed only
    with a flag (`--new`); releasing a claim that is not yours exits 2.
39. **The split's network calls have no time limit and no prompt guard** (`common.git` in split, claims, intents,
    start_child, sync). The app runs these commands with `GIT_TERMINAL_PROMPT=0`, an askpass that answers nothing, ssh in
    batch mode and its own time limit (SIGINT first, so `start_child` gives the claim back, then SIGKILL). Wanted:
    `git_net`'s bounded calls there.
40. **A split preview of a ref.** `split.plan` needs the parent's branch checked out; `approved_split(mrdesc._Tree(…))`
    works on a ref but `_Tree` is private. The app runs `brain split --dry-run --json` in the parent's worktree on the
    person's click, and decides when to offer 拆成小需求 from Lean's DESIGN approval and unit-of-work.md being there.
    Wanted: `split.preview(repo, cfg, key, ref) -> {units, actions, warnings, problems}` (no fetch).
41. **The hook adapter's refusals are only in the session.** `[brain-kit] blocked (kit file…)`, `(kit files changed)`,
    `(kit files not checked)` (version 3) are mapped to Chinese with what to do (problems.py), but the app sees them
    nowhere: the adapter does not call Lean when it refuses, so nothing reaches the audit ledger. A session locked by
    changed kit files is invisible on the page. Wanted: an audit record (BLOCKED, gate `kit`) or a state file
    (`.aidlc-lean/kit-lock.json`) the app can read.
42. **The re-install lock.** After `brain install` (the 'kit' fix) the version-3 adapter refuses every tool call in that
    checkout until the new kit files are committed (it compares them with HEAD). The app commits right after its
    install; a person who runs `brain install` by hand meets the lock without a word. Wanted: `brain install` saying
    so, or the adapter accepting kit files equal to the copy brain-kit ships.
43. **The bridge's notices and outbox as data.** In team mode the app reads brain-kit's ledger tables `outbox` and
    `notices` to say why a run waits (`ciheld:<run>:<sha>` while the acceptance question waits for the pipeline,
    `runnerd-silent:<run>`, `gaveup:<send id>`, `queued:<run>` …); the key formats are internal. Wanted:
    `Ledger.run_notes(run_id) -> [{kind, at, text}]`, or the key prefixes as public constants.
44. **A send that did not land, in the app's KiroCrew adapter.** brain-kit's delivery sends a message again only when
    the slot read shows it idle (`running` false, `queue` empty) without that sendId. The app's adapter answers the
    slot's messages only (up to 1000 rows; whether KiroCrew 0.11.2's slot read without a limit is whole, and has
    `running` / `queue`, is not verified), so the bridge it hosts never resends by itself: a send not known to have
    landed stays `unknown` (the page says 要人看一下). Wanted: the slot read brain-kit relies on stated for the KiroCrew
    version (no limit, `running`, `queue`), then the adapter passes those fields.
45. **The new bridge.json keys in BRIDGE_DEFAULTS, examples/bridge.json and the docs.** `send_give_up_minutes` (60),
    `runnerd_wait_minutes` (90), `acceptance_ci_wait_minutes` (60), `edit_check_rounds` (3), `edit_check_wait_minutes`
    (30), `kit_ttl` are read where they are used, with their defaults in code; the 运行机 page lists them with these
    defaults copied. runnerd.json's `kit_dir`, `agent_spec`, `hook_path`, `git_timeout`, `clone_timeout`, `tries` have
    no loader at all. Wanted: the defaults in one place the app can read (`BRIDGE_DEFAULTS`, a `RUNNERD_DEFAULTS`), and
    both examples naming them.
46. **One n/m for a family.** `split.families` counts every child that is not closed (`progress.total`); eval's
    `families` counts the children that have a run (`total`), so `ready_to_release` can show while a unit was never
    started. The app shows both (the row's 已合并 n/m, the eval row's), each said where it comes from. Wanted: one
    meaning, or a field that says which.
47. **A run started from an issue, through the gates and the hook** (new, the app's `team/issues.py`). The runner's
    bot writes claim/<KEY> for the person who labelled the issue, and the run's first commit (runs/<KEY>/run.json with
    `origin: "remote"`, runs/<KEY>/intent.md, the Lean intent), under a hand-over contract with `route: "issue"` that
    the signer checks (signer/brain_signer.py). Nothing in brain-kit reads `route`, so runnerd and check-run take the
    contract as they take a hand-over's. A project with brain-push-rules, brain-run-check or the pre-receive hook on
    still refuses that start. Wanted: push-rules lets the contracted start commit change run.json (`ci.py`, the
    run.json rule; a test that fails without the voucher); pre-receive takes that commit and a bot's claim that names
    the issue and nothing more (`pre_receive.py`, the bot and run.json rules; a test that refuses every neighbouring
    shape); `run_owner` finds the owner of a bot-made start in brain-authz (`ci.py`), so people can commit on the
    branch. Until then the app's issue source is for projects with those checks off.
49. **A session that stopped mid-turn** (new, the app's `team/runwatch.py`). `Delivery.tell_if_stalled` looks at a
    session at work only: an idle one it leaves alone, since a session that parked or finished is idle too. A turn
    KiroCrew stopped half-way (a restart, a provider shutdown) leaves an idle session that is neither, its work
    uncommitted in the workspace, and nothing moves again (RUN-REQ-2-1 waited 20 hours). The app now gives its adapter
    `activity()` (brain-kit's `slot_activity`, plus `queued` and `cut`), which turns brain-kit's watchdog on, and does the idle
    case itself after `reconcile`: a dispatched run whose slot is idle (not running, nothing queued, no permission
    row) and whose newest turn KiroCrew cut off, with no outbox row in flight, no decision at the MR head in posting,
    asking, open, held, answered, delivery_unknown or refused, its newest decision (at any head) not refused, and
    either its newest `sent` outbox row about the head (its `sha`) or the head the one the bridge last read
    (`last_sha`) with no decision at it and `_accepted` none, quiet for `stall_s`. A turn is cut off when KiroCrew
    wrote no end to it (the app's `crewadapter.cut_off`, over the slot's newest rows): a turn KiroCrew finished ends on
    a reply with `meta.turn_stats`, one someone stopped on a system row `{"kind": "stop_event"}` (a tool call that came
    in, or the one KiroCrew rejects, may follow it); a restart leaves whatever the turn wrote last (RUN-REQ-2-1: a tool
    call, then the empty assistant row KiroCrew writes when a turn stops), an error a row of role `error`; a compaction,
    trust reset or agent switch row after a turn is looked past; a turn a person stopped in the app (its session
    runner's user_stopped) is not cut off, whatever the rows end on. A session that ended its turn without a push
    (brain-run's 「…不继续」 and 「…等人处理」 lines) is not told to go on, and the MR does not hear it either: wanted too, a line
    on the MR for such an end. It sends 「会话中断：…」 as a notice about the head (`notice:resume:<head12>:<n>`) through
    `Delivery._send_once`, because `notify_run` refuses a text outside NOTICE_PREFIXES; twice at one head, then
    `tell_mr_once("stopped:<run>:<head12>", …)`. Wanted: that branch in `tell_if_stalled`, its notice word in
    NOTICE_PREFIXES (「会话中断：」), and a line in brain-run.md for what a session does on it (commit and push what the
    cut-off turn left, then stop as usual), so the app drops its copy and calls nothing private.
50. **The end of a run on its MR** (new, the app's `team/runwatch.py`). After the product's acceptance reached the run
    and its session pushed its records, nothing tells the MR it can be merged, it keeps `running_label`, and
    `_reconcile_one` marks the run merged or closed and leaves the label on (MR !6 still had `ai-running` after its
    merge). The app does both itself: once `_accepted(run)` holds, the slot is idle and the head is past the
    acceptance's commit with no question there, it posts 「…做完了：…可以合并了：请 @<owner> …」 with `tell_mr_once`
    (`ready:<run>`) and swaps the label for its own `ai-ready-to-merge` (constants.MERGE_LABEL: kit.json has no key for
    it); for a run merged or closed it takes `running_label` and that label off, once (`unlabelled:<run>`). Wanted: a
    kit.json label for an accepted run waiting for its merge (`accepted_label`, in config.DEFAULTS and the docs' label
    list), the ready comment and that label swap in the bridge, and reconcile taking `running_label` and it off.
    **Done in e8e90b8**: the app reads kit.json `accepted_label` wherever it classifies or makes labels
    (`constants.accepted_label`), and a run whose kit.json wants none by the bridge's ready note.
51. **Which question a reply answers** (new, 81380eb; the app's `mrinfo.answers`). `check_answer` decides inside
    itself that `answer D-12` answers Q-12 (`same_question`) unless D-12 is one of an acceptance question's review
    items. A person's app has the MR's notes and no park.json, so 团队运行机's 等你回答 makes that rule again from the
    question note's checklist (「- [ ] D-7 …」 after its text block). Wanted: one pure function that `check_answer` uses
    too, `decisions.answers(reply_first_line, did, kind, review_item_ids)`, and `review_items_of(question_body)`, so
    the two cannot drift.
52. **A question's number, public** (new, 81380eb; `signer/brain_signer.py`). One ledger counts D-<n> and Q-<n> alike,
    and the outside signer keeps its own `bound_decisions` by id, so it now splits the id itself and looks up both
    letters of its number. Wanted: `decisions._did_no` public (`question_number(did)`), so the signer reads a number
    as brain-kit does.
53. **安装和使用 3.4 on the watchdog is out of date** (new, b1ffe40). It says 「app 的运行机模式还没有这个检查：它给桥的会话
    接口不报会话在不在跑」. Since the app's 549da74 (0.5.4) its KiroCrew adapter gives `slot_activity`, so brain-kit's
    stall watchdog runs in the app's team mode too. Wanted: that sentence taken out, or saying the app does it from
    0.5.4.
54. **What the MR is told when KiroCrew will not set a run's session to trust** (new, b1ffe40; the app's
    `crewadapter.send`). **Done in 0e0c424** (`TrustRefused.cause`, `delivery.trust_refusal` by cause and app,
    `kc.trust_advice`): the app's adapter gives its own fix as `trust_advice` (`constants.TRUST_FIX`), so the MR and
    运行机 say one fix; its GatewayError keeps no `cause` yet, so the MR's why is the one without a cause. `delivery._tell_held` and the hand-over's `TrustRefused` branch post `TRUST_ADVICE`: 「请负责人
    用 brain-kit 的 remote/kirocrew-app/brain-bridge 重新装这个 app（`kirocrew app install`）…」. In the brain app's team
    mode the bridge runs inside the app named brain, so that advice installs another app and leaves brain as it was.
    It is not always right for brain-bridge either: KiroCrew 0.13 answers `403 session_approval_not_granted` with a
    `cause` (`not_declared`: the installed app.json lacks the flag, an update is needed; `consent_pending`: the owner
    opens `/apps/detail/<app>` and clicks "Enable and allow chat control", turning the app off first if it is on;
    `disabled`: the owner turns it on; `unavailable`: try again) and an `error` text that says that fix. The app can
    change neither text without patching brain-kit, so since 0.5.4 it only makes sure the advice comes for that
    refusal alone (a 409, 404 or 429 of the trust call is an ordinary error now), and 运行机 says the brain app's fix
    under the run while the message is held (`deliveries.OUTBOX_HELD`); the MR note is still brain-kit's. Wanted:
    `TrustRefused` carrying KiroCrew's `cause` (brain-kit's client reads it from the body, the app's adapter from its
    GatewayError), the MR note saying the fix for that cause and the app's name, and a client attribute for an app
    that is not brain-bridge (`kc.trust_advice`, or the app's install page), so the brain app's note names the brain
    app.

### Nice-to-have

16. **Machine-readable bridge notes.** Partly done (`decisions.Q_HEAD_RE`, 48b6b97's `DESC_TITLE` for the 变更说明
    comment, which the app skips). The other notes are still parsed from their text (`mrinfo.py`): delivered, `作废：`
    (stale), `作废（…）` (void), refused, `无法发出`, `AI 接手被拒`, `AI 已接手`, and 9935b11's `D-n 收到了回答，但桥这一轮
    没能签名` (shown as answered: nobody answers again). 72b278e's conflict notes with held replies and its
    edited / cannot-tell feedback are not read (the question stays open). 0d52e97 (QA rounds 3 and 4) adds more, read
    the same way (`mrinfo.py`): 「D-n：GitLab 现在查不到回复有没有被别人改过…」 (held: nobody replies again), 「D-n 的
    回答（凭证 V-…）不知道送到 run 没有」, 「收到了回答，但桥这一轮没能把签好的回答存进 brain-intake」, and the run's own
    notes, which start with its run id: runnerd silent, runnerd retrying, 没能开始 (with the rejected label), KiroCrew
    not opening the session, 在排队, the hand-over send not known, sends that keep failing, the acceptance question held
    until the head pipeline is green (running, red, canceled / manual), a question nobody may answer. Wanted: a marker
    such as `<!-- brain-decision {"id", "run", "state"} -->` (and one for the run's notes), or regexes next to the texts.
    81380eb shows the cost: its questions became Q-<n>, and every one of the app's seven note patterns, six signer
    refusal rules and its answer-in-the-session pattern had to learn the letter (`constants.QUESTION_ID`).
17. **`evaluate.collect` contract.** The app maps `autonomy` (and, 72b278e, `runs[].correct == "wrong_open"` for an
    unmerged run whose acceptance was rejected), `delivery` (and `wrong_open`), `judgment`, `repeat_rate`, `useful`,
    `staleness.total`, `cost.per_success` and `cost.note`, `skipped`, `funnel.counts` and `funnel.unclassified`, and
    `review_queue`; 0d52e97: `batch` (each run's state, stuck, autonomous, beyond with `runner_failed` /
    `closed_unmerged`, delivery, a child's `parent`), `families`, and brain-kit's own words for them
    (`evaluate.STATE_LABEL`, `FAMILY_LABEL`, `DELIVERY_LABEL`: used when present, the app keeps a copy for an older
    brain-kit). Still wanted: a documented, stable shape (ideally `metrics: [{id, label, value, rule}]`).
31. **Intake review findings as data** (new, 72b278e). The dry run's report has the 请你确认 hits only inside each
    file's finding line; the app takes them out with a pattern of brain-kit's text (`请你确认 N 处（…）：「…」`) to list
    them per file. Wanted: `report["review"] = [{"file", "count", "quotes"}]`.
18. **`golden.run(jobs, runner)`.** Wanted: the runner callback documented, so the app can dispatch golden jobs as Kiro
    Crew sessions (not done yet).
19. **Decision and run states.** Mostly done: decision states are listed in a comment in `decisions.py` (72b278e adds
    `asking`, shown like `posting`); run states are `OPEN_RUN_STATES` plus `RESERVED`; `process()` results are listed
    in its docstring; 0d52e97 adds `ledger.OUTBOX_STATES` (sending, interrupted, sent, unknown, dropped). The app labels
    them all (run: signing, spooled, ready, dispatched, send_unknown, failed (0d52e97: also a hand-over KiroCrew never
    took), merged, closed). Wanted: public tuples `DECISION_STATES`, `RUN_STATES` and `HANDOFF_RESULTS`.
20. **Kit and identities caching.** Partly done in 0d52e97: the bridge reads kit.json from main again after `kit_ttl`
    (0: every round) and the identities when their file changed. The signer's Bridge does too; what the signer reads
    itself (its projects, the kit's bridge_user pin) still needs a restart.
33. **`brain doctor --offline` says "no origin remote"** (new). With `--offline` (no fetch) and an origin that is there,
    doctor still prints `WARN no origin remote: Brain freshness not checked`; the app shows doctor's rows verbatim
    after an install, so the person reads that the repo has no origin. Wanted: `WARN offline: Brain freshness not
    checked` (and the origin check apart from the fetch).
48. **`mrdesc.build` reads the deploys** (new, cicd-deploy-evidence). Its trace (`T.build` without `deploys`) reads
    GitLab's deployments of a merged requirement through a client it makes itself, though the 变更说明 uses none
    of outcome.deploy; behind single sign-on that client signs in again for every 变更说明 the app makes rather than
    reads from MR.md (a requirement merged without a hand-over). Wanted: `mrdesc.build` reads no deploys (a
    `trace.build(deploys=…)` value that means off), or takes `deploys` and passes it on, as `evaluate.collect`
    does; the app hands every other trace its own Source (`deploys_view.Clients`).

## Note for the next brain-kit

The app's tests pass against a clean checkout of 0d52e97 (its vendor/aidlc-lean from the checkout's submodule) and of
48b6b97 (the split tests skipped there); the identity tests take the checkout as the brain-kit with or without 91e2fee's
login-name rule, whichever it is, and a copy of it with the rule taken out or applied for the other. The
fake GitLab serves GraphQL's edit marks the way they were measured on a real GitLab (lastEditedBy only for a text
edit) and the edit of a note by its own author (48b6b97's 变更说明 comment); the runner's test commits are now really
the bot account's (they were the test person's), which 72b278e's hand-over rule reads. Run the app's tests again
against the next commit.
