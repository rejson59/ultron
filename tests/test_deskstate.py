"""Snapshots of the desktop, and the rule that a restore is a decision.

The tests that matter here are about restraint: a snapshot must not record the
operating system's own processes, a restore must not launch anything until it
is told to, and a program that no longer exists must be skipped with a reason
rather than attempted and failed silently.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ultron import deskstate


@pytest.fixture
def installed(tmp_path):
    """A path shaped like an installation, not like a build directory.

    A binary under /tmp is deliberately not a user program — build output is
    gone by the time a snapshot is restored, so recording it would put a dead
    path in the file. Tests that want a real program need a path that looks
    like one, and the honest way to get that is to sit under a directory whose
    name says "installed" rather than to patch the classifier.
    """
    root = tmp_path / "opt" / "app"
    root.mkdir(parents=True)
    return root


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own ULTRON_HOME: these functions write to disk."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))
    yield


# ── what counts as "open" ─────────────────────────────────────────────────
def test_the_operating_system_is_not_a_workspace():
    for name in ("svchost.exe", "explorer.exe", "dwm.exe", "lsass.exe"):
        assert name in deskstate.IGNORE_PROCESSES


def test_a_shell_is_not_a_window_to_restore():
    """Reopening bash restores the program, not the work that was in it."""
    for name in ("bash", "zsh", "powershell.exe", "cmd.exe"):
        assert name in deskstate.IGNORE_PROCESSES


def test_only_installed_programs_are_recorded():
    assert deskstate._is_user_program(r"C:\Program Files\Notepad++\notepad++.exe")
    assert deskstate._is_user_program("/usr/bin/firefox")
    assert deskstate._is_user_program("/home/me/.local/bin/thing")
    # The system's own machinery is not.
    assert not deskstate._is_user_program(r"C:\Windows\System32\svchost.exe")
    assert not deskstate._is_user_program("/usr/libexec/something")
    assert not deskstate._is_user_program("")


def test_the_project_folder_comes_from_the_command_line(tmp_path):
    project = tmp_path / "myrepo"
    project.mkdir()
    cmdline = ["/usr/bin/code", "--new-window", str(project)]
    assert deskstate._project_from_cmdline(cmdline) == str(project)


def test_a_flag_is_not_mistaken_for_a_folder():
    assert deskstate._project_from_cmdline(["code", "--verbose", "-n"]) == ""


# ── snapshots ─────────────────────────────────────────────────────────────
def _fake_procs(monkeypatch, entries):
    """Make psutil report the processes a test wants to talk about."""
    class FakeProc:
        def __init__(self, info):
            self.info = info

        def name(self):
            return self.info["name"]

    class FakePsutil:
        @staticmethod
        def process_iter(_fields):
            return [FakeProc(e) for e in entries]

    monkeypatch.setitem(sys.modules, "psutil", FakePsutil)


def test_a_snapshot_records_user_programs_and_skips_the_rest(monkeypatch, installed):
    real = installed / "app.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 1, "name": "app.exe", "exe": str(real), "cmdline": [str(real)]},
        {"pid": 2, "name": "svchost.exe", "exe": "C:\\Windows\\System32\\svchost.exe", "cmdline": []},
    ])
    snap = deskstate.snapshot("work", read_tabs=False)
    assert [a.name for a in snap.apps] == ["app.exe"]
    assert snap.apps[0].title


def test_a_snapshot_survives_being_written_and_read(monkeypatch, installed):
    real = installed / "app.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 7, "name": "app.exe", "exe": str(real), "cmdline": [str(real)]},
    ])
    deskstate.snapshot("later", notes="a note", read_tabs=False)
    again = deskstate.load("later")
    assert again is not None
    assert again.notes == "a note"
    assert again.apps[0].exe == str(real)


def test_snapshots_are_listed_and_can_be_forgotten(monkeypatch):
    _fake_procs(monkeypatch, [])
    deskstate.snapshot("one", read_tabs=False)
    deskstate.snapshot("two", read_tabs=False)
    assert deskstate.stored() == ["one", "two"]
    assert deskstate.forget("one") is True
    assert deskstate.forget("one") is False
    assert deskstate.stored() == ["two"]


def test_a_corrupt_store_is_treated_as_empty(tmp_path, monkeypatch):
    """Losing the file must not crash the app; a snapshot is not the memory."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "deskstates.json").write_text("{not json", encoding="utf-8")
    assert deskstate.stored() == []


def test_loading_a_missing_name_returns_none():
    assert deskstate.load("never-saved") is None


def test_a_fuzzy_name_matches_the_way_a_person_types(monkeypatch):
    _fake_procs(monkeypatch, [])
    deskstate.snapshot("Monday morning", read_tabs=False)
    assert deskstate.load("monday") is not None


# ── the plan, and the ban on acting without being asked ───────────────────
def test_restoring_without_apply_launches_nothing(monkeypatch):
    """The whole design in one assertion: a plan is not an action."""
    launched = []
    monkeypatch.setattr(deskstate, "_launch", lambda cmd: launched.append(cmd) or True)
    _fake_procs(monkeypatch, [])
    deskstate.snapshot("quiet", read_tabs=False)
    plan, log = deskstate.restore("quiet")
    assert launched == []
    assert isinstance(plan, deskstate.Plan)
    assert log


def test_restoring_with_apply_starts_the_programs(monkeypatch, installed):
    launched = []
    monkeypatch.setattr(deskstate, "_launch", lambda cmd: launched.append(cmd) or True)
    real = installed / "editor.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 3, "name": "editor.exe", "exe": str(real), "cmdline": [str(real)]},
    ])
    deskstate.snapshot("go", read_tabs=False)
    plan, log = deskstate.restore("go", apply=True)
    assert launched == [[str(real)]]
    assert any("started" in line for line in log)


