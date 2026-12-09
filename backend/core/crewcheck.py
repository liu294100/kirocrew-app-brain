"""Is this KiroCrew ready for the app's sessions? The checks of brain-kit's ``crew_checks`` / ``cmd_crew_agent`` /
``runner_kit_problems`` (brainkit/cli.py), said in Chinese, and their two fixes, each only when the person clicks it:

- the crew agent the app opens its sessions with (``crew_agent``: brain-dev-crew, brain-kit's ``cli.CREW_AGENT`` when
  it has one), ~/.kiro/agents/brain-dev-crew.json, carries Lean's three hooks (SessionStart, UserPromptSubmit,
  PreToolUse through .kiro/brain/lean-hook.py) under the right triggers: KiroCrew never reads a project's .kiro/hooks/;
  on the kas engine it runs agent-spec hooks from the user level only. Kiro rewrites the specs (2026-11-08: a hooks
  list and kiroUpgrade) and other tools add their own hooks, so only Lean's hooks are checked (brain-kit's
  ``missing_lean_hooks`` reads both formats); a spec that differs from brain-kit's crew spec is fine.
  Fix: no file -> install brain-kit's crew spec under the crew agent's name. A file that lacks some of Lean's hooks ->
  brain-kit's ``add_lean_hooks`` adds only those, in the file's own format; everything else (other tools' hooks,
  kiroUpgrade, every other key and the order of keys and hooks) stays, and the old file is kept as <file>.bak-<time>.
  A file that is not valid JSON (or not a spec we can extend) is never written: the person fixes or removes it.
- no repo has an agent of its own under that name (KiroCrew prefers a project's agent of the same name, and Lean's
  hooks would not run: E2E-1, the repo's .kiro/agents/brain-dev.md shadowing ~/.kiro/agents/brain-dev.json); the old
  pair, a session opened as brain-dev there, is said as a reminder.
- the engine (``agent.acp_backend``) is kas: Lean via agent hooks is tested there only. Fix:
  ``kirocrew config set agent.acp_backend kas``.
- every repo has Lean and the hook adapter committed in git (``runner_kit_problems``): the app's worktrees are made
  from main, so a file that is only on this disk is not there. d46765f: the committed adapter is new enough for the
  team runner (``crew_hook_problem``: version 2 lets a run write its own park.json in every Lean approval state).
- every repo's aidlc-docs/lean.json leaves runs/** out of Lean's code fingerprint (``mrdesc.write_problem``, brain-kit
  72b278e; 48b6b97's `brain doctor` FAILs and `brain handoff` refuses without it: a park.json or MR.md written after
  `lean release` would void the RELEASE approval). The file is the person's (the agent cannot edit it).
  Fix for these repo rows ('kit'): 导入仓库's reinstall on a new branch (installer.upgrade: `brain install` there
  refreshes the kit files and adds runs/** to lean.json, then a commit and an MR the person reviews).
  The adapter's version and runs/** matter only to a repo handed to the team runner (``team_paths``): FAIL there, a
  WARN reminder for a local-only repo. Not committed stays FAIL everywhere.

Every row is a problems.py CheckRow: short Chinese, 做什么, the fix, the repo, brain-kit's own words in ``raw``.
- brain-kit 72b278e: a spec that sets its own model, tools, resources or prompt keeps them (`brain crew-agent
  --force` only adds what is missing; `--reset` takes brain-kit's): said in an OK row, nothing to fix.

The kirocrew CLI lives in ~/.local/bin, which is not on the gateway's PATH: constants.kirocrew_bin finds it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from typing import Any

from . import bk
from . import problems as P
from . import process as process_utils
from .constants import LOCAL_AGENT, OLD_AGENT, PYTHON_BIN, kirocrew_bin, windows_store_alias

NEEDS = ("CREW_HOOK", "CREW_EVENTS", "agent_hook_commands", "missing_lean_hooks", "add_lean_hooks",
         "runner_kit_problems")
AGENT_OK = P.AGENT_OK   # the one row agent_ok accepts (always the start of its text)


ENGINE_TTL_S = 600.0   # the engine is asked again at least this often, even when KiroCrew's config files stay the same
_engine_memo: dict[tuple, tuple[float, tuple[str | None, str, str]]] = {}   # {key: (when asked, the answer)}


def _config_stamp() -> tuple:
    """KiroCrew's config.json and its config.local.json overlay (their mtime and size; None: not there), under
    $KIROCREW_HOME or ~/.kiro/crew: `kirocrew config set` and KiroCrew's settings page write one of them."""
    top = os.environ.get("KIROCREW_HOME") or os.path.join(os.path.expanduser("~"), ".kiro", "crew")
    out = []
    for name in ("config.json", "config.local.json"):
        try:
            st = os.stat(os.path.join(top, name))
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _engine(fresh: bool = False) -> tuple[str | None, str, str]:
    """(the engine, '' | no_kirocrew | failed, the error text). `kirocrew config get` starts a whole KiroCrew CLI
    (seconds), so its answer is kept while KiroCrew's config files stay the same, for at most ENGINE_TTL_S (*fresh*:
    asked now); a failure is asked again next time."""
    kc = kirocrew_bin()
    if not kc:
        return None, "no_kirocrew", ""
    key = (kc, os.path.expanduser("~"), _config_stamp())
    kept = _engine_memo.get(key)
    if kept is not None and not fresh and time.monotonic() - kept[0] < ENGINE_TTL_S:
        return kept[1]
    at = time.monotonic()
    try:
        p = subprocess.run([kc, "config", "get", "agent.acp_backend"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _engine_memo.pop(key, None)
        return None, "failed", str(exc)[:300]
    lines = [x.strip() for x in (p.stdout or "").splitlines() if x.strip()]
    got = (lines[-1] if lines else ""), "", ""
    _engine_memo.clear()
    if p.returncode == 0:
        _engine_memo[key] = (at, got)
    return got


def refresh_engine() -> None:
    """Ask KiroCrew for the engine now (the app's own check every few minutes, so no page waits for it); the checks
    meanwhile use the answer before."""
    _engine(fresh=True)


def _load(path: str) -> tuple[dict[str, Any] | None, str]:
    """(spec, "") for a spec brain-kit can read and extend; (None, why in Chinese) for anything else."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        return None, "读不了（%s）" % exc   # agent_unreadable splits the OS error off into raw
    try:
        spec = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None, "读不懂：文件格式坏了"
    if not isinstance(spec, dict):
        return None, "读不懂：里面不是一份设置"
    hooks = spec.get("hooks")
    if not (hooks is None or isinstance(hooks, list) or
            (isinstance(hooks, dict) and all(isinstance(v, list) for v in hooks.values()))):
        return None, "读不懂：拦截那一段的写法认不出"
    return spec, ""


def _unreadable(why: str) -> str:
    """fix_agent's answer for a spec it never writes. The answer has no 细节: the OS error stays with the row the
    checks show (agent_unreadable)."""
    return "没改：%s 的设置%s。%s，细节看上面 %s 那一行" % (LOCAL_AGENT, why.split("（")[0], P.UNREADABLE_TODO, LOCAL_AGENT)


def _write_in_place(path: str, spec: dict[str, Any]) -> None:
    """Atomic like brain-kit's write_json, but the keys keep their order (no sort_keys) and the file its mode;
    a symlinked spec is written through the link."""
    target = os.path.realpath(path)
    mode = os.stat(target).st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(spec, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _first_word(command: str) -> str:
    """The program of a cmd.exe command line: a quoted first word without its quotes, else up to the first space."""
    s = command.lstrip()
    if s.startswith('"'):
        end = s.find('"', 1)
        return s[1:end] if end > 0 else ""
    return s.split(None, 1)[0] if s else ""


def _python_runs(word: str) -> bool:
    """Windows: *word* is a Python cmd.exe starts as written: an absolute path to a file that exists, not one of the
    Microsoft Store's app execution aliases (…\\WindowsApps\\python3.exe opens the Store, or fails)."""
    return os.path.isabs(word) and os.path.isfile(word) and not windows_store_alias(word)


def windows_unstartable(cli: Any, spec: dict[str, Any]) -> list[tuple[str, str]]:
    """[(trigger, Lean event)] of Lean's hooks in *spec* whose program cannot start on this Windows machine (brain-kit
    writes ``python3 .kiro/brain/lean-hook.py <event>``). KiroCrew runs a spec hook there through cmd.exe and lets
    the tool call through when the hook cannot start (only exit 2 blocks), so such a hook gates nothing. [] off
    Windows: brain-kit's own check (missing_lean_hooks) is all there is."""
    if os.name != "nt":
        return []
    hooks = cli.agent_hooks(spec) if hasattr(cli, "agent_hooks") else [
        (t, c, None) for t, cmds in cli.agent_hook_commands(spec).items() for c in cmds]
    out = []
    for t, ev in cli.CREW_EVENTS:
        cmds = [c for tt, c, _ in hooks if tt == t and cli.CREW_HOOK in c and ev in c]
        if cmds and not any(_python_runs(_first_word(c)) for c in cmds):
            out.append((t, ev))
    return out


def windows_lean_commands(cli: Any, spec: dict[str, Any]) -> dict[str, Any]:
    """*spec* with each of Lean's hook commands started by this app's Python (PYTHON_BIN, quoted for cmd.exe) in place
    of whatever program brain-kit wrote: ``"C:\\...\\python.exe" .kiro/brain/lean-hook.py PreToolUse``. The words from
    the adapter on stay as they are; other tools' hooks are not touched. Unchanged off Windows."""
    if os.name != "nt":
        return spec

    def fixed(command: Any) -> Any:
        if not isinstance(command, str) or cli.CREW_HOOK not in command:
            return command
        try:
            python = process_utils.cmd_join([PYTHON_BIN])
        except ValueError as exc:
            raise RuntimeError("app 的 Python 路径放不进 cmd.exe 的命令行（%s）：%s。把 Python 装到不含 %% 或 ! 的路径下"
                               % (exc, PYTHON_BIN)) from None
        return "%s %s" % (python, command[command.index(cli.CREW_HOOK):])

    spec = json.loads(json.dumps(spec))
    hooks = spec.get("hooks")
    entries = hooks if isinstance(hooks, list) else [
        h for v in hooks.values() if isinstance(v, list) for h in v] if isinstance(hooks, dict) else []
    for h in entries:
        if not isinstance(h, dict):
            continue
        if isinstance(h.get("action"), dict) and "command" in h["action"]:
            h["action"]["command"] = fixed(h["action"]["command"])
        if "command" in h:
            h["command"] = fixed(h["command"])
    return spec


def crew_agent() -> str:
    """The agent of the sessions the app opens: brain-kit's cli.CREW_AGENT, else LOCAL_AGENT (an older brain-kit)."""
    return str(getattr(bk.m("cli"), "CREW_AGENT", "") or LOCAL_AGENT) if bk.ok() else LOCAL_AGENT


def agent_path() -> str:
    """Its spec: brain-kit's crew_agent_path when brain-kit knows the crew agent, else ~/.kiro/agents/<name>.json (an
    older brain-kit's crew_agent_path is brain-dev's, which a repo can shadow)."""
    cli = bk.m("cli")
    if getattr(cli, "CREW_AGENT", None):
        return cli.crew_agent_path()
    return os.path.join(os.path.expanduser("~"), ".kiro", "agents", crew_agent() + ".json")


def project_agent(path: str, name: str) -> str | None:
    """The agent file in the checkout at *path* that takes *name*, relative to it (brain-kit's project_agent_named when
    it has it, else the file names), or None."""
    fn = getattr(bk.m("cli"), "project_agent_named", None)
    if fn is not None:
        try:
            got = fn(path, name)
        except Exception:  # noqa: BLE001 - a folder brain-kit cannot read has no agent it could tell of
            return None
        if not got:
            return None
        got = str(got)
        return (os.path.relpath(got, path) if os.path.isabs(got) else got).replace(os.sep, "/")   # a repo path: / as git
    for ext in (".json", ".md"):
        rel = ".kiro/agents/" + name + ext
        if os.path.isfile(os.path.join(path, rel)):
            return rel
    return None


def checks(repo_paths: list[str], team_paths: Any = None) -> dict[str, Any]:
    """The rows (problems.py CheckRows) and which fix buttons apply. *team_paths*: the repos handed to the team runner
    (service.team_paths); None: not known, so a runner-only problem is as brain-kit says it (FAIL)."""
    rows: list[dict[str, Any]] = []
    fix = {"agent": False, "engine": False}
    if not bk.ok():
        return {"rows": [P.brainkit_missing()], "fix": fix, "checked_at": time.time()}
    cli = bk.m("cli")
    lacking = [n for n in NEEDS if not hasattr(cli, n)]
    if lacking:
        return {"rows": [P.brainkit_old(lacking)], "fix": fix, "checked_at": time.time()}
    path = agent_path()
    if not os.path.exists(path):
        rows.append(P.agent_missing())
        fix["agent"] = True
    else:
        spec, why = _load(path)
        if spec is None:
            rows.append(_unreadable_row(why))
        else:
            missing = cli.missing_lean_hooks(spec)
            broken = windows_unstartable(cli, spec)
            if missing:
                rows.append(P.agent_lacks(missing))
                fix["agent"] = True
            if broken:
                rows.append(P.agent_python(broken, PYTHON_BIN))
                fix["agent"] = True
            if not missing and not broken:
                others = sum(1 for cmds in cli.agent_hook_commands(spec).values() for c in cmds
                             if cli.CREW_HOOK not in c)
                rows.append(P.agent_ok(others))
                custom = _custom_fields(cli, spec)
                if custom:
                    rows.append(P.agent_custom(custom))
    team = None if team_paths is None else {os.path.realpath(p) for p in team_paths}
    old_user = os.path.isfile(os.path.join(os.path.expanduser("~"), ".kiro", "agents", OLD_AGENT + ".json"))
    for rp in repo_paths:
        is_team = None if team is None else os.path.realpath(rp) in team
        mine = project_agent(rp, crew_agent())
        if mine:
            rows.append(P.agent_shadowed(rp, mine))
        old = project_agent(rp, OLD_AGENT) if old_user else None
        if old:
            rows.append(P.old_agent_shadowed(rp, old))
        try:
            probs = cli.runner_kit_problems(rp)
        except Exception as exc:  # noqa: BLE001 - one unreadable repo must not hide the other checks
            rows.append(P.repo_unreadable(rp, str(exc)))
            probs = []
        for p in probs:
            rows.append(P.row("FAIL", p, repo=rp, team=is_team))
        for p in kit_files_missing(rp, told=probs):
            rows.append(P.row("FAIL", p, repo=rp, team=is_team))
        why = _records_counted(rp)
        if why:
            rows.append(P.row("FAIL", why, repo=rp, team=is_team))
    be, how, detail = _engine()
    rows.append(P.engine(be, how, detail))
    if be not in (None, "kas", ""):
        fix["engine"] = True
    return {"rows": rows, "fix": fix, "checked_at": time.time()}


BRAIN_FILES = ("PRODUCT.md", "TECH.md", "IMPROVEMENT.md", "PROJECT.md")   # brain install's Brain (kit.json brain_files)
LEAN_SCRIPT = ".kiro/aidlc-lean/aidlc_lean.py"                               # cli.runner_kit_problems names it


def kit_files_missing(rp: str, told: list[str] = ()) -> list[str]:
    """The kit files `brain install` puts in a checkout that are not in this one (AI-DLC Lean, the Brain files,
    AGENTS.md), in `brain doctor`'s words, so their rows offer 重装 kit 文件 as its rows do, also for a file gone from
    the disk that git still has (runner_kit_problems reads git). *told*: runner_kit_problems' lines, which already say
    when Lean is not in git."""
    try:
        cfg = bk.m("config").load(rp)
    except Exception:  # noqa: BLE001 - no readable kit.json: the repo's own row says so
        return []
    lean = bk.m("lean").installed(rp) or any(x.startswith(LEAN_SCRIPT + " ") for x in told)
    bdir = str(cfg.get("brain_dir") or "brain")
    names = [n for n in cfg.get("brain_files") or BRAIN_FILES if not os.path.isfile(os.path.join(rp, bdir, n))]
    out = ([] if lean else ["AI-DLC Lean not installed"]) + (
        ["Brain files in %s/: missing %s" % (bdir, ", ".join(names))] if names else [])
    return out + ([] if os.path.isfile(os.path.join(rp, "AGENTS.md")) else ["AGENTS.md at repo root"])


def _unreadable_row(why: str) -> dict[str, Any]:
    """读不了（<OS error>）: the OS error goes into raw."""
    if why.startswith("读不了（") and why.endswith("）"):
        return P.agent_unreadable("读不了", why[len("读不了（"):-1])
    return P.agent_unreadable(why)


def _custom_fields(cli: Any, spec: dict[str, Any]) -> list[str]:
    """brain-kit's fields the spec sets to values of its own (cli.crew_agent_custom, 72b278e); [] when unknown."""
    fn = getattr(cli, "crew_agent_custom", None)
    if fn is None:
        return []
    try:
        return [str(k) for k in fn(spec, dict(bk.m("common").load_json(cli.CREW_AGENT_SRC), name=crew_agent()))]
    except Exception:  # noqa: BLE001 - informational only
        return []


def _records_counted(repo_path: str) -> str:
    """Why Lean counts the repo's runs/ records as code (mrdesc.write_problem), with brain-kit's fix; "" when it does
    not, or when brain-kit cannot tell."""
    if not bk.has("mrdesc") or not hasattr(bk.m("mrdesc"), "write_problem"):
        return ""
    M = bk.m("mrdesc")
    try:
        cfg = bk.m("config").load(repo_path)
        why = M.write_problem(repo_path, cfg)
        fix = M.exclude_fix(cfg) if why and hasattr(M, "exclude_fix") else ""
    except Exception:  # noqa: BLE001 - one unreadable repo must not hide the other checks
        return ""
    return ("%s。%s" % (str(why).rstrip("。"), fix) if fix else str(why)) if why else ""


def agent_ok(rows: list[dict[str, Any]]) -> bool:
    """The crew agent may be opened: the checks found its spec carrying Lean's three hooks. Only that OK row counts, so
    a missing, unreadable or incomplete spec, brain-kit not loaded, or rows from elsewhere all say no."""
    return any(r.get("level") == "OK" and str(r.get("text", "")).startswith(AGENT_OK) for r in rows)


def session_problem(rows: list[dict[str, Any]], worktree: str) -> str:
    """'' when the app may open a session in *worktree*: the checks found the crew agent ready (agent_ok) and no agent
    of the worktree's own takes its name; else why, in the words of the row 设置's KiroCrew shows."""
    if not agent_ok(rows):
        return not_ready(rows)
    mine = project_agent(worktree, crew_agent())
    if mine:
        r = P.agent_shadowed(worktree, mine)
        return "%s。%s" % (r["text"], r["todo"])
    return ""


def not_ready(rows: list[dict[str, Any]]) -> str:
    """Why a session cannot be opened (agent_ok says no), in the words of the row 设置's KiroCrew shows for it: its text
    and its 做什么, whose 点「…」 is the button that row has there (装上 brain-dev-crew when its file is not there, 补上
    Lean 的拦截 when hooks are missing), else what to do (brain-kit not loaded, the file unreadable)."""
    r = next((r for r in rows if r.get("level") == "FAIL" and not r.get("repo")), None)
    if r is None:
        return "%s 还没准备好：到「设置」的 KiroCrew 里再检查一次" % LOCAL_AGENT
    todo = str(r.get("todo") or "")
    return "%s。%s%s" % (r["text"], "在「设置」的 KiroCrew 里" if todo.startswith("点「") else "", todo)


def fix_agent() -> str:
    if os.name == "nt" and not _python_runs(PYTHON_BIN):
        # the hooks would start with a Python that does not run either, and be flagged again right after the fix
        raise RuntimeError("没改：这台 Windows 上找不到能用的 Python（现在是 %s：不是一个存在的 python.exe 的完整路径，或者是"
                           " Microsoft Store 的别名）。从 python.org 装 Python 3（勾上 py 启动器），或者把环境变量 "
                           "BRAIN_APP_PYTHON 设成 python.exe 的完整路径，重启 KiroCrew 后再点一次" % PYTHON_BIN)
    cli = bk.m("cli")
    path, name = agent_path(), crew_agent()
    if not os.path.exists(path):
        with open(cli.CREW_AGENT_SRC, encoding="utf-8") as f:
            spec = json.load(f)
        spec["name"] = name          # an older brain-kit ships it as brain-dev
        os.makedirs(os.path.dirname(path), exist_ok=True)
        bk.m("common").write_json(path, windows_lean_commands(cli, spec))
        return "装好了 %s（brain-kit 带的那一份）。新开的会话才会用上它。" % name
    spec, why = _load(path)
    if spec is None:
        raise RuntimeError(_unreadable(why))
    missing = cli.missing_lean_hooks(spec)
    broken = windows_unstartable(cli, spec)
    if not missing and not broken:
        return AGENT_OK + "：什么都没改"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak, n = "%s.bak-%s" % (path, stamp), 1
    while os.path.exists(bak):
        bak, n = "%s.bak-%s-%d" % (path, stamp, n), n + 1
    shutil.copy2(path, bak)
    _write_in_place(path, windows_lean_commands(cli, cli.add_lean_hooks(spec, missing) if missing else spec))
    # the answer has no 细节: the backup's name (to put the old one back) stays after the words
    did = (["补上了 Lean 的拦截：%s" % P.trigger_names(missing)] if missing else []) + (
        ["把 Lean 的拦截改成用 %s 运行：%s" % (PYTHON_BIN, P.trigger_names(broken))] if broken else [])
    return ("给 %s 的设置%s。别的都没动；改之前的那份留作备份：%s。新开的会话才会用上。"
            % (name, "，".join(did), os.path.basename(bak)))


def fix_engine() -> str:
    # the answer has no 细节: the command (when the app cannot run it) and KiroCrew's error stay after the words
    kc = kirocrew_bin()
    if not kc:
        raise RuntimeError("没换成：找不到 KiroCrew 的命令行工具。确认 KiroCrew 装好了；也可以在终端里自己换："
                           "kirocrew config set agent.acp_backend kas")
    p = subprocess.run([kc, "config", "set", "agent.acp_backend", "kas"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    _engine_memo.clear()
    if p.returncode != 0:
        raise RuntimeError("引擎没换成 kas：KiroCrew 报了错。看下面它的原话，改好以后再点一次\n%s"
                           % (p.stderr or p.stdout).strip()[:200])
    return "引擎设成了 kas。KiroCrew 可能要重开才生效。"
