"""Reading a test run the way a person does: by cause, not by line count.

Every pattern in ``triage.CAUSES`` came from a real failure in this repository
or a real pasted traceback, and the tests below are the run shapes that parser
had to learn — including the one this project actually uses, `-q -q`, which
prints no summary line at all.
"""

from __future__ import annotations

import subprocess
import sys

from ultron import triage


BANNER_RUN = """
========================= test session starts ==========================
collected 4 items

tests/test_a.py .F..                                              [100%]

=================================== FAILURES ===================================
______________________________ test_fetch ______________________________________

    def test_fetch():
>       requests.get("https://api.example.com/v1")
E       requests.exceptions.ConnectionError: HTTPSConnectionPool

tests/test_a.py:4: ConnectionError
========================= short test summary info ==========================
FAILED tests/test_a.py::test_fetch - requests.exceptions.ConnectionError
========================= 1 failed, 3 passed in 0.42s =========================
"""


def test_the_loud_banner_is_read():
    result = triage.parse(BANNER_RUN, exit_code=1)
    assert result.passed == 3
    assert result.failed == 1
    assert result.total == 4


def test_the_quiet_progress_line_is_read_when_there_is_no_banner():
    """This repository runs `-q -q`: only glyphs and a percentage are printed."""
    quiet = "....F....                                                                [ 90%]\n"
    result = triage.parse(quiet, exit_code=1)
    assert (result.passed, result.failed, result.total) == (8, 1, 9)


def test_a_percentage_line_inside_a_traceback_does_not_inflate_the_count():
    """Source code contains every status glyph. Only progress lines count."""
    trap = (
        "def test_percent():\n"
        "    assert \"100%\" == \"100%\"\n"
        ".                                         [100%]\n"
    )
    result = triage.parse(trap, exit_code=0)
    assert result.total == 1


def test_each_failure_is_classified_from_its_own_block():
    """The first version classified every failure against the whole output, so
    one ConnectionError made every later AssertionError look like a network
    problem."""
    output = """
=================================== FAILURES ===================================
______________________________ test_network ____________________________________
E       ConnectionError: Connection refused
_____________________________ test_assertion ___________________________________
E       AssertionError: 2 + 2 is not 5
========================= short test summary info ==========================
FAILED tests/x.py::test_network - ConnectionError: Connection refused
FAILED tests/x.py::test_assertion - AssertionError: 2 + 2 is not 5
2 failed in 0.1s
"""
    result = triage.parse(output, exit_code=1)
    causes = {f.test: f.cause for f in result.failures}
    assert causes["test_network"] == "network"
    assert causes["test_assertion"] == "assertion"


def test_a_missing_permission_is_its_own_cause():
    cause, remedy = triage.classify("RuntimeError: files.write needs the permission")
    assert cause == "missing-permission"
    assert "grant" in remedy or "uprawnienia" in remedy


def test_a_gui_failure_is_named_as_a_display_problem():
    cause, _ = triage.classify("qt.qpa.plugin: could not connect to display :0")
    assert cause == "gui"


def test_network_wins_over_assertion_when_both_appear():
    """The assertion is the symptom; the socket is the cause. Fixing the
    assertion would hide it."""
    cause, remedy = triage.classify("ConnectionError: refused\nAssertionError: retries == 3")
    assert cause == "network"
    assert "sieci" in remedy


def test_an_unknown_failure_says_it_does_not_know():
    cause, remedy = triage.classify("something entirely new happened")
    assert cause == "unknown"
    assert "Nie rozpoznaję" in remedy


def test_failures_are_grouped_by_cause_not_by_file():
    output = """
=================================== FAILURES ===================================
______________________________ test_one ________________________________________
E       FileNotFoundError: [Errno 2] /tmp/a.json
_____________________________ test_two _________________________________________
E       FileNotFoundError: [Errno 2] /tmp/b.json
___________________________ test_three _________________________________________
E       TimeoutError: timed out
2 failed in 0.1s
"""
    result = triage.parse(output, exit_code=1)
    grouped = {cause: len(items) for cause, items in result.by_cause().items()}
    assert grouped["fixture-path"] == 2
    assert grouped["timeout"] == 1


def test_a_test_that_passed_on_rerun_is_flaky_not_fixed():
    """A test that changes its mind has a bug even when the second answer is
    the convenient one."""
    first = triage.parse("""
=================================== FAILURES ===================================
_____________________________ test_race ________________________________________
E       AssertionError: counter was 3
1 failed in 0.1s
""", exit_code=1)
    second = triage.parse("....                                                                 [100%]\n", exit_code=0)
    merged = triage.merge_first_and_second(first, second)
    assert merged.flaky == ["test_race"]
    assert merged.failed == 1, "a flaky run must not read as green"
    assert "pierwsz" in " ".join(triage.advise(merged)).lower() or "drugim" in " ".join(triage.advise(merged))


def test_an_empty_run_is_named_as_empty_not_as_success():
    result = triage.parse("", exit_code=5)
    assert result.total == 0
    assert "Pusty przebieg" in result.summary()


def test_a_clean_run_says_so_without_claiming_more():
    result = triage.parse("""
.....                                                                    [100%]
5 passed in 0.10s
""", exit_code=0)
    assert result.failures == []
    assert "Nic nie padło" in result.summary()


# ── against the real runner ───────────────────────────────────────────
def test_it_reads_a_real_pytest_run_with_this_projects_quiet_config():
    """The config in pyproject prints no summary line; this is the case that
    broke the first parser, so it is checked against the real runner rather
    than a captured string."""
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_triage.py", "-q", "--collect-only"],
        capture_output=True, text=True,
    )
    result = triage.parse(completed.stdout, completed.returncode)
    assert result.total > 0, "the parser must see the tests that were collected"


def test_the_triage_serialises_for_the_agent_and_the_cli():
    result = triage.parse(BANNER_RUN, exit_code=1)
    payload = result.to_dict()
    assert payload["total"] == 4
    assert payload["summary"]
    assert "network" in payload["causes"]
    assert payload["causes"]["network"][0]["detail"].startswith("requests.exceptions.ConnectionError")
