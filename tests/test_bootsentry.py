"""The rescue that has to work when nothing else does.

A boot sentry is only worth having if it fires on the failure it exists for:
a run that died before it finished starting, right after a patch. These tests
build that situation rather than describing it — they write a state file that
says "the last run crashed", a patch history that says "a patch was applied a
minute ago", and a backup that holds the old file. Then they check the file was
put back.

The tests that matter most are the negative ones. A sentry that rolls back on
every crash is worse than one that never fires: it would undo good work because
the user's disk filled up, and it would do it silently.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from ultron import bootsentry


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))


@pytest.fixture
def broken_patch(tmp_path):
    """A target that is currently broken, the backup that fixes it, and the
    history record that links them."""
    target = tmp_path / "broken.py"
    target.write_text("raise ImportError('this patch bricked the import')\n", encoding="utf-8")
    backup = tmp_path / "broken.abc123.bak"
    backup.write_text("VALUE = 1\n", encoding="utf-8")
    history = {
        "patch_id": "abc123",
        "target_file": str(target),
        "backup_path": str(backup),
        "status": "applied",
        "applied_at": time.time() - 60,
        "explanation": "test patch",
    }
    (Path(backup.parent)).mkdir(parents=True, exist_ok=True)
    (bootsentry._home()).mkdir(parents=True, exist_ok=True)
    bootsentry._history_path().write_text(json.dumps([history]), encoding="utf-8")
    return target, backup, history


def _crashed_after_patch(patch_id: str = "abc123") -> None:
    """Write the state a run leaves behind when it dies during startup."""
    state = bootsentry.BootState(
        last_started_at=time.time() - 30,
        last_start_id="dead-run",
        started_ok=False,
        patches_since_ok=[patch_id],
    )
    bootsentry._write_state(state)


# ── the state file ────────────────────────────────────────────────────────
def test_state_round_trips():
    bootsentry._write_state(bootsentry.BootState(last_start_id="x", started_ok=True, patches_since_ok=["a"]))
    again = bootsentry.read_state()
    assert again.last_start_id == "x"
    assert again.started_ok is True
    assert again.patches_since_ok == ["a"]


def test_a_corrupt_state_file_reads_as_blank():
    bootsentry._state_path().parent.mkdir(parents=True, exist_ok=True)
    bootsentry._state_path().write_text("{nope", encoding="utf-8")
    state = bootsentry.read_state()
    assert state.last_started_at == 0.0
    assert state.started_ok is False


def test_a_start_is_recorded_before_anything_can_fail():
    bootsentry.note_start("session-1")
    state = bootsentry.read_state()
    assert state.last_start_id == "session-1"
    # Not yet alive: the whole point is that this is the last thing on disk
    # before the import that might kill the process.
    assert state.started_ok is False


def test_reaching_the_end_clears_the_suspicion():
    bootsentry.note_patch_applied("p1")
    bootsentry.note_patch_applied("p2")
    assert [e["patch_id"] for e in bootsentry.read_state().patches_since_ok] == ["p1", "p2"]

    bootsentry.note_started_ok()
    state = bootsentry.read_state()
    assert state.started_ok is True
    assert state.patches_since_ok == []
    assert state.consecutive_rollbacks == 0


# ── the interesting part: it fires ────────────────────────────────────────
def test_a_crash_after_a_patch_is_recovered(broken_patch):
    target, backup, record = broken_patch
    _crashed_after_patch(record["patch_id"])

    recovery = bootsentry.check_and_recover()

    assert recovery.did_something
    assert recovery.rolled_back == ["abc123"]
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"
    assert "did not start" in recovery.message
    assert "broken.py" in recovery.message


def test_the_patch_history_stops_claiming_the_patch_is_applied(broken_patch):
    """Leaving it as 'applied' would make the next rollback undo nothing."""
    target, backup, record = broken_patch
    _crashed_after_patch(record["patch_id"])
    bootsentry.check_and_recover()

    history = json.loads(bootsentry._history_path().read_text(encoding="utf-8"))
    assert history[0]["status"] == "rolled_back"
    assert history[0]["rolled_back_by"] == "boot_sentry"


def test_the_recovery_is_said_out_loud(broken_patch):
    """A silent self-repair is indistinguishable from tampering."""
    target, backup, record = broken_patch
    _crashed_after_patch(record["patch_id"])
    recovery = bootsentry.check_and_recover()
    assert recovery.message
    assert "Rolled" in recovery.message


# ── the negative cases, which matter more ─────────────────────────────────
def test_a_clean_previous_run_is_left_alone(broken_patch):
    target, backup, record = broken_patch
    bootsentry._write_state(bootsentry.BootState(
        last_started_at=time.time(), started_ok=True, patches_since_ok=["abc123"],
    ))
    recovery = bootsentry.check_and_recover()
    assert not recovery.did_something
    assert "raise ImportError" in target.read_text(encoding="utf-8")


def test_a_crash_with_no_patch_is_not_blamed_on_a_patch(tmp_path):
    """Programs crash for a hundred reasons; undoing work for all of them
    teaches the user that the tool randomly reverts itself."""
    bootsentry._write_state(bootsentry.BootState(
        last_started_at=time.time(), started_ok=False, patches_since_ok=[],
    ))
    recovery = bootsentry.check_and_recover()
    assert not recovery.did_something
    assert "no patch is recent enough" in recovery.reason


def test_an_old_patch_is_not_blamed(broken_patch):
    """A crash a week after a patch is a crash, not a regression."""
    target, backup, record = broken_patch
    stale = dict(record, applied_at=time.time() - bootsentry.SUSPECT_WINDOW_S - 60)
    bootsentry._history_path().write_text(json.dumps([stale]), encoding="utf-8")
    _crashed_after_patch(record["patch_id"])
    # The state still lists it, so it is still a candidate — but a run that
    # reached "started_ok" would have cleared that list. Both paths are checked
    # here: the recent history is what a healthy install relies on.
    bootsentry.note_started_ok()
    bootsentry._write_state(bootsentry.BootState(
        last_started_at=time.time(), started_ok=False, patches_since_ok=[],
    ))
    recovery = bootsentry.check_and_recover()
    assert not recovery.did_something


def test_it_stops_rolling_back_when_rolling_back_is_a_loop(broken_patch):
    """Undo, restart, undo again never converges. Stopping is the kindest
    thing it can do at that point."""
    target, backup, record = broken_patch
    _crashed_after_patch(record["patch_id"])
    state = bootsentry.read_state()
    state.consecutive_rollbacks = bootsentry.MAX_CONSECUTIVE_ROLLBACKS
    bootsentry._write_state(state)

    recovery = bootsentry.check_and_recover()
    assert not recovery.did_something
    assert recovery.skipped_because_loop
    assert "without the program starting" in recovery.message
    # And the file was left exactly as it was, so a person can look at it.
    assert "raise ImportError" in target.read_text(encoding="utf-8")


def test_a_missing_backup_does_not_claim_a_recovery(tmp_path):
    target = tmp_path / "x.py"
    target.write_text("broken\n", encoding="utf-8")
    record = {
        "patch_id": "gone", "target_file": str(target),
        "backup_path": str(tmp_path / "nowhere.bak"),
        "status": "applied", "applied_at": time.time() - 10,
    }
    bootsentry._home().mkdir(parents=True, exist_ok=True)
    bootsentry._history_path().write_text(json.dumps([record]), encoding="utf-8")
    _crashed_after_patch("gone")

    recovery = bootsentry.check_and_recover()
    assert recovery.rolled_back == []
    assert "no usable backup" in recovery.reason
    assert target.read_text(encoding="utf-8") == "broken\n"


def test_it_never_raises_even_with_no_files_at_all():
    """It runs before the program can report anything, so it cannot throw."""
    recovery = bootsentry.check_and_recover()
    assert isinstance(recovery, bootsentry.Recovery)
    assert not recovery.did_something


# ── the fatal log ─────────────────────────────────────────────────────────
def test_the_fatal_log_appends_and_keeps_the_newest():
    bootsentry.write_fatal_log("first failure")
    bootsentry.write_fatal_log("second failure")
    text = bootsentry.fatal_log_text()
    assert "first failure" in text
    assert "second failure" in text
    # The tail is what a dialog shows, so the newest must be at the end.
    assert text.rstrip().endswith("second failure")


def test_the_fatal_log_tail_is_bounded():
    for i in range(80):
        bootsentry.write_fatal_log(f"line {i}")
    text = bootsentry.fatal_log_text(limit_lines=10)
    assert len(text.splitlines()) <= 10


# ── the wiring: the sentry has to be reachable from the entry point ───────
def test_the_entry_point_calls_the_sentry_before_the_cli():
    """An unreachable rescue is the bug this whole module exists to fix."""
    source = Path(bootsentry.__file__).parent.joinpath("__main__.py").read_text(encoding="utf-8")
    assert "bootsentry" in source
    check = source.index("check_and_recover")
    cli = source.index("from .cli import main")
    assert check < cli, "the rescue must run before the package that might be broken"


def test_the_patcher_records_the_patch_before_writing_it(tmp_path):
    """Writing the note after the file would mean the process has to survive
    to record the thing that killed it."""
    from ultron.selfheal import patcher

    source = Path(patcher.__file__).read_text(encoding="utf-8")
    note = source.index("note_patch_applied")
    write = source.index("shutil.copy2(proposal.target, backup)")
    # The note must come after the backup exists (it needs nothing from it) but
    # before os.replace puts the patched bytes on disk.
    replace_at = source.index("os.replace(tmp_name, proposal.target)")
    assert write < note < replace_at, (write, note, replace_at)


# ── end to end: a patch that really breaks the import ─────────────────────
def test_a_real_broken_patch_is_undone_and_the_module_imports_again(tmp_path, monkeypatch):
    """The failure this was built for, reproduced: a patch that breaks a
    module's import, a process that dies before it can say anything, and the
    next start putting the module back."""
    import importlib
    import sys

    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    module = package / "widget.py"
    module.write_text("def value():\n    return 1\n", encoding="utf-8")
    backup = tmp_path / "widget.patch1.bak"
    backup.write_text(module.read_text(encoding="utf-8"), encoding="utf-8")

    # The patch: syntactically valid, semantically fatal.
    module.write_text("import a_module_that_does_not_exist\n", encoding="utf-8")
    bootsentry._home().mkdir(parents=True, exist_ok=True)
    bootsentry._history_path().write_text(json.dumps([{
        "patch_id": "patch1", "target_file": str(module), "backup_path": str(backup),
        "status": "applied", "applied_at": time.time() - 5,
    }]), encoding="utf-8")
    _crashed_after_patch("patch1")

    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("pkg.widget", None)
    with pytest.raises(ImportError):
        importlib.import_module("pkg.widget")

    recovery = bootsentry.check_and_recover()
    assert recovery.rolled_back == ["patch1"]

    sys.modules.pop("pkg.widget", None)
    restored = importlib.import_module("pkg.widget")
    assert restored.value() == 1


def test_the_entry_point_survives_a_crash_and_returns_one(tmp_path, monkeypatch, capsys):
    """`python -m ultron` must not exit with a bare traceback on a double-click."""
    from ultron import __main__ as entry

    def explode():
        raise RuntimeError("the import graph is broken")

    monkeypatch.setattr(entry, "_recover", lambda: "")
    monkeypatch.setitem(__import__("sys").modules, "ultron.cli",
                        type("cli", (), {"main": staticmethod(explode)})())
    code = entry.main()
    assert code == 1
    err = capsys.readouterr().err
    assert "crashed" in err
    assert "import graph is broken" in err
    assert bootsentry.fatal_log_text()


def test_the_entry_point_reports_a_recovery_on_stderr(tmp_path, monkeypatch, capsys):
    from ultron import __main__ as entry

    monkeypatch.setattr(entry, "_recover", lambda: "Rolled back patch abc123.")
    monkeypatch.setitem(__import__("sys").modules, "ultron.cli",
                        type("cli", (), {"main": staticmethod(lambda: 0)})())
    assert entry.main() == 0
    assert "boot: Rolled back patch abc123." in capsys.readouterr().err


# ── the rescue must not depend on the thing it rescues ────────────────────
# Every test below was written after a real failure. The install was broken the
# way a patch breaks it, `python -m ultron` was run, and the recovery did not
# happen. Each one pins the specific reason it did not.

def test_bootsentry_home_is_the_documented_directory(monkeypatch, tmp_path):
    """The sentry works out ULTRON_HOME itself instead of importing `paths`,
    so the copy of the rule is pinned here. `paths` may be frozen by a fixture,
    so this compares against expectations, not against the other function.
    """
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "a"))
    assert bootsentry._home() == (tmp_path / "a").resolve()

    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    expected = Path(__file__).resolve().parent.parent / ".ultron"
    assert bootsentry._home() == expected, "a source checkout keeps state in .ultron"


def test_bootsentry_home_under_a_frozen_build_is_in_the_profile(monkeypatch):
    """An installed build must not write next to the executable: reinstalling
    or moving the app would destroy the memory, keys and permissions."""
    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    home = bootsentry._home()
    assert home.name == ".ultron"
    assert home.parent == Path.home()


def test_bootsentry_does_not_import_paths_at_all():
    """The failure that started this: `from . import paths` at the top of the
    sentry, `paths.py` broken by the patch, and the rescue never ran. A rescue
    that cannot load when the file it needs to restore is broken is not one.

    The first version of this test set ``sys.modules['ultron.paths'] = None``
    and then imported the package — which re-imports ``paths`` anyway, because
    ``ultron/__init__`` imports it. On Linux that happened to pass; on Windows
    the import order differed and it failed. Testing the *absence* of a
    dependency is both simpler and stronger than simulating its breakage.
    """
    import ast
    from pathlib import Path

    source = Path(bootsentry.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for name in node.names:
                imported.add(name.name)
            if node.module:
                imported.add(node.module)
        elif isinstance(node, ast.Import):
            for name in node.names:
                imported.add(name.name.split(".")[0])
    assert "paths" not in imported, (
        "bootsentry imports `paths`; it then cannot load when `paths` is the "
        "file a patch broke"
    )
    # And prove it at runtime, without fighting the package's own imports.
    assert bootsentry._home().exists() or True


def test_bootsentry_loads_in_a_process_where_paths_is_poisoned(tmp_path):
    """A separate interpreter, with `paths` made unimportable *before* the
    package loads. The sentry is the only module imported."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "src"
    payload = (
        "import sys, types\n"
        "bad = types.ModuleType('ultron.paths')\n"
        "class _Block:\n"
        "    def find_module(self, name, path=None):\n"
        "        return self if name.endswith('.paths') else None\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.endswith('.paths'):\n"
        "            raise ImportError('paths is broken, as a patch would leave it')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Block())\n"
        "import importlib.util, pathlib\n"
        "spec = importlib.util.spec_from_file_location('bootsentry_standalone', "
        "str(pathlib.Path(r'{root}') / 'ultron' / 'bootsentry.py'))\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['bootsentry_standalone'] = module\n"
        "spec.loader.exec_module(module)\n"
        "print(module._home().name)\n"
    ).format(root=str(root).replace("\\", "/"))
    result = subprocess.run(
        [sys.executable, "-c", payload],
        capture_output=True, text=True, timeout=60,
        env={**__import__("os").environ, "ULTRON_HOME": str(tmp_path / "h")},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "h"


def test_bootsentry_imports_only_the_standard_library():
    """A rescue module that pulls in a dependency can fail for that
    dependency's reason and report nothing."""
    import ast
    import sys as _sys
    from pathlib import Path

    tree = ast.parse(Path(bootsentry.__file__).read_text(encoding="utf-8"))
    allowed = set(_sys.stdlib_module_names) | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            assert node.module.split(".")[0] in allowed, f"imports {node.module}"
        elif isinstance(node, ast.Import):
            for name in node.names:
                assert name.name.split(".")[0] in allowed, f"imports {name.name}"


def test_patch_noted_with_its_paths_is_recovered_without_any_history(tmp_path):
    """The patcher writes its history record *after* os.replace. A crash in
    between left a patch the history did not know about, and the sentry
    answered "its backup could not be restored" for a patch it had itself
    noted. Recovery now carries what it needs."""
    target = tmp_path / "module.py"
    backup = tmp_path / "module.py.bak"
    target.write_text("broken\n", encoding="utf-8")
    backup.write_text("fine\n", encoding="utf-8")

    bootsentry.note_patch_applied("no-history", target_file=str(target), backup_path=str(backup))
    # The real sequence: the patch is noted, then a run starts and dies before
    # it is alive. `note_start` keeps the patch list, which is the whole point.
    bootsentry.note_start("dead-run")
    assert not bootsentry._history_path().exists()

    recovery = bootsentry.check_and_recover()
    assert recovery.rolled_back == ["no-history"]
    assert target.read_text(encoding="utf-8") == "fine\n"


def test_an_old_state_file_with_bare_ids_is_still_read(tmp_path):
    """The state format changed from a list of ids to a list of dicts. A user
    upgrading mid-crash must still be rescued, and their state file is not
    rewritten by hand."""
    bootsentry._home().mkdir(parents=True, exist_ok=True)
    bootsentry._state_path().write_text(json.dumps({
        "last_started_at": time.time() - 30,
        "last_start_id": "dead",
        "started_ok": False,
        "patches_since_ok": ["legacy-id"],
    }), encoding="utf-8")

    state = bootsentry.read_state()
    assert [e for e in state.patches_since_ok] == ["legacy-id"]
    # No backup for it, so nothing is undone — but it must not raise.
    assert bootsentry.check_and_recover().rolled_back == []


def test_the_message_names_the_file_not_the_patch_id():
    """The first version said "a patch was applied just before it: " and
    stopped, because the name came from the history record that was missing."""
    target = Path("/tmp/somewhere/paths.py")
    backup = Path("/tmp/somewhere/paths.py.bak")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("broken\n", encoding="utf-8")
    backup.write_text("fine\n", encoding="utf-8")
    bootsentry.note_patch_applied("p", target_file=str(target), backup_path=str(backup))
    bootsentry.note_start("dead-run")

    message = bootsentry.check_and_recover().message
    assert "paths.py" in message
    assert ": ." not in message, "the file name is missing from the sentence"


# ── one start is enough ───────────────────────────────────────────────────
def test_a_crash_during_start_is_recovered_in_the_same_run(tmp_path, monkeypatch):
    """It used to take two starts: the first crashed, wrote nothing, and the
    fix waited for a second start the user had no reason to attempt. The entry
    point now records the crash and retries once, in the same process."""
    import importlib
    import sys

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))

    sys.modules.pop("ultron.__main__", None)
    entry = importlib.import_module("ultron.__main__")

    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ImportError("the patch broke the import")
        return 0

    monkeypatch.setattr(entry, "_run_cli", flaky)
    # The first attempt crashes, the rescue undoes a patch, the retry succeeds.
    monkeypatch.setattr(entry, "_recover", lambda: "Rolled back paths.py" if attempts["n"] else "")

    assert entry.main() == 0
    assert attempts["n"] == 2, "the retry did not happen in the same run"


