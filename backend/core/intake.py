"""开需求: claim a key, take documents through brain-kit's five gates, start the run, open its brain-dev session.

- ``next_key``: the key a start would claim (tracker none), from the claims this machine has seen; GitLab decides at
  the start (brain-kit pushes claim/<KEY>; two people racing get two keys).
- ``check``: brain-kit's dry run in this process (intake.package.build, dry_run=True): every finding, every gate
  that would stop it, verbatim; nothing is written (the intake store folder is created if missing, as brain does).
  brain-kit 72b278e's "review" findings (请你确认: may be a name or a password, may as well be a word: neither masked
  nor refused) are also listed on their own, per file, for the person to check before the start.
- ``start``: ``brain start`` itself, run as a command in a fresh worktree of the repo (one folder per requirement
  under work_root, so several requirements can be open at once and each session has its own directory); its output
  verbatim. Materials go to the person's intake store, never into a repo.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import bk, flowview, lean_view, problems, tokens
from .constants import KEY_RE, PYTHON_BIN, SLUG_RE
from .repo import Repo, parse_branch

CLASSES = ("public", "internal", "confidential", "secret", "unsure")
KIT = ".brain/kit.json"
CLASS_ZH = {"public": "公开", "internal": "内部", "confidential": "机密", "secret": "绝密", "unsure": "不确定"}
# brain-kit's finding kinds (intake/checks.py), as a person says them
KIND_ZH = {"hkid": "香港身份证号", "cnid": "身份证号", "phone": "电话", "email": "邮箱", "card": "卡号", "person": "人名",
           "private_key": "私钥", "cloud_key": "云访问密钥", "bearer": "令牌", "token": "令牌", "kv_secret": "密码",
           "secret": "密码", "amount": "金额", "company": "公司名", "contract": "合同号", "url": "链接",
           "approval_line": "像审批的行", "injection": "像指令的句子"}
# a finding part's label (intake/package.py build) → what happened to it
PART_ZH = {"个人信息": "已打码", "密钥": "已打码，请换一把新的", "像指令的行": "已标成引用，不会被当成指令",
           "链接": "只收了地址，没收链接里的内容"}
PART_RE = re.compile(r"^(?P<label>[^（\s]+)（(?P<how>[^）]*)）\s*(?P<kinds>.+)$")
KINDS_RE = re.compile(r"(?P<k>[a-z_:]+)×(?P<n>\d+)")
LINE_RE = re.compile(r"^- \*\*(?P<id>D\d+) (?P<name>.+?)\*\*：(?P<rest>.*)$")
# gates that stop (blocking) and hard stops (error) as brain-kit says them → what to do on this page
GATE_ZH: list[tuple["re.Pattern[str]", Any]] = []
# brain-kit's review part of a file's finding line (intake.package.build, 72b278e): 请你确认 N 处（…）：「…」、「…」
REVIEW_RE = re.compile(r"请你确认 [0-9]+ 处（[^）]*）：「.*?」(?:、「.*?」)*(?=；|$)")
FILE_RE = re.compile(r"^- \*\*(.+?)\*\*：")
MAX_DOCS = 50
MAX_TEXT = 20000
TEXT_DOC = "需求描述.md"
START_TIMEOUT_S = 900
MAX_OUT = 20000


def shown_name(name: str) -> str:
    """A file's name as brain-kit gives it: its path under the folder the person gave, made with os.sep
    (intake/package.py's relpath), so 需求\\退款需求.md on Windows. Said with '/', as on every other system: a Windows
    file name cannot hold a backslash, so nothing else in it changes."""
    return name.replace("\\", "/") if os.name == "nt" else name


def shown_finding(line: str) -> str:
    """One of brain-kit's finding lines with its file's name said as shown_name says it (only the name: the rest may
    quote the document)."""
    m = FILE_RE.match(line)
    return line[:m.start(1)] + shown_name(m.group(1)) + line[m.end(1):] if m else line


class IntakeError(Exception):
    pass


def next_key(repo: Repo, *, local_only: bool = False) -> dict[str, Any]:
    """What 开需求 needs to know about *repo* before a start: the key a start would claim (tracker none), whether gate 2
    takes confidential material here (kit.json intake.allow_confidential), and *push*: the default branch has
    brain-kit in this checkout only, not on origin, where `brain start` makes the requirement's branch from (an in-place
    install not pushed yet): {branch, remote_url} for 「推送」, None when nothing waits. *fast*: whether a fast run
    (快速) may start here (flowview.offer; *local_only*: no remote or GitLab project to open its MR in)."""
    cfg = repo.cfg
    from .family import JIRA_REPO, NO_SPLIT
    big = {"ok": False, "why": JIRA_REPO} if cfg["tracker"] != "none" else \
        {"ok": True, "why": ""} if bk.has("split") else {"ok": False, "why": NO_SPLIT}
    return {"repo": repo.id, "key": free_key(repo) if cfg["tracker"] == "none" else None, "tracker": cfg["tracker"],
            "prefix": cfg["req_prefix"], "error": "",
            "allow_confidential": bool((cfg.get("intake") or {}).get("allow_confidential")), "push": unpushed(repo),
            "big": big, "fast": flowview.offer(repo.path, repo.main_ref(), local_only=local_only)}


def free_key(repo: Repo) -> str:
    """The key a start claims in a repo whose tracker is none: one past the highest claim/<PREFIX>-<n> here or on
    origin."""
    prefix = repo.cfg["req_prefix"]
    rx = re.compile(r"^refs/(?:heads|remotes/origin)/claim/%s-([1-9][0-9]*)$" % re.escape(prefix))
    taken = {int(m.group(1)) for m in (rx.match(r) for r in repo.git.refs("refs/heads/claim/",
                                                                          "refs/remotes/origin/claim/")) if m}
    return "%s-%d" % (prefix, max(taken or {0}) + 1)


def unpushed(repo: Repo) -> dict[str, str] | None:
    d = repo.cfg["default_branch"]
    url = repo.git.out("remote", "get-url", "origin")
    if not url or not repo.git.ok("rev-parse", "-q", "--verify", "refs/remotes/origin/%s^{commit}" % d):
        return None
    if repo.git.ok("cat-file", "-e", "refs/remotes/origin/%s:%s" % (d, KIT)):
        return None
    if not repo.git.ok("cat-file", "-e", "refs/heads/%s:%s" % (d, KIT)):
        return None
    return {"branch": d, "remote_url": url}


def _lines(v: Any, limit: int = MAX_DOCS) -> list[str]:
    if isinstance(v, str):
        v = v.splitlines()
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if isinstance(x, str) and str(x).strip()][:limit]


PATH_SEP_RE = re.compile(r"[\s,，、；;]+")
MAX_PATHS = 50


def expected_paths(v: Any) -> list[str]:
    """The expected paths of the form or the API: a list (one path per item, as given), or one string of paths
    separated by commas, spaces or new lines (``"calc.py,tests"``, ``"src/pay tests"``). Anything else is an
    IntakeError. brain-kit's ``brain start --paths`` takes them comma separated."""
    if v is None or v == "":
        return []
    if isinstance(v, str):
        items = PATH_SEP_RE.split(v)
    elif isinstance(v, list) and all(isinstance(x, str) for x in v):
        items = v
    else:
        raise IntakeError("预计改动的路径要写成一串，用逗号或空格分开")
    out = []
    for p in (x.strip() for x in items):
        if p and p not in out:
            out.append(p)
    if len(out) > MAX_PATHS:
        raise IntakeError("预计改动的路径最多 %d 个" % MAX_PATHS)
    return out


