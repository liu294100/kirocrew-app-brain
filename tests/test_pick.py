"""选文件… / 选文件夹… (开需求's documents): POST /pick opens this machine's own file dialog with a fixed command and
answers the paths chosen; a cancel is no change; one dialog at a time; one left open too long is closed. No real
dialog opens here: the route runs a fake picker ($BRAIN_APP_PICKER), and the macOS and Linux commands are checked on
a recorded run (and compiled, on macOS, without running)."""

import asyncio
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from appkit import mod
from http_fakes import AppRoute, FakeWeb, call

picker = mod("picker")
AppError = mod("httpkit").AppError


@pytest.fixture(autouse=True)
def no_real_dialog(monkeypatch):
    """A test that forgets its fake gets a picker that is not there, never this machine's dialog."""
    monkeypatch.setenv("BRAIN_APP_PICKER", "/nonexistent/no-real-dialog-in-tests")


def routes(tmp_path):
    svc = mod("service").Service(SimpleNamespace(name="brain", logger=None, data_dir=str(tmp_path / "data")))
    return mod("handlers").build_routes(svc, AppRoute, web=FakeWeb(), is_owner=lambda _r: True)


def fake(tmp_path, monkeypatch, *, out=(), code=0, err="", wait_for=None, sleep=0):
    """Install a tiny Python picker command that runs on every supported platform."""
    script = tmp_path / "picker.py"
    asked_path = tmp_path / "asked"
    lines = [
        "from pathlib import Path",
        "import sys, time",
        "asked = Path(%r)" % str(asked_path),
        "asked.parent.mkdir(parents=True, exist_ok=True)",
        "with asked.open('a', encoding='utf-8') as fh: fh.write(sys.argv[1] + '\\n')",
    ]
    if wait_for:
        opened, go = wait_for
        lines += ["Path(%r).touch()" % str(opened), "while not Path(%r).exists(): time.sleep(0.05)" % str(go)]
    if sleep:
        lines.append("time.sleep(%r)" % sleep)
    if out:
        lines.append("sys.stdout.write(%r)" % ("\n".join(out) + "\n"))
    if err:
        lines.append("sys.stderr.write(%r)" % err)
    lines.append("raise SystemExit(%d)" % code)
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if os.name == "nt":
        command = tmp_path / "picker.cmd"
        command.write_text('@echo off\r\n@set PYTHONIOENCODING=utf-8\r\n"%s" "%%~dp0picker.py" %%*\r\n' % sys.executable, encoding="utf-8")
    else:
        command = script
        command.chmod(0o755)
        script.write_text("#!/usr/bin/env python3\n" + script.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("BRAIN_APP_PICKER", str(command))
    return command


def asked(tmp_path):
    f = tmp_path / "asked"
    return f.read_text().split() if f.exists() else []


def pick(r, body):
    return asyncio.run(call(r, "POST", "/pick", json_body=body))


def test_the_paths_chosen_come_back_absolute_each_once_without_a_trailing_slash(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch, out=("/Users/alice/Downloads/结算 需求.docx", "/Users/alice/Downloads/飞书导出/", "",
                                    "/Users/alice/Downloads/结算 需求.docx", "relative/x.md"))
    r = routes(tmp_path)
    got = pick(r, {"kind": "file"})
    assert got.status == 200, got
    assert got.body == {"paths": ["/Users/alice/Downloads/结算 需求.docx", "/Users/alice/Downloads/飞书导出"]}
    assert pick(r, {"kind": "folder"}).status == 200
    assert asked(tmp_path) == ["file", "folder"]


def test_a_cancel_answers_no_paths_and_no_error(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch, code=1)
    got = pick(routes(tmp_path), {"kind": "folder"})
    assert (got.status, got.body) == (200, {"paths": []})


def test_only_the_two_kinds_open_anything(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch, out=("/x/should-not-run",))
    r = routes(tmp_path)
    for body in ({}, {"kind": ""}, {"kind": "files"}, {"kind": ["file"]}, {"kind": 'file" & (do shell script "touch /tmp/x") & "'}):
        got = pick(r, body)
        assert (got.status, got.code) == (400, "invalid_kind"), body
    assert asked(tmp_path) == []


def test_one_dialog_at_a_time_the_second_click_says_where_the_first_is(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch, out=("/Users/alice/a.docx",), wait_for=(tmp_path / "open", tmp_path / "go"))
    r = routes(tmp_path)

    async def go():
        first = asyncio.ensure_future(call(r, "POST", "/pick", json_body={"kind": "file"}))
        end = time.monotonic() + 10
        while not (tmp_path / "open").exists() and time.monotonic() < end:
            await asyncio.sleep(0.02)
        second = await call(r, "POST", "/pick", json_body={"kind": "folder"})
        (tmp_path / "go").touch()
        return await first, second, await call(r, "POST", "/pick", json_body={"kind": "file"})

    first, second, third = asyncio.run(go())
    assert (second.status, second.code) == (409, "picker_busy")
    assert "已经开着" in second.body["error"]
    assert (first.status, first.body) == (200, {"paths": ["/Users/alice/a.docx"]})
    assert third.status == 200                               # the first one done: free again
    assert asked(tmp_path) == ["file", "file"]               # the second click opened nothing


def test_a_dialog_left_open_too_long_is_closed_and_the_next_click_opens_one(tmp_path, monkeypatch):
    monkeypatch.setattr(picker, "TIMEOUT_S", 0.5)
    fake(tmp_path, monkeypatch, sleep=2)
    r = routes(tmp_path)
    t0 = time.monotonic()
    got = pick(r, {"kind": "file"})
    assert (got.status, got.code) == (408, "picker_timeout")
    assert "再点一次" in got.body["error"]
    assert time.monotonic() - t0 < 10
    fake(tmp_path, monkeypatch, out=("/Users/alice/b.docx",))
    assert pick(r, {"kind": "file"}).body == {"paths": ["/Users/alice/b.docx"]}


def test_a_picker_that_fails_says_why_and_that_paths_can_be_pasted(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch, code=3, err="cannot open display\n")
    got = pick(routes(tmp_path), {"kind": "file"})
    assert (got.status, got.code) == (502, "picker_failed")
    assert "cannot open display" in got.body["error"] and "粘贴" in got.body["error"]


class Recorded:
    """subprocess.run as the dialog would answer: what it was asked, and the answer given."""

    def __init__(self, code=0, out="", err=""):
        self.code, self.out, self.err, self.argv = code, out, err, None

    def __call__(self, argv, **kw):
        self.argv = argv
        assert kw["timeout"] == picker.TIMEOUT_S and kw["stdin"] is subprocess.DEVNULL
        return subprocess.CompletedProcess(argv, self.code, self.out, self.err)


@pytest.fixture(autouse=True)
def _system_events_not_refused(monkeypatch):
    monkeypatch.setattr(picker, "_SE_REFUSED", False)


def mac(kind, rec):
    return picker.pick(kind, run=rec, platform="darwin", env={})


def test_on_macos_osascript_asks_for_several_files_or_folders_and_answers_their_posix_paths():
    rec = Recorded(out="/Users/alice/Downloads/需求.docx\n/Users/alice/Downloads/飞书导出/\n")
    assert mac("file", rec) == ["/Users/alice/Downloads/需求.docx", "/Users/alice/Downloads/飞书导出"]
    assert rec.argv[:2] == ["/usr/bin/osascript", "-e"] and len(rec.argv) == 3
    script = rec.argv[2]
    assert "choose file" in script and "multiple selections allowed" in script and "POSIX path" in script
    assert "choose folder" not in script
    mac("folder", rec)
    assert "choose folder" in rec.argv[2] and "multiple selections allowed" in rec.argv[2]


def test_on_macos_the_dialog_opens_in_system_events_not_in_osascript_itself():
    # osascript's own `activate` cost about 2.5 s per click on the user's Mac; System Events, once running, about 0.6 s
    rec = Recorded(out="/Users/alice/Downloads/需求.docx\n")
    for kind in picker.KINDS:
        mac(kind, rec)
        script = rec.argv[2]
        assert script.index('tell application "System Events"') < script.index("activate") < script.index("choose"), script


def test_on_macos_without_permission_for_system_events_the_plain_dialog_is_used(monkeypatch):
    monkeypatch.setattr(picker, "_SE_REFUSED", False)
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if len(calls) == 1:
            return subprocess.CompletedProcess(argv, 1, "", "execution error: Not authorized to send Apple events to System Events. (-1743)\n")
        return subprocess.CompletedProcess(argv, 0, "/Users/alice/Downloads/需求.docx\n", "")

    assert picker.pick("file", run=run, platform="darwin", env={}) == ["/Users/alice/Downloads/需求.docx"]
    assert len(calls) == 2 and "System Events" in calls[0][2] and "System Events" not in calls[1][2]


def test_on_macos_system_events_waits_as_long_as_the_dialog_may_stay_open():
    # AppleScript waits 120 s for another app by default, less than TIMEOUT_S
    rec = Recorded(out="")
    for kind in picker.KINDS:
        mac(kind, rec)
        assert "with timeout of %d seconds" % int(picker.TIMEOUT_S) in rec.argv[2], rec.argv[2]


def test_on_macos_an_apple_event_timeout_is_said_as_the_dialog_timing_out():
    with pytest.raises(AppError) as e:
        mac("file", Recorded(1, err="execution error: System Events got an error: AppleEvent timed out. (-1712)\n"))
    assert e.value.code == "picker_timeout" and e.value.status == 408


def test_on_macos_once_system_events_is_refused_later_clicks_go_straight_to_the_plain_dialog(monkeypatch):
    monkeypatch.setattr(picker, "_SE_REFUSED", False)
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if "System Events" in argv[2]:
            return subprocess.CompletedProcess(argv, 1, "", "Not authorized to send Apple events to System Events. (-1743)\n")
        return subprocess.CompletedProcess(argv, 0, "/Users/alice/a.md\n", "")

    picker.pick("file", run=run, platform="darwin", env={})
    picker.pick("file", run=run, platform="darwin", env={})
    assert ["System Events" in c[2] for c in calls] == [True, False, False]


def test_on_macos_cancel_is_no_change_and_any_other_error_is_said():
    assert mac("file", Recorded(1, err="0:120: execution error: User canceled. (-128)\n")) == []
    with pytest.raises(AppError) as e:
        mac("file", Recorded(1, err="0:120: execution error: No user interaction allowed. (-1713)\n"))
    assert e.value.code == "picker_failed" and e.value.status == 502 and "-1713" in str(e.value)


@pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists("/usr/bin/osacompile"), reason="macOS only")
def test_the_macos_scripts_compile(tmp_path):
    for kind in picker.KINDS:
        rec = Recorded(1, err="User canceled. (-128)")
        mac(kind, rec)
        out = subprocess.run(["/usr/bin/osacompile", "-e", rec.argv[2], "-o", str(tmp_path / ("%s.scpt" % kind))],
                             capture_output=True, text=True)
        assert out.returncode == 0, out.stderr