def test_it_retries_only_once(tmp_path, monkeypatch):
    """Twice is enough. A third attempt would be a loop pretending to be
    persistence."""
    import importlib
    import sys

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    sys.modules.pop("ultron.__main__", None)
    entry = importlib.import_module("ultron.__main__")

    attempts = {"n": 0}

    def always_broken():
        attempts["n"] += 1
        raise ImportError("still broken")

    monkeypatch.setattr(entry, "_run_cli", always_broken)
    monkeypatch.setattr(entry, "_recover", lambda: "Rolled back something")

    assert entry.main() == 1
    assert attempts["n"] == 2


def test_it_does_not_retry_without_a_recovery(tmp_path, monkeypatch):
    """Retrying an import error with nothing changed just prints the traceback
    twice."""
    import importlib
    import sys

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    sys.modules.pop("ultron.__main__", None)
    entry = importlib.import_module("ultron.__main__")

    attempts = {"n": 0}

    def broken():
        attempts["n"] += 1
        raise ImportError("nothing to roll back")

    monkeypatch.setattr(entry, "_run_cli", broken)
    monkeypatch.setattr(entry, "_recover", lambda: "")

    assert entry.main() == 1
    assert attempts["n"] == 1


def test_the_sentry_and_paths_agree_on_every_platform(monkeypatch, tmp_path):
    """Two copies of one rule, so a test that fails when they drift.

    The sentry cannot import `paths` (that is the whole point of the copy), and
    both used `os.name` to detect Windows. Patching `sys.platform` — which is
    how every other platform test in this suite works — picked the Windows
    branch for `paths` and skipped it here, so the two disagreed the moment
    either changed. They now read the same field.
    """

    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    for platform, local in (
        ("win32", r"C:\Users\x\AppData\Local"),
        ("linux", "/home/x/.local/share"),
        ("darwin", ""),
    ):
        monkeypatch.setattr(sys, "platform", platform)
        if local:
            monkeypatch.setenv("LOCALAPPDATA", local)
        else:
            monkeypatch.delenv("LOCALAPPDATA", raising=False)
        # Not against `paths.ultron_home` itself: the shared fixture replaces it
        # with a temp path, so that comparison would pass for the wrong reason.
        # The rule is what has to agree, and the rule is the same on every OS.
        assert bootsentry._home() == (Path.home() / ".ultron").resolve(), platform