def typed_text(v: Any) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise IntakeError("「用一段话说需求」要是一段文字")
    text = v.strip()
    if len(text) > MAX_TEXT:
        raise IntakeError("「用一段话说需求」最多 %d 个字（现在 %d 个）：长的请存成文档再交" % (MAX_TEXT, len(text)))
    return text


def clean_body(repo: Repo, body: dict[str, Any], *, start: bool) -> dict[str, Any]:
    """The form, checked; IntakeError says what is wrong (in Chinese)."""
    cfg = repo.cfg
    slug = str(body.get("slug") or "").strip().lower()
    if not SLUG_RE.match(slug):
        raise IntakeError("英文短名只能是小写字母、数字和 -（最多 40 个字）")
    title = " ".join(str(body.get("title") or "").split())[:200]
    if start and not title:
        raise IntakeError("写一个需求标题")
    key = str(body.get("key") or "").strip().upper()
    if key and not KEY_RE.match(key):
        raise IntakeError("需求号要像 %s-12" % cfg["req_prefix"])
    if key and cfg["tracker"] == "none" and not key.startswith(cfg["req_prefix"] + "-"):
        raise IntakeError("这个仓库的需求号以 %s- 开头" % cfg["req_prefix"])
    if cfg["tracker"] == "jira" and not key:
        raise IntakeError("这个仓库接 Jira：要写 Jira 的需求号")
    docs = _lines(body.get("docs"))
    for d in docs:
        p = os.path.expanduser(d)
        if not os.path.isabs(p):
            raise IntakeError("文档要写这台电脑上的绝对路径：%s" % d)
        if not os.path.exists(p):
            raise IntakeError("找不到：%s" % d)
    text = typed_text(body.get("text"))
    material = bool(docs or text)
    cls = str(body.get("classification") or "")
    if material and cls not in CLASSES:
        raise IntakeError("第 2 关：选一个密级（公开、内部、机密、绝密、不确定）")
    business = str(body.get("business") or "")
    if business not in ("", "keep", "mask"):
        raise IntakeError("第 3 关：金额、公司名、合同号选「原样保留」或「换成占位符」")
    if material and body.get("consent") is not True:
        raise IntakeError("第 1 关：勾上「我是作者，或已取得作者同意」")
    if body.get("fast") is True and body.get("big") is True:
        raise IntakeError("「快速」和「大需求」只能选一个")
    exclude = _lines(body.get("exclude"), 30)
    paths = expected_paths(body.get("paths"))
    base_branch = str(body.get("base_branch") or "").strip()
    if base_branch and (not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$", base_branch)
                        or ".." in base_branch or "@{" in base_branch):
        raise IntakeError("基线分支格式不对")
    for p in paths:
        if not re.match(r"^[A-Za-z0-9_./*-][A-Za-z0-9_./* -]{0,199}$", p) or ".." in p or p.startswith("/"):
            raise IntakeError("预计改动的路径要是仓库里的相对路径（列表，或用逗号、空格分开的一串）：%s" % p)
    return {"slug": slug, "title": title, "key": key, "docs": [os.path.expanduser(d) for d in docs], "text": text,
            "classification": cls, "business": business, "consent": body.get("consent") is True,
            "exclude": exclude, "paths": paths, "fast": body.get("fast") is True, "base_branch": base_branch}