def linux(kind, rec, env, tools):
    return picker.pick(kind, run=rec, platform="linux", env=env, which=lambda name: tools.get(name))


def test_on_linux_zenity_then_kdialog_with_a_display():
    rec = Recorded(out="/home/alice/a.docx\n/home/alice/b.pdf\n")
    zenity = {"zenity": "/usr/bin/zenity", "kdialog": "/usr/bin/kdialog"}
    assert linux("file", rec, {"DISPLAY": ":0"}, zenity) == ["/home/alice/a.docx", "/home/alice/b.pdf"]
    assert rec.argv[0] == "/usr/bin/zenity" and "--file-selection" in rec.argv and "--multiple" in rec.argv
    assert "--directory" not in rec.argv
    linux("folder", rec, {"WAYLAND_DISPLAY": "wayland-0"}, zenity)
    assert rec.argv[0] == "/usr/bin/zenity" and "--directory" in rec.argv
    assert linux("file", Recorded(1), {"DISPLAY": ":0"}, zenity) == []          # zenity's cancel
    linux("file", rec, {"DISPLAY": ":0"}, {"kdialog": "/usr/bin/kdialog"})
    assert rec.argv[0] == "/usr/bin/kdialog" and "--getopenfilename" in rec.argv and "--multiple" in rec.argv
    linux("folder", rec, {"DISPLAY": ":0"}, {"kdialog": "/usr/bin/kdialog"})
    assert rec.argv[0] == "/usr/bin/kdialog" and "--getexistingdirectory" in rec.argv


