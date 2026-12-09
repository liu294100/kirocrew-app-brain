"""Names and paths shared by every module."""

import os as _os
import re as _re
import shutil as _shutil
import sys as _sys
from pathlib import Path as _Path

APP_NAME = "brain"
VERSION = "0.5.5"
# what the team runner's owner does when KiroCrew will not let this app set a run's session to trust (its 403
# session_approval_not_granted): the app's page in KiroCrew's dashboard and its buttons, as KiroCrew 0.14 names them
# in English and in its zh-CN dashboard (enable_and_allow_chat_control, enable, disable). The MR says it (team/
# crewadapter.py gives it to brain-kit's bridge as trust_advice), and so does 运行机 under the run (OUTBOX_HELD).
TRUST_FIX = ("请管运行机的人打开 KiroCrew 网页上 Brain 交付 app 的页面（/apps/detail/%s），点「Enable and allow chat control」"
             "（中文界面是「启用并允许控制聊天」；页面上只有「Enable」（「启用」）的话就点它）；app 还开着的话，先在这个页面上（或者 "
             "Library（「库」）里它的菜单上）点「Disable」（「禁用」），再点。KiroCrew 的命令行给不了这个权限。") % APP_NAME

# Sidebar folders of the sessions this app opens (apart from aidlc-team's 「AI-DLC 团队」, so both apps can be installed).
LOCAL_FOLDER = "Brain 需求"        # brain-dev sessions on this machine: a folder per repo, in it one per requirement
RUNNER_FOLDER = "Brain 运行机"     # brain-run sessions the team runner dispatches, one subfolder per run

# the agent of the sessions this app opens: ~/.kiro/agents/brain-dev-crew.json (brain crew-agent), Lean's three
# hooks in it. Not brain-dev: KiroCrew lets a repo's own .kiro/agents/brain-dev.md (for kiro-cli) shadow that name, and
# the hooks with it (E2E-1). brain-kit's cli.CREW_AGENT names it when it has one (crewcheck.crew_agent).
LOCAL_AGENT = "brain-dev-crew"
OLD_AGENT = "brain-dev"            # what sessions were opened with before: those keep working
RUNNER_AGENT = "brain-run"         # ~/.kiro/agents/brain-run.json on the team runner
# the label of an MR whose run on the team runner the product accepted and whose session is done: a person merges it
# (brain-kit's bridge, or team/runwatch.py with a brain-kit before 769efc7, puts it on in place of running_label and
# takes it off at the merge): kit.json accepted_label, this when kit.json (or a brain-kit before it) names none
MERGE_LABEL = "ai-ready-to-merge"


def accepted_label(kit) -> str:
    """kit.json accepted_label: the label of a run accepted and done; "" when the team wants none (then only
    running_label comes off, and the bridge's ready note on the MR is what says it waits for its merge)."""
    return str(kit.get("accepted_label", MERGE_LABEL) or "")

# KiroCrew lets an agent work only under ~/workspace(s) or ~/workplace(s): every requirement's worktree lives here.
WORK_ROOT = _Path.home() / "workplace" / "brain-app"

APP_ROOT = _Path(__file__).resolve().parents[2]  # the app's folder: the installed copy or the dev checkout

TICK_S = 2.0            # sessions are polled this often
TEAM_INTERVAL_S = 60.0  # the bridge loop's default interval (bridge.json "interval" wins)
CACHE_S = 4.0           # a repo scan is reused for this long

KEY_RE = _re.compile(r"^[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}$")
SLUG_RE = _re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
RUN_ID_RE = _re.compile(r"^RUN-[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}-[1-9][0-9]{0,5}$")
# the id of a question the bridge asks on an MR, as brain-kit's decisions.DID reads it: Q-<n>, or D-<n> as a bridge
# before brain-kit 81380eb asked it (one ledger counts both, so a number is one question: decisions.same_question).
# D-<n> on an MR is otherwise a row of the run's decisions.md.
QUESTION_ID = r"[DQ]-[1-9][0-9]*"
REPO_ID_RE = _re.compile(r"^(r[1-9][0-9]{0,2}|runner)$")