def test_a_program_that_no_longer_exists_is_skipped_with_a_reason(monkeypatch, installed):
    _fake_procs(monkeypatch, [
        {"pid": 4, "name": "gone.exe", "exe": str(installed / "gone.exe"), "cmdline": []},
    ])
    deskstate.snapshot("stale", read_tabs=False)
    plan = deskstate.plan("stale")
    assert plan is not None
    assert plan.runnable == []
    assert "no longer installed" in plan.describe()


def test_an_editor_action_carries_its_project(monkeypatch, installed, tmp_path):
    real = installed / "code"
    real.write_text("x")
    project = tmp_path / "repo"
    project.mkdir()
    _fake_procs(monkeypatch, [
        {"pid": 5, "name": "code", "exe": str(real), "cmdline": [str(real), str(project)]},
    ])
    deskstate.snapshot("dev", read_tabs=False)
    plan = deskstate.plan("dev")
    assert plan is not None
    editor = [a for a in plan.actions if a.kind == "editor"]
    assert editor and str(project) in editor[0].target
    assert deskstate._split_target(editor[0].target) == [str(real), str(project)]


def test_a_snapshot_without_tabs_says_so_rather_than_looking_empty(monkeypatch):
    _fake_procs(monkeypatch, [])
    snap = deskstate.snapshot("no-tabs", read_tabs=False)
    plan = deskstate.plan(snap.name)
    assert plan is not None
    skipped = [a for a in plan.actions if a.skipped]
    assert any("could not be read" in a.skip_reason for a in skipped)


def test_restoring_a_name_that_does_not_exist_says_so():
    plan, log = deskstate.restore("nothing", apply=True)
    assert plan.runnable == []
    assert any("no snapshot" in line for line in log)


# ── the tab reader ────────────────────────────────────────────────────────
def test_junk_urls_are_not_tabs():
    for url in ("chrome://newtab", "about:blank", "https://www.google.com/",
                "http://localhost:3000/", "https://newtab.msn.com/"):
        assert deskstate._JUNK_URL.search(url), url
    for url in ("https://github.com/rejson59/ultron/pull/38", "https://docs.python.org/3/"):
        assert not deskstate._JUNK_URL.search(url), url


def test_tabs_are_read_from_a_session_file_and_cleaned(monkeypatch, tmp_path):
    """Drive the parser, not the platform lookup.

    The first version of this test set HOME and patched Path.home, which works
    on Linux and on nothing else: the reader picks its base directory from
    LOCALAPPDATA on Windows. A test that only passes where it was written is
    not a test of the reader.
    """
    sessions = tmp_path / "Google" / "Chrome" / "Default" / "Sessions"
    sessions.mkdir(parents=True)
    (sessions / "Current Session").write_bytes(
        b"\x00\x00https://example.com/a\x00garbage\x00https://example.com/b\x00"
    )
    monkeypatch.setattr(deskstate, "_chrome_profile_dirs", lambda: [tmp_path])
    tabs = deskstate._read_chromium_tabs("chrome")
    assert "https://example.com/a" in tabs
    assert "https://example.com/b" in tabs
    assert all(t.startswith("http") for t in tabs)


