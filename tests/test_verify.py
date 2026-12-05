"""Verification: the world, not the return value.

The cases that matter here are the ones that go wrong quietly — a probe that
cannot answer must say so rather than guess, and "verified" must never be the
default for something nobody checked.
"""

from __future__ import annotations

import socket

import pytest

from ultron import verify


# ── paths ──────────────────────────────────────────────────────────────────


def test_an_existing_file_is_confirmed_and_a_missing_one_is_not(tmp_path):
    target = tmp_path / "raport.txt"
    assert verify.path_exists(str(tmp_path)).passed is True
    assert verify.path_exists(str(target)).passed is False

    target.write_text("x", encoding="utf-8")
    assert verify.path_exists(str(target)).passed is True


def test_path_absent_is_the_inverse(tmp_path):
    target = tmp_path / "gone.txt"
    absent = verify.path_absent(str(target))
    assert absent.passed is True

    target.write_text("x", encoding="utf-8")
    assert verify.path_absent(str(target)).passed is False


def test_a_path_that_cannot_be_probed_is_neither_pass_nor_fail():
    """A broken path must not be rounded down to 'does not exist'."""
    check = verify.path_exists("\x00nonsens")
    assert check.passed is None
    assert "poprawna ścieżka" in check.detail


# ── ports ──────────────────────────────────────────────────────────────────


def test_an_open_port_is_detected():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert verify.port_listening(port).passed is True
    finally:
        server.close()


def test_a_closed_port_is_reported_as_closed():
    # Bind and immediately close: the port is almost certainly free afterwards.
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.close()

    check = verify.port_closed(port)
    assert check.passed is True
    assert "zamknięty" in check.detail


def test_port_closed_is_the_opposite_of_port_listening():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert verify.port_closed(port).passed is False
    finally:
        server.close()


# ── processes ──────────────────────────────────────────────────────────────


def test_our_own_process_is_running():
    import os

    assert verify.process_running(os.getpid()).passed is True


def test_a_pid_that_cannot_exist_is_gone():
    # PID 2^22 + 12345 is above any plausible real process and below the limit.
    assert verify.process_gone(4_000_000).passed is True


# ── composition ────────────────────────────────────────────────────────────


def test_all_checks_must_hold_by_default():
    checks = [
        verify.Check("a", True, "ok"),
        verify.Check("b", False, "nie ok"),
    ]
    verdict = verify.verify(checks)
    assert verdict.checked is True
    assert verdict.verified is False


def test_any_check_can_be_enough_when_asked():
    checks = [verify.Check("a", True, "ok"), verify.Check("b", False, "nie ok")]
    assert verify.verify(checks, require_all=False).verified is True


def test_checks_that_cannot_answer_are_ignored_not_counted_as_failure():
    """An unknown must not poison a verdict it had no evidence about."""
    verdict = verify.verify([verify.Check("a", True, "ok"), verify.Check("b", None, "nie wiem")])
    assert verdict.verified is True
    assert verdict.checked is True
    assert "nie wiem" in verdict.detail


def test_nothing_usable_means_unchecked_not_failed():
    verdict = verify.verify([verify.Check("a", None, "nie wiem")])
    assert verdict.checked is False
    assert verdict.verified is False
    assert verdict.unverified is True


def test_an_empty_list_of_checks_is_unchecked():
    assert verify.verify([]).checked is False


# ── action results ─────────────────────────────────────────────────────────


def test_a_result_without_a_condition_is_reported_unverified():
    """The honest answer, and the one that must not drift into 'fine'."""
    verdict = verify.verify_after("cokolwiek", {"ok": True})
    assert verdict.checked is False
    assert "nie podała warunku" in verdict.detail
    assert "nie sprawdzono" in verdict.line()


def test_a_non_dict_result_is_unverified():
    assert verify.verify_after("x", "ok").checked is False


def test_a_declared_condition_is_checked(tmp_path):
    target = tmp_path / "zrobione.txt"
    target.write_text("x", encoding="utf-8")

    verdict = verify.verify_after("zapisz", {"ok": True, "verify": {"path": str(target)}})
    assert verdict.checked is True
    assert verdict.verified is True
    assert "potwierdzone" in verdict.line()


def test_a_failed_condition_is_reported_as_not_confirmed(tmp_path):
    verdict = verify.verify_after(
        "zapisz", {"ok": True, "verify": {"path": str(tmp_path / "nigdy.txt")}}
    )
    assert verdict.checked is True
    assert verdict.verified is False
    assert "NIE potwierdzone" in verdict.line()


def test_an_unknown_condition_key_is_surfaced_not_ignored():
    verdict = verify.verify_after("x", {"verify": {"kolor": "zielony"}})
    assert verdict.checked is False
    assert "nieznany warunek" in verdict.detail


def test_a_condition_that_raises_does_not_take_the_caller_down():
    verdict = verify.verify_after("x", {"verify": {"port": "nie-liczba"}})
    assert verdict.checked is False


def test_probe_verifies_a_bare_spec(tmp_path):
    verdict = verify.probe({"path": str(tmp_path)})
    assert verdict.verified is True


# ── reporting ──────────────────────────────────────────────────────────────


def test_the_summary_counts_each_outcome():
    verdicts = [
        verify.Verification(checked=True, verified=True, detail="a"),
        verify.Verification(checked=True, verified=False, detail="b"),
        verify.Verification(checked=False, detail="c"),
    ]
    summary = verify.summarise(verdicts)
    assert "1 potwierdzonych" in summary
    assert "1 niepotwierdzonych" in summary
    assert "1 bez sprawdzenia" in summary


def test_an_empty_summary_says_so():
    assert verify.summarise([]) == "nic nie sprawdzono"


@pytest.mark.parametrize(
    "spec,expected",
    [
        ({"path": "/"}, True),
        ({"absent": "/nie/ma/takiego/czegoś"}, True),
    ],
)
def test_probe_round_trip(spec, expected):
    assert verify.probe(spec).verified is expected
