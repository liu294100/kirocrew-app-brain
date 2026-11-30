"""brain-kit as a library, imported from a configured checkout (never edited by this app).

The checkout's ``brainkit`` package is loaded under a private name (``_brainapp_brainkit``), the way the app's own
modules are: nothing goes on ``sys.path``, and nothing else in the gateway process sees it. Every module of brain-kit
imports its siblings relatively, so the package works under any name.

Required modules (the app does nothing without them): common, config, claims, runrec, lean, entries, brainlint, usage,
reflect, sign, cli, intake.package, bridge.handoff, bridge.decisions, bridge.runnerd, bridge.kirocrew (what a session
does now: slot_activity), bridge.delivery (a notice into a run's session, a comment on its MR), rest, flows (a run's
flow, lean or fast, and every rule that differs by flow: the app keeps no copy of one), riskpaths and ci (a fast run's
changes are judged against the risk paths as brain-ci judges them).
Optional ones, added while this app was written, are guarded: trace, evaluate, golden, intents, mrdesc, split
(0d52e97: brain split, claim, start --key, sync; without it the 大需求 features are off), proof (证据: which evidence
`lean verify` sealed and whether it is of the code under review; without it the 证据 row says the brain-kit is too old
and the 产出 drawer lists no evidence), deploys (what a merged change's deploys did: 需求现状's 上线 and the eval's 部署
numbers; without it both are off). A missing or broken optional module turns its feature off (``has()``), with the
import error kept for the page.
The public interfaces of brain-kit 72b278e are required too (NEEDS: the spool signer, the answer verifier bound to
the recorded question note, the question's first line, the hand-over commit rule, run reservations (``signing``) and
pending vouchers, the agent-spec hook functions, GitLab's MR versions and commits; 72b278e: the edit signal, i.e.
GitLab GraphQL's note_edits, decisions.edit_state and DecisionLoop.reply_states, which the hosted bridge and the
signer both go by): an older checkout is refused with a clear error instead of half working.

The checkout must not be writable by the agents' OS user in production: whatever is in it runs inside the gateway.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import os
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from . import secure

PKG = "_brainapp_brainkit"
REQUIRED = ("common", "config", "claims", "runrec", "lean", "entries", "brainlint", "usage", "reflect", "sign", "cli",
            "rest", "intake.package", "bridge.handoff", "bridge.decisions", "bridge.runnerd", "bridge.ledger",
            "bridge.kirocrew", "bridge.delivery", "flows", "riskpaths", "ci")
OPTIONAL = ("trace", "evaluate", "golden", "intents", "mrdesc", "split", "proof", "deploys")   # split: brain-kit 0d52e97
CANDIDATES = ("~/brain-kit", "~/warren_ws/brain-kit", "~/workplace/brain-kit", "/opt/brain-kit")
# The brain-kit a release ships inside the app (scripts/release.sh puts it there; a dev checkout has none).
BUNDLED = Path(__file__).resolve().parents[2] / "vendor" / "brain-kit"
NEEDS = (("sign", "SpoolSigner"), ("sign", "SignerRefused"), ("sign", "signer_from_config"),
         ("bridge.decisions", "check_answer"), ("bridge.decisions", "Q_HEAD_RE"),
         ("bridge.decisions", "VOUCHER_TIME_FIELDS"), ("bridge.decisions", "DecisionLoop.sign_voucher"),
         ("bridge.ledger", "Ledger"), ("bridge.ledger", "RESERVED"), ("bridge.ledger", "Ledger.pending_voucher"),
         ("bridge.handoff", "Bridge.handoff_commit_problems"), ("cli", "missing_lean_hooks"), ("cli", "add_lean_hooks"),
         ("cli", "runner_kit_problems"), ("rest", "head_pushed_at"), ("rest", "GitLab.commit"),
         ("bridge.decisions", "edit_state"), ("bridge.decisions", "DecisionLoop.reply_states"),
         ("rest", "GitLab.note_edits"), ("flows", "of"), ("flows", "refusals"), ("flows", "policy_at"),
         ("flows", "belongs"), ("flows", "decisions_path"), ("flows", "prepare_clone"), ("flows", "action_problem"),
         ("flows", "Refusal.zh"), ("riskpaths", "hits"), ("ci", "changed_paths"), ("ci", "gitlinks"),
         ("bridge.kirocrew", "slot_activity"), ("bridge.kirocrew", "TrustRefused"), ("bridge.delivery", "inert"),
         ("bridge.delivery", "notice_send_id"), ("bridge.delivery", "Delivery._send_once"),
         ("bridge.delivery", "Delivery.tell_mr_once"), ("bridge.handoff", "Bridge.stall_s"))
VERSION_NEEDED = "b572303"

_lock = threading.RLock()
_state: dict[str, Any] = {"path": None, "mods": {}, "errors": {}, "error": "", "version": None}


def default_path() -> str:
    """$BRAINKIT_HOME, else the brain-kit bundled in the app, else the first usual place that holds a brain-kit
    checkout, else ~/brain-kit."""
    env = os.environ.get("BRAINKIT_HOME", "").strip()
    if env:
        return os.path.expanduser(env)
    for c in (str(BUNDLED),) + CANDIDATES:
        p = os.path.expanduser(c)
        if os.path.isfile(os.path.join(p, "brainkit", "__init__.py")):
            return p
    return os.path.expanduser(CANDIDATES[0])


def _install_windows_token_reader(rest: ModuleType) -> None:
    """Use Windows ACLs instead of Unix mode bits when brain-kit reads a token file."""
    if getattr(rest, "_brain_app_windows_token_reader", False):
        return
    brain_error = getattr(rest, "BrainError", RuntimeError)
    default = getattr(rest, "DEFAULT_TOKEN_FILE", "~/.brain/gitlab-token")

    def read_token(env_name: str = "GITLAB_TOKEN", default_file: str = default) -> str:
        token = os.environ.get(str(env_name or ""), "").strip()
        if token:
            return token
        path = os.path.expanduser(str(default_file or default))
        try:
            return secure.read_private(path)
        except PermissionError as exc:
            raise brain_error("%s is readable by others; restrict its Windows ACL to your account" % path) from exc
        except OSError as exc:
            raise brain_error("cannot read %s: %s" % (path, exc)) from exc

    rest.read_token = read_token
    rest._brain_app_windows_token_reader = True


def unload() -> None:
    """Drop every module of the private package (a new path, or the app stopping)."""
    with _lock:
        for k in [k for k in sys.modules if k == PKG or k.startswith(PKG + ".")]:
            sys.modules.pop(k, None)
        _state.update(path=None, mods={}, errors={}, error="", version=None)


def load(path: str) -> dict[str, Any]:
    """Import brain-kit from *path* (a checkout with ``brainkit/``). Returns info(); never raises."""
    path = os.path.realpath(os.path.expanduser(path or ""))
    with _lock:
        if _state["path"] == path and (_state["mods"] or _state["error"]):
            return info()
        unload()
        _state["path"] = path
        pkg_dir = os.path.join(path, "brainkit")
        if not os.path.isfile(os.path.join(pkg_dir, "__init__.py")):
            _state["error"] = "这里没有 brain-kit（找不到 %s/__init__.py）" % pkg_dir
            return info()
        gone = [n for n in REQUIRED if not _has_source(pkg_dir, n)]
        if gone:
            _state["error"] = "brain-kit 太旧（没有 %s）：要 %s 或更新的版本" % ("、".join(gone), VERSION_NEEDED)
            return info()
        try:
            spec = importlib.util.spec_from_file_location(PKG, os.path.join(pkg_dir, "__init__.py"),
                                                          submodule_search_locations=[pkg_dir])
            root = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
            sys.modules[PKG] = root
            spec.loader.exec_module(root)  # type: ignore[union-attr]
            _state["version"] = str(getattr(root, "__version__", "") or "") or None
            mods = {}
            for name in REQUIRED:
                mods[name] = importlib.import_module("%s.%s" % (PKG, name))
        except Exception as exc:  # noqa: BLE001 - a broken checkout must not take the app down
            unload()
            _state["path"] = path
            _state["error"] = "brain-kit 导入失败：%s: %s" % (type(exc).__name__, str(exc)[:300])
            return info()
        lacking = ["%s.%s" % (mod, attr) for mod, attr in NEEDS if _attr(mods[mod], attr) is None]
        if lacking:
            unload()
            _state["path"] = path
            _state["error"] = "brain-kit 太旧（没有 %s）：要 %s 或更新的版本" % ("、".join(lacking), VERSION_NEEDED)
            return info()
        if os.name == "nt":
            _install_windows_token_reader(mods["rest"])
        for name in OPTIONAL:
            try:
                mods[name] = importlib.import_module("%s.%s" % (PKG, name))
            except Exception as exc:  # noqa: BLE001
                _state["errors"][name] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        _state["mods"] = mods
        return info()


def _has_source(pkg_dir: str, name: str) -> bool:
    """The checkout has module *name* (``bridge.handoff``) as a file or a package."""
    base = os.path.join(pkg_dir, *name.split("."))
    return os.path.isfile(base + ".py") or os.path.isfile(os.path.join(base, "__init__.py"))


def _attr(obj: Any, dotted: str) -> Any:
    """``Ledger.reserve_run`` of a module: None when any part is missing."""
    for part in dotted.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj


def info() -> dict[str, Any]:
    return {"path": _state["path"] or "", "ok": bool(_state["mods"]) and not _state["error"],
            "version": _state["version"], "error": _state["error"],
            "modules": {n: n in _state["mods"] for n in OPTIONAL}, "module_errors": dict(_state["errors"])}


def ok() -> bool:
    return bool(_state["mods"]) and not _state["error"]


def has(name: str) -> bool:
    return name in _state["mods"]


def m(name: str) -> ModuleType:
    """A loaded brain-kit module (``m("config")``, ``m("bridge.handoff")``); BrainKitMissing when it is not there."""
    mod = _state["mods"].get(name)
    if mod is None:
        raise BrainKitMissing(name, _state["errors"].get(name) or _state["error"] or "brain-kit 没有装载")
    return mod


def brain_error() -> type:
    """brain-kit's BrainError class (what its functions raise for a user-facing failure)."""
    return m("common").BrainError


def root() -> Path:
    return Path(_state["path"] or default_path())


class BrainKitMissing(RuntimeError):
    def __init__(self, name: str, why: str) -> None:
        super().__init__("brain-kit 的 %s 用不了：%s" % (name, why))
        self.name = name