def test_a_locked_session_file_is_read_from_a_copy(monkeypatch, tmp_path):
    """Chromium holds its session open while running — exactly when a snapshot
    is worth taking."""
    sessions = tmp_path / "Google" / "Chrome" / "Default" / "Sessions"
    sessions.mkdir(parents=True)
    (sessions / "Current Session").write_bytes(b"\x00https://locked.example/x\x00")
    real_copy = deskstate._copy_if_locked
    copied = []

    def spy(path):
        result = real_copy(path)
        copied.append(result)
        return result

    monkeypatch.setattr(deskstate, "_copy_if_locked", spy)
    monkeypatch.setattr(deskstate, "_chrome_profile_dirs", lambda: [tmp_path])
    tabs = deskstate._read_chromium_tabs("chrome")
    assert "https://locked.example/x" in tabs
    assert copied


def test_a_missing_session_file_returns_nothing_rather_than_raising(monkeypatch, tmp_path):
    monkeypatch.setattr(deskstate.Path, "home", classmethod(lambda cls: tmp_path / "nobody"))
    assert deskstate._read_chromium_tabs("chrome") == []


def test_browser_tabs_reports_whether_anything_was_readable(monkeypatch):
    monkeypatch.setattr(deskstate, "_read_chromium_tabs", lambda b: ["https://x.test"] if b == "chrome" else [])
    tabs, read = deskstate.browser_tabs()
    assert read is True
    assert list(tabs) == ["chrome"]

    monkeypatch.setattr(deskstate, "_read_chromium_tabs", lambda b: [])
    _, read = deskstate.browser_tabs()
    assert read is False


# ── formatting ────────────────────────────────────────────────────────────
def test_the_summary_is_readable_when_there_is_nothing(monkeypatch):
    _fake_procs(monkeypatch, [])
    assert "no desktop snapshots" in deskstate.summary()


def test_to_dict_is_json_round_trippable(monkeypatch, installed):
    real = installed / "a.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 9, "name": "a.exe", "exe": str(real), "cmdline": [str(real)]},
    ])
    snap = deskstate.snapshot("json", read_tabs=False)
    payload = json.loads(json.dumps(snap.to_dict()))
    assert deskstate.Snapshot.from_dict(payload).apps[0].exe == str(real)


# ── the CLI face ──────────────────────────────────────────────────────────
def test_the_cli_saves_lists_and_forgets(monkeypatch, installed, capsys):

    from ultron import cli

    real = installed / "app.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 11, "name": "app.exe", "exe": str(real), "cmdline": [str(real)]},
    ])
    assert cli.cmd_desk(SimpleNamespace(desk_action="save", name="cli", notes="", apply=False)) == 0
    assert "saved 'cli'" in capsys.readouterr().out

    assert cli.cmd_desk(SimpleNamespace(desk_action="list", name="cli", notes=None, apply=False)) == 0
    assert "cli" in capsys.readouterr().out

    assert cli.cmd_desk(SimpleNamespace(desk_action="forget", name="cli", notes=None, apply=False)) == 0
    assert cli.cmd_desk(SimpleNamespace(desk_action="forget", name="cli", notes=None, apply=False)) == 1


def test_the_cli_restore_without_apply_says_nothing_happened(monkeypatch, installed, capsys):
    """The printed sentence is the contract: a plan is not a restore."""

    from ultron import cli

    real = installed / "app.exe"
    real.write_text("x")
    _fake_procs(monkeypatch, [
        {"pid": 12, "name": "app.exe", "exe": str(real), "cmdline": [str(real)]},
    ])
    cli.cmd_desk(SimpleNamespace(desk_action="save", name="later", notes=None, apply=False))
    capsys.readouterr()
    assert cli.cmd_desk(SimpleNamespace(desk_action="restore", name="later", notes=None, apply=False)) == 0
    out = capsys.readouterr().out
    assert "would" in out
    assert "Add --apply" in out