@contextlib.contextmanager
def documents(b: dict[str, Any]) -> Iterator[list[str]]:
    """TEXT_DOC's folder is readable only by this user (tempfile.mkdtemp) and goes when the block ends: brain-kit reads
    --doc files only while it builds the package, whose manifest names its sources without their paths."""
    if not b["text"]:
        yield b["docs"]
        return
    folder = tempfile.mkdtemp(prefix="brain-intake-")
    try:
        path = os.path.join(folder, TEXT_DOC)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write(b["text"] + "\n")
        yield [path] + b["docs"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def store_path(repo: Repo) -> str:
    """Where brain-kit keeps material packages on this machine, as cli._store finds it, without making the folder: a
    dry run only reads it (the next package id), so 先检查 creates nothing (BRAINKIT_REQUESTS.md 35)."""
    s = os.environ.get("BRAIN_INTAKE_DIR") or repo.git.out("config", "brain.intake") or "~/.brain/intake"
    return os.path.abspath(os.path.expanduser(s))


def check(repo: Repo, body: dict[str, Any], me: str | None) -> dict[str, Any]:
    """brain-kit's dry run of the five gates (blocking: call it in a thread)."""
    out = {"ok": False, "key": None, "package": None, "classification": None, "segments": 0, "sources": 0,
           "findings": [], "review": [], "blocking": [], "blocking_raw": [], "files": [], "refused": [], "error": ""}
    try:
        b = clean_body(repo, body, start=False)
    except IntakeError as exc:
        out["error"] = str(exc)
        return out
    key = b["key"] or next_key(repo)["key"]
    out["key"] = key
    with documents(b) as docs:
        if not docs:
            out["error"] = "没有文档，也没写一段话：不用检查，可以直接开工"
            return out
        pkg = bk.m("intake.package")
        try:
            store = store_path(repo)
            rep = pkg.build(docs, key, store, submitter=me or "unknown", consent=b["consent"],
                            classification=b["classification"], business=b["business"] or None,
                            kit_intake=repo.cfg["intake"], dry_run=True, exclude=b["exclude"])
        except bk.brain_error() as exc:
            out["error"] = gate_text(str(exc), b)
            out["blocking_raw"] = [str(exc)]
            return out
        except (OSError, ValueError) as exc:
            out["error"] = "读不了文档：%s" % str(exc)[:300]
            return out
    raw = [str(x) for x in rep.get("blocking") or []]
    out.update(ok=not raw, package=rep.get("package"), classification=rep.get("classification"),
               segments=int(rep.get("segments") or 0), sources=int(rep.get("sources") or 0),
               findings=[shown_finding(str(x)) for x in rep.get("findings") or []],
               blocking=[gate_text(x, b) for x in raw], blocking_raw=raw,
               refused=[{"id": str(r.get("id")), "name": shown_name(str(r.get("name"))),
                         "reason": refused_text(str(r.get("reason"))), "raw": str(r.get("reason"))}
                        for r in rep.get("refused") or []])
    out["review"] = review_items(out["findings"])
    out["files"] = file_items(out["findings"], b["business"])
    return out


def _kinds(text: str) -> str:
    """'phone×2, email×1' → '电话 2 处、邮箱 1 处'; {'amount': 4} (brain-kit's summary) too."""
    pairs = [(m.group("k"), m.group("n")) for m in KINDS_RE.finditer(text)] or \
        re.findall(r"'([a-z_]+)': (\d+)", text)
    return "、".join("%s %s 处" % (KIND_ZH.get(k, k), n) for k, n in pairs) or text


def _marked(text: str, cls: str) -> tuple[list[str], str]:
    """brain-kit's 「a.pdf=confidential, b.docx=secret」 / 「你选的是 unsure」 / (before dac1856) 「a.pdf」 for *cls*: (the
    files it names, said 「a.pdf 标着机密」 by file name: an older brain-kit put the document code first), the class the
    person picked ('' when it names files)."""
    files, picked = [], ""
    for part in [x.strip() for x in text.split(",") if x.strip()]:
        m = re.match(r"^你选的是 (?P<c>[a-z]+)$", part)
        if m:
            picked = m.group("c")
            continue
        m = re.match(r"^(?:D\d+ )?(?P<f>.+?)(?:=(?P<c>[a-z]+))?$", part)
        files.append("%s 标着%s" % (shown_name(m.group("f")), CLASS_ZH.get(m.group("c") or cls, m.group("c") or cls)))
    return files, picked


SUMMARY = "先请产品写一份脱敏摘要，交摘要"
GATE2 = {"confidential": ("这个仓库不收机密材料", ("confidential", "unsure")), "secret": ("绝密材料不收", ("secret",))}


def _gate2(what: str, cls: str, picked: str) -> str:
    """Gate 2's stop line for material taken as *cls*: what this repo refuses, why (the files marked, the class picked),
    what to do. Leaving a file out helps only when a file is the cause: the person's own pick (brain-kit's 你选的是, or
    *picked* when gate 2 refuses it here) is changed on gate 2, or summarised."""
    rule, refuses = GATE2[cls]
    files, said_pick = _marked(what, cls)
    pick = said_pick or (picked if picked in refuses else "")
    why = "、".join(files + (["你选的是「%s」" % CLASS_ZH.get(pick, pick)] if pick else []))
    head = "第 2 关：%s%s：%s" % (rule, "（%s）" % why if why else "", SUMMARY)
    return head if pick or not files else head + "；不想交这份，就把它写进「不收这些文件」"


def _taken_none(listed: str) -> str:
    """brain-kit's 「D01 pic/截图.png（图片不单独收（没有 OCR）：…）；D02 …」: each file by its name, why in words."""
    out = []
    for part in [x.strip() for x in listed.split("；") if x.strip()]:
        m = re.match(r"^(?:D\d+ )?(?P<n>.+?)（(?P<r>.*)）$", part)
        out.append("%s（%s）" % (shown_name(m.group("n")), refused_text(m.group("r"))) if m else part)
    return "没有一个文件收得进来，这次没有材料可交：%s。按原因改好再交" % "；".join(out)


GATE_ZH += [(re.compile(rx), fn) for rx, fn in (
    # brain-kit 2053939 names the file: 「…），而 .brain/kit.json 的 intake.allow_confidential 是 false（不收机密）」
    (r"^门 2：材料按机密处理（(?P<w>.*)），而 (?:\.brain/kit\.json 的 )?intake\.allow_confidential 是 false",
     lambda g, b: _gate2(g["w"], "confidential", b.get("classification") or "")),
    # brain-kit dac1856: 门 2：材料按绝密处理（你选的是 secret / a.pdf=secret）：绝密材料不收，不写材料包。…; before it:
    # 门 2：材料是绝密（a.pdf），不收，只留哈希
    (r"^门 2：材料按绝密处理（(?P<w>.*?)）：绝密材料不收",
     lambda g, b: _gate2(g["w"], "secret", b.get("classification") or "")),
    (r"^门 2：材料是绝密（(?P<w>.*)），不收",
     lambda g, b: _gate2(g["w"], "secret", b.get("classification") or "")),
    (r"^门 2：--classification", lambda g, b: "第 2 关：选一个密级"),
    (r"^门 3：找到商业敏感内容 (?P<s>.*?)，请选 --business",
     lambda g, b: "第 3 关：找到%s：在第 3 关选「原样保留」或「换成占位符」；不想交的文件写进「不收这些文件」" % _kinds(g["s"])),
    (r"^门 5：(?P<f>.+?) 里有私钥或云访问密钥",
     lambda g, b: "第 5 关：%s 里有私钥或云访问密钥，整份不收：先从文档里删掉，再换一把新密钥" % shown_name(g["f"])),
    (r"^门 1：确认你是作者", lambda g, b: "第 1 关：勾上「我是作者，或已取得作者同意」"),
    # brain-kit 2340f88: a set where no file can be taken stops instead of writing an empty package
    (r"^没有一个文件收得进来，不写材料包：(?P<l>.+?)。请按原因改好再交。?$", lambda g, b: _taken_none(g["l"])),
    # brain-kit f3ca3ec says when the excludes left nothing; before it, and for an empty folder: no reason
    (r"^没有可收的文件（--exclude 把文件都去掉了）$",
     lambda g, b: "没有可收的文件：「不收这些文件」把给的文件都去掉了：少写几个，或者不交文档"),
    (r"^没有可收的文件$", lambda g, b: "没有可收的文件：给的文件夹里没有文件" if b and not b.get("exclude") else
     "没有可收的文件：文档是空的，或者都被「不收这些文件」排除了"),
)]


def gate_text(line: str, body: dict[str, Any] | None = None) -> str:
    """One of brain-kit's gate lines (or hard stops) as the page action; a line nobody mapped as it is. *body*: the
    form checked (clean_body), for what brain-kit's line does not say: the class picked, whether files were left out."""
    s = str(line or "")
    for rx, fn in GATE_ZH:
        m = rx.match(s)
        if m:
            return fn({k: (v or "") for k, v in m.groupdict().items()}, body or {})
    return s


# why brain-kit did not take a file (intake/convert.py's Refused), said as what to do; its own words stay in findings
REFUSED_ZH = [(re.compile(rx), say) for rx, say in (
    (r"^图片(?:文件)?不(?:单独)?收（没有 OCR）", "图片里的字读不出来：把图里的文字写进文档再交"),
    (r"^PDF 几乎没有文字", "这份 PDF 几乎没有文字（像是扫描件），读不出来：请交文字版"),
    (r"^PDF 需要 MarkItDown", "这台机器读不了 PDF：请另存为 docx 再交"),
    (r"^PDF 转换失败", "这份 PDF 读不出来：请另存为 docx 再交"),
    (r"^文本编码无法识别", "文字的编码认不出来：请另存为 UTF-8 的文本再交"),
    (r"^文件里有 XML DOCTYPE", "文件里有不安全的声明：另存一份再交"),
    (r"^XML 损坏", "文件里的内容坏了：另存一份再交"),
    (r"^不是有效的 (?:xlsx|docx)", "这份文件不完整：另存一份再交"),
    (r"^解压后过大", "解开以后太大"),
    (r"^文件内容损坏或格式不对", "文件内容坏了或格式不对：另存一份再交"),
    (r"^看起来不是文本文件", "看起来不是文本文件"),
)]


def refused_text(reason: str) -> str:
    """brain-kit's reason a file was not taken, in words (REFUSED_ZH); one nobody mapped as it is."""
    for rx, say in REFUSED_ZH:
        if rx.match(reason):
            return say
    return reason


def file_items(findings: list[str], business: str) -> list[dict[str, Any]]:
    """brain-kit's finding lines, one per file, said plainly: {id, name, items (what was found and what happened to
    it), review (请你确认: '' when none), refused (why the file was not taken: '' when it was)}."""
    out = []
    for line in findings:
        m = LINE_RE.match(line)
        if not m:
            continue
        rest = m.group("rest")
        f = {"id": m.group("id"), "name": shown_name(m.group("name")), "items": [], "review": "", "refused": ""}
        if rest.startswith("没收——"):
            f["refused"] = refused_text(rest[len("没收——"):])
            out.append(f)
            continue
        rv = REVIEW_RE.search(rest)
        if rv:
            f["review"] = rv.group(0)
            rest = rest[:rv.start()] + rest[rv.end():]
        for part in [x.strip() for x in rest.split("；") if x.strip() and x.strip() != "无"]:
            pm = PART_RE.match(part)
            if pm and pm.group("label") in PART_ZH:
                f["items"].append("%s：%s" % (_kinds(pm.group("kinds")), PART_ZH[pm.group("label")]))
            elif pm and pm.group("label") == "商业敏感":
                f["items"].append("%s：%s" % (_kinds(pm.group("kinds")), "已换成占位符" if business == "mask" else "原样保留"))
            elif re.match(r"^隐藏内容 \d+ 处", part):
                f["items"].append("看不见的内容 %s 处：单独放着，不当需求用" % re.findall(r"\d+", part)[0])
            elif re.match(r"^图片 \d+ 张", part):
                f["items"].append("图片 %s 张：图片里的字读不出来，涉及图片的地方要你确认" % re.findall(r"\d+", part)[0])
            else:
                f["items"].append(part)
        out.append(f)
    return out


def review_items(findings: list[str]) -> list[str]:
    """brain-kit's 请你确认 parts of the finding lines, one per file, with the file they are in: what may be a name or a
    password but may as well be a word (not masked; if it is one, the person changes the document and checks again)."""
    out = []
    for line in findings:
        m = REVIEW_RE.search(line)
        if m:
            f = FILE_RE.match(line)
            out.append(("%s：" % shown_name(f.group(1)) if f else "") + m.group(0))
    return out


def _worktree_for(repo: Repo, work_root: str, slug: str) -> Path:
    base = Path(work_root).expanduser() / repo.name
    for n in range(1, 100):
        p = base / (slug if n == 1 else "%s-%d" % (slug, n))
        if not p.exists():
            return p
    raise IntakeError("工作区目录名都被占用了：%s" % base)


def brain_cmd() -> list[str]:
    """``bin/brain`` as a command; on Windows through brain_win.py (its stop file, bkwin's run, Lean installed without
    bash), in Python's UTF-8 mode."""
    if os.name == "nt":
        return [PYTHON_BIN, "-X", "utf8", "-I", str(Path(__file__).resolve().parent / "brain_win.py"),
                str(bk.root())]
    return [PYTHON_BIN, "-I", str(bk.root() / "bin" / "brain")]


def _brain_start(repo: Repo, b: dict[str, Any], wt: Path) -> tuple[int, str]:
    """``brain start`` in the new worktree *wt* with the cleaned body *b*: its exit status and what it said."""
    args = ["start", b["slug"], "--title", b["title"]]
    if b["key"] and not (repo.cfg["tracker"] == "none" and b["key"] == free_key(repo)):
        args += ["--key", b["key"]]  # the next free key is taken by brain-kit itself (it asks GitLab, this did not)
    if b["paths"]:
        args += ["--paths", ",".join(b["paths"])]
    if b["fast"]:
        args.append("--fast")
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "PYTHONIOENCODING": "utf-8"})
    env = tokens.brain_env(env)
    with documents(b) as docs:
        if docs:
            args += ["--classification", b["classification"], "--consent"]
            if b["business"]:
                args += ["--business", b["business"]]
            for g in b["exclude"]:
                args += ["--exclude", g]
            args += ["--doc", *docs]
        try:
            r = subprocess.run(brain_cmd() + args, cwd=str(wt), capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=START_TIMEOUT_S, env=env)
            return r.returncode, ((r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")).strip()
        except subprocess.TimeoutExpired:
            return 124, "brain start 超过 %d 秒没结束" % START_TIMEOUT_S
        except OSError as exc:
            return 127, "跑不了 brain：%s" % exc


def start(repo: Repo, body: dict[str, Any], work_root: str, *, local_only: bool = False) -> dict[str, Any]:
    """``brain start`` in a new worktree (blocking: call it in a thread); ``--fast`` for a fast run, refused first,
    before anything is made, when this repo does not offer it (next_key's *fast*)."""
    out = {"ok": False, "key": None, "branch": None, "intent": None, "worktree": None, "output": "", "slot": None,
           "url": None, "session_error": "", "problem": None, "me": None}
    b = clean_body(repo, body, start=True)
    if b["fast"]:
        offer = flowview.offer(repo.path, repo.main_ref(), local_only=local_only)
        if not offer["ok"]:
            raise IntakeError(offer["why"])
    wt = _worktree_for(repo, work_root, b["slug"])
    wt.parent.mkdir(parents=True, exist_ok=True)
    d = b["base_branch"] or repo.cfg["default_branch"]
    # an explicit base branch must exist; without one, keep the default branch's fallback to HEAD
    cands = ("refs/remotes/origin/" + d, "refs/heads/" + d) + (() if b["base_branch"] else ("HEAD",))
    base = next((r for r in cands if repo.git.ok("rev-parse", "-q", "--verify", r + "^{commit}")), "")
    if not base:
        raise IntakeError("找不到基线分支 %s：先从远端取最新，或换一个分支" % d)
    p = repo.git.run("worktree", "add", "-q", "--detach", str(wt), base, timeout=120)
    if p.returncode != 0:
        raise IntakeError("建工作区失败：%s" % (p.stderr or p.stdout).strip()[:300])
    try:
        code, text = _brain_start(repo, b, wt)
    except BaseException:
        repo.git.run("worktree", "remove", "--force", str(wt))
        raise
    out["output"] = text[-MAX_OUT:]
    branch = repo.git.run("rev-parse", "--abbrev-ref", "HEAD", cwd=str(wt)).stdout.strip()
    parsed = parse_branch(branch, repo.cfg["branch_prefix"])
    if code != 0 or not parsed:
        if not parsed:  # nothing was started in it: no worktree is left behind
            repo.git.run("worktree", "remove", "--force", str(wt))
        out["output"] = out["output"] or "brain start 失败（退出码 %d）" % code
        out["problem"] = problems.start_row(out["output"], repo=repo.path)
        repo.invalidate()
        return out
    key = parsed["key"]
    rec = None
    try:
        import json
        rec = json.loads((wt / repo.cfg["runs_dir"] / key / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = None
    out.update(ok=True, key=key, branch=branch, intent=(rec or {}).get("intent"), worktree=str(wt))
    repo.invalidate()
    return out


INTENT_RE = lean_view.INTENT_RE
PKG_RE = re.compile(r"^PKG-[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}-[1-9][0-9]{0,4}$")
APPROVAL_LINE_RE = re.compile(r"(?im)^[ \t>*-]*(approve|approved|reject|批准|同意|驳回|拒绝)\b")
FAST_LINE = "快速模式：这次不开 Lean intent（不跑 lean new / lean use），不走阶段和审批，直接按我的要求写代码。"
# what a flow adds to the first message (brain-kit's flows.Flow values): to its first sentence, and the lines after it
KICKOFF_WORDS: dict[str, tuple[str, tuple[str, ...]]] = {"lean": ("", ()), "fast": ("，快速模式", (FAST_LINE,))}


def kickoff(key: str, branch: str, intent: str | None, materials: list[str], flow: str = "lean") -> str:
    """The first message to a requirement's brain-dev session: ids only, each checked against its format (run.json is
    agent-writable: an "intent" with a line break must not smuggle an approval line in), no requirement text, nothing a
    person typed; a line that reads like an approval is dropped whatever happens. *flow*: the run's (a fast run is
    told it has no Lean intent to open)."""
    mode, said = KICKOFF_WORDS[flow]
    key = key if KEY_RE.match(key or "") else "?"
    branch = branch if parse_branch(branch or "", branch.split("/", 1)[0] if branch else "ai") else "?"
    intent = intent if isinstance(intent, str) and INTENT_RE.match(intent) else None
    pkgs = [p for p in materials if isinstance(p, str) and PKG_RE.match(p)]
    lines = ["这是需求 %s 的本地开发会话%s。分支 %s%s。" % (key, mode, branch, "，Lean intent %s" % intent if intent else ""),
             *said,
             "按 brain-dev 的步骤开始：先读 AGENTS.md 和 brain/ 下的四个文件，再读 runs/%s/run.json" % key
             + ("" if not pkgs else "，然后读材料包 .brain-materials/%s/toc.md" % pkgs[0]) + "。",
             "有问题一次问完，每题带推荐答案。"]
    return "\n".join(l for l in lines if not APPROVAL_LINE_RE.match(l))


# the first message's last line in a session opened by 重开一个会话 (service.reopen_session): where the last one stopped
RESUME_KICKOFF = "这是重开的会话：上一个会话停下了。先读 Lean 的 aidlc-state.md 里的 Session notes，从那里接着做。"
# per flow; a fast run keeps no Lean note: its commits and its decisions.md say how far it got
RESUME: dict[str, str] = {
    "lean": RESUME_KICKOFF,
    "fast": "这是重开的会话：上一个会话停下了。先看 git log 和 git status{decisions}，看上次做到哪，从那里接着做。",
}
DECISIONS_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/decisions\.md$")
# the one turn an idle session gets after 转完整流程 (`brain full`): the run is a Lean run now
SWITCHED_LINE = "这个需求转成了完整流程：Lean intent {intent}。按 brain-dev 和 Lean 的步骤接着做：先写需求，写好请我批准。"


def resume_line(flow: str, decisions: str | None) -> str:
    """RESUME of *flow*; *decisions*: the run's decisions.md (flowview.decisions_path), named only when it is a plain
    repo path."""
    plain = isinstance(decisions, str) and DECISIONS_RE.match(decisions)
    return RESUME[flow].format(decisions="，再读 %s（有的话）" % decisions if plain else "")


def switched_line(intent: Any) -> str:
    """SWITCHED_LINE for *intent*; '' when it is not a Lean intent name (run.json is agent-writable)."""
    return SWITCHED_LINE.format(intent=intent) if isinstance(intent, str) and INTENT_RE.match(intent) else ""


def review_task(key: str, branch: str, intent: str | None) -> str:
    """The first message to a requirement's review session: Lean's review line for its intent (lean_view.review_line),
    ids only, checked like kickoff's (no approval line can get in). '' when run.json names no usable intent."""
    line = lean_view.review_line(intent)
    if not line:
        return ""
    key = key if KEY_RE.match(key or "") else "?"
    branch = branch if parse_branch(branch or "", branch.split("/", 1)[0] if branch else "ai") else "?"
    lines = ["这是需求 %s 的审查会话：新开的，没写过这次的代码。分支 %s，Lean intent %s。" % (key, branch, intent), line]
    return "\n".join(l for l in lines if not APPROVAL_LINE_RE.match(l))