def test_on_windows_uses_the_native_powershell_dialog():
    rec = Recorded(out="C:\\Users\\alice\\需求.docx\n")
    tools = {"powershell.exe": r"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"}
    picker.pick("file", run=rec, platform="win32", env={}, which=lambda name: tools.get(name))
    assert rec.argv[0] == tools["powershell.exe"]
    assert "-STA" in rec.argv and "OpenFileDialog" in rec.argv[-1] and "Multiselect" in rec.argv[-1]
    picker.pick("folder", run=rec, platform="win32", env={}, which=lambda name: tools.get(name))
    assert "FolderBrowserDialog" in rec.argv[-1]


def test_without_a_dialog_the_answer_says_to_paste_the_paths():
    for platform, env, tools in (("linux", {}, {"zenity": "/usr/bin/zenity"}),       # no display (a service, ssh)
                                 ("linux", {"DISPLAY": ":0"}, {}),                    # neither zenity nor kdialog
                                 ("win32", {}, {})):
        rec = Recorded()
        with pytest.raises(AppError) as e:
            picker.pick("file", run=rec, platform=platform, env=env, which=lambda name: tools.get(name))
        assert (e.value.code, e.value.status) == ("no_picker", 501) and "粘贴" in str(e.value)
        assert rec.argv is None