def windows_store_alias(path: str) -> bool:
    """A Microsoft Store app execution alias (…\\WindowsApps\\python.exe): a stub that opens the Store or fails, though
    os.access(X_OK) is true for it as for every file on Windows."""
    return "\\windowsapps\\" in _os.path.normcase(str(path)) + "\\"


def _binary(env: str, preferred: tuple, name: str) -> str:
    """An executable: ``$env``, else the first of *preferred* that exists, else *name* on PATH or the usual places."""
    if _os.environ.get(env):
        return _os.environ[env]
    for path in preferred:
        if path and _os.access(path, _os.X_OK):
            return path
    extra = [] if _os.name == "nt" else ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    path = _os.pathsep.join([_os.environ.get("PATH", ""), *extra])
    found = _shutil.which(name, path=path)
    return found if found and not (_os.name == "nt" and windows_store_alias(found)) else name


_WIN_GIT = tuple(
    _os.path.join(root, "Git", "cmd", "git.exe")
    for root in (_os.environ.get("ProgramFiles", ""), _os.environ.get("LOCALAPPDATA", ""))
    if root
)
# The real git before macOS's /usr/bin/git, an xcrun shim that costs ~30 ms per call.
GIT_BIN = _binary("BRAIN_APP_GIT", _WIN_GIT + ("/opt/homebrew/bin/git", "/usr/local/bin/git",
                                    "/Library/Developer/CommandLineTools/usr/bin/git",
                                    "/Applications/Xcode.app/Contents/Developer/usr/bin/git"), "git")
def _py_launcher() -> str:
    """The interpreter ``py -3`` (python.org's launcher) starts, or ""."""
    py = _shutil.which("py")
    if not py or windows_store_alias(py):
        return ""
    import subprocess as _subprocess
    try:
        p = _subprocess.run([py, "-3", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True,
                            timeout=15, stdin=_subprocess.DEVNULL, check=False)
    except (OSError, _subprocess.SubprocessError):
        return ""
    got = (p.stdout or "").strip()
    return got if p.returncode == 0 and _os.path.isfile(got) and not windows_store_alias(got) else ""


def _windows_python() -> tuple:
    """Windows candidates for PYTHON_BIN, best first: ``py -3``'s interpreter, ``python`` on PATH, the Python running
    this app; never a Store alias."""
    found = (_py_launcher(), _shutil.which("python") or "", _sys.executable)
    return tuple(p for p in found if p and _os.path.isfile(p) and not windows_store_alias(p))


# Python for brain-kit's CLI: the person's Python on Windows; system python3 on macOS/Linux. brain-kit is stdlib-only.
_WIN_PYTHON = _windows_python() if _os.name == "nt" else ()
PYTHON_BIN = _binary("BRAIN_APP_PYTHON", _WIN_PYTHON + ("/usr/bin/python3", "/opt/homebrew/bin/python3",
                                                        "/usr/local/bin/python3"),
                     "python" if _os.name == "nt" else "python3")


def kirocrew_bin() -> str:
    """The kirocrew CLI (which may not be on the gateway's PATH); "" when there is none."""
    if _os.environ.get("BRAIN_APP_KIROCREW"):
        return _os.environ["BRAIN_APP_KIROCREW"]
    candidates = (
        _os.path.expanduser("~/.kiro/crew/kirocrew-bin/kirocrew.cmd"),
        _os.path.expanduser("~/.local/bin/kirocrew"),
        "/opt/homebrew/bin/kirocrew",
        "/usr/local/bin/kirocrew",
    )
    for p in candidates:
        if _os.access(p, _os.X_OK):
            return p
    return _shutil.which("kirocrew") or ""