def test_the_cli_restore_of_an_unknown_name_fails_loudly(capsys):

    from ultron import cli

    assert cli.cmd_desk(SimpleNamespace(desk_action="restore", name="ghost", notes=None, apply=False)) == 1
    assert "no snapshot" in capsys.readouterr().err


def test_the_desk_subcommand_parses_all_four_actions():
    from ultron import cli

    parser = cli.build_parser()
    for action in ("save", "restore", "list", "forget"):
        args = parser.parse_args(["desk", action, "work"])
        assert args.desk_action == action
        assert args.name == "work"
    assert parser.parse_args(["desk"]).desk_action == "list"
    assert parser.parse_args(["desk", "restore", "x", "--apply"]).apply is True


# ── the late-night nudge has to lead somewhere ────────────────────────────
def test_the_late_night_nudge_suggests_a_command_that_exists():
    """It used to say `ultron ask 'zapisz stan pracy'`, which is not a command
    the CLI has. A suggestion whose fix does not exist teaches the user to
    ignore suggestions."""
    from ultron import cli, watcher

    observation = watcher._long_session({"hour": 2, "user_active": True}, watcher.Watcher())
    assert observation is not None
    assert observation.command.startswith("ultron desk save")
    words = observation.command.split()
    parser = cli.build_parser()
    args = parser.parse_args(words[1:])
    assert args.desk_action == "save"
    assert args.name == "late-night"


def test_the_nudge_command_actually_saves(monkeypatch, capsys):
    from ultron import cli, watcher

    observation = watcher._long_session({"hour": 3, "user_active": True}, watcher.Watcher())
    assert observation is not None
    args = cli.build_parser().parse_args(observation.command.split()[1:])
    assert args.func(args) == 0
    assert "late-night" in capsys.readouterr().out


def test_every_watcher_observation_that_suggests_a_command_is_runnable():
    """Guards the whole file, not just the rule that was broken."""
    from ultron import cli, watcher

    parser = cli.build_parser()
    known = set(parser._subparsers._group_actions[0].choices)
    for rule in watcher.DEFAULT_RULES:
        assert rule.check is not None, rule.name
    source = Path(watcher.__file__).read_text(encoding="utf-8")
    import re as _re

    for command in _re.findall(r'command="([^"]+)"', source):
        first = command.split()[1] if command.startswith("ultron ") else command.split()[0]
        assert first in known, f"{command!r} starts with an unknown subcommand {first!r}"


# ── the Windows paths, exercised on every OS ──────────────────────────────
def test_launch_on_windows_asks_for_no_console_and_no_wait(monkeypatch):
    """On Windows a plain Popen flashes a console window over the user's work
    and holds a handle. Both flags are the difference between "opened my
    editor" and "a black box blinked and the app is stuck"."""
    import subprocess

    seen = {}

    def fake_popen(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return None

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(deskstate, "os", type("os", (), {"name": "nt"}))
    assert deskstate._launch(["C:\\Apps\\code.exe"]) is True
    assert "creationflags" in seen["kwargs"]
    # DETACHED_PROCESS is 0x00000008: the child must outlive the request.
    assert seen["kwargs"]["creationflags"] & 0x00000008


def test_launch_on_posix_detaches_into_its_own_session(monkeypatch):
    import subprocess

    seen = {}

    def fake_popen(command, **kwargs):
        seen["kwargs"] = kwargs
        return None

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(deskstate, "os", type("os", (), {"name": "posix"}))
    deskstate._launch(["/usr/bin/x"])
    assert seen["kwargs"]["start_new_session"] is True


def test_a_program_that_cannot_start_is_reported_not_raised(monkeypatch):
    import subprocess

    def boom(*a, **k):
        raise FileNotFoundError("no such program")

    monkeypatch.setattr(subprocess, "Popen", boom)
    assert deskstate._launch(["/nope/gone"]) is False


def test_windows_style_editor_targets_parse(monkeypatch, tmp_path):
    """`C:\\...\\Code.exe "D:\\repo"` has to come back as two arguments on
    Windows paths, which contain backslashes the regex must not eat."""
    assert deskstate._split_target(r'C:\Program Files\Code\Code.exe "D:\work\ultron"') == [
        r"C:\Program Files\Code\Code.exe", r"D:\work\ultron",
    ]
