"""Releasing memory, and the honesty rules around reporting it.

The interesting tests are not "does it trim" — that depends on the machine
running the test. They are about what the report *says*: an action that could
not run must not be described as one that found nothing to do, and a number
measured after nothing happened must not be attached to a result.
"""

from __future__ import annotations

from ultron import memory_release


# ── what the sentence says ────────────────────────────────────────────────
def test_a_real_release_reports_the_numbers():
    result = memory_release.Release(
        before_mb=1000, after_mb=1400, trimmed=12, method="EmptyWorkingSet",
    )
    text = result.describe()
    assert "400 MB released" in text
    assert "1000 → 1400 MB" in text
    assert "12 process(es) trimmed" in text


def test_a_release_that_could_not_run_does_not_claim_it_found_nothing():
    """The bug this test exists for: the first version said "this machine
    already had its working sets trimmed" when the truth was "permission
    denied". Those are different sentences and only one is true."""
    result = memory_release.Release(
        before_mb=3600, after_mb=3600, trimmed=0, method="drop_caches",
        detail="cannot read drop_caches: Permission denied",
    )
    text = result.describe()
    assert "nothing was released" in text
    assert "already had its working sets trimmed" not in text
    assert "Permission denied" in text


def test_a_release_that_ran_and_changed_nothing_says_so_differently():
    result = memory_release.Release(
        before_mb=2000, after_mb=2000, trimmed=5, method="EmptyWorkingSet",
    )
    text = result.describe()
    assert "no measurable change" in text
    assert "nothing was released" not in text


def test_memory_going_up_is_reported_as_going_up():
    """Measuring the wrong direction and calling it success is the easiest
    lie to write by accident."""
    result = memory_release.Release(before_mb=1000, after_mb=900, trimmed=3, method="purge")
    assert result.freed_mb == -100
    assert "went up by 100 MB" in result.describe()


def test_an_unsupported_platform_says_nothing_was_attempted():
    result = memory_release.Release(method="", detail="not implemented here")
    assert "not implemented here" in result.describe()


def test_to_dict_is_json_ready():
    import json

    payload = memory_release.Release(before_mb=1, after_mb=2, trimmed=1, method="x").to_dict()
    assert json.loads(json.dumps(payload))["freed_mb"] == 1


# ── the safety rules ──────────────────────────────────────────────────────
def test_release_is_bounded_by_process_permissions_not_by_force():
    """`SetProcessWorkingSetSize` on a process we cannot open must be skipped,
    not escalated. A memory tool that asks for admin to be thorough is a
    memory tool that can kill a database."""
    import inspect

    source = inspect.getsource(memory_release._release_windows)
    assert "PROCESS_SET_QUOTA" in source
    assert "OpenProcess" in source
    # No privilege escalation anywhere in the module.
    whole = inspect.getsource(memory_release)
    assert "AdjustTokenPrivileges" not in whole
    assert "runas" not in whole.lower()


def test_the_kernel_processes_are_never_touched():
    import inspect

    source = inspect.getsource(memory_release._release_windows)
    assert "pid <= 4" in source


def test_linux_does_not_write_drop_caches_without_root():
    """Writing to /proc/sys/vm/drop_caches as an unprivileged user raises
    OSError, which is fine — but the code must check first so the error it
    reports is the true one."""
    import inspect

    source = inspect.getsource(memory_release._release_linux)
    assert "geteuid" in source
    assert "needs root" in source


def test_release_never_raises_on_this_machine():
    """Whatever platform this runs on, the call has to return a result."""
    result = memory_release.release()
    assert isinstance(result, memory_release.Release)
    assert isinstance(result.describe(), str)


def test_it_measures_before_and_after():
    import inspect

    source = inspect.getsource(memory_release.release)
    assert source.index("_available_mb()") < source.index("_release_windows")
    assert source.rstrip().count("_available_mb()") >= 2, "the after-measurement is missing"


# ── the CLI ───────────────────────────────────────────────────────────────
def test_the_cli_reports_free_memory_without_changing_anything(capsys, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    called = []
    monkeypatch.setattr(memory_release, "release", lambda: called.append(1) or memory_release.Release())
    assert cli.cmd_memory(SimpleNamespace(release=False)) == 0
    assert called == [], "asking how much is free must not release any"
    assert "memory:" in capsys.readouterr().out


def test_the_cli_release_flag_actually_releases(capsys, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    called = []
    monkeypatch.setattr(
        memory_release, "release",
        lambda: called.append(1) or memory_release.Release(before_mb=1, after_mb=2, trimmed=1, method="x"),
    )
    assert cli.cmd_memory(SimpleNamespace(release=True)) == 0
    assert called
    assert "released" in capsys.readouterr().out


def test_the_memory_subcommand_parses():
    from ultron import cli

    parser = cli.build_parser()
    assert parser.parse_args(["memory"]).release is False
    assert parser.parse_args(["memory", "--release"]).release is True
    assert parser.parse_args(["memory"]).func is cli.cmd_memory
