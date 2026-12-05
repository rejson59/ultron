"""Consent: a decision the model does not author.

The bug this is modelled on: an action gated on a flag the *model* passes. The
model can pass it. These tests are therefore mostly about what happens when the
model tries.
"""

from __future__ import annotations


import pytest

from ultron import consent


@pytest.fixture()
def store(tmp_path):
    return consent.ConsentStore(tmp_path / "consent.db")


def a_request(**overrides):
    payload = {"tool": "ultron_heal", "args": {"traceback": "Traceback..."}, "reason": "patch"}
    payload.update(overrides)
    return consent.Request(**payload)


# ── the store ──────────────────────────────────────────────────────────────


def test_an_unknown_request_is_pending_not_allowed(store):
    """The one default that matters: silence is not yes."""
    assert store.decision(a_request()) is consent.Decision.PENDING
    assert store.allows(a_request()) is False


def test_a_grant_is_remembered(store):
    request = a_request()
    store.record(request, consent.Decision.GRANTED)
    assert store.decision(request) is consent.Decision.GRANTED


def test_a_denial_is_remembered_too(store):
    """A no is a decision; re-asking it every turn is nagging."""
    request = a_request()
    store.record(request, consent.Decision.DENIED)
    assert store.decision(request) is consent.Decision.DENIED


def test_the_same_tool_with_different_arguments_is_a_different_request(store):
    """Otherwise consenting to delete one file consents to deleting any."""
    store.record(a_request(args={"path": "/tmp/x"}), consent.Decision.GRANTED)
    assert store.decision(a_request(args={"path": "/tmp/y"})) is consent.Decision.PENDING


def test_argument_order_does_not_change_the_fingerprint(store):
    first = consent.Request(tool="t", args={"a": 1, "b": 2})
    second = consent.Request(tool="t", args={"b": 2, "a": 1})
    assert first.fingerprint == second.fingerprint


def test_a_grant_can_expire(store):
    request = a_request()
    store.record(request, consent.Decision.GRANTED, ttl_s=10, now=1000.0)
    assert store.decision(request, now=1005.0) is consent.Decision.GRANTED
    assert store.decision(request, now=1015.0) is consent.Decision.PENDING


def test_a_denial_never_expires(store):
    """A temporary no is not a no."""
    request = a_request()
    store.record(request, consent.Decision.DENIED, ttl_s=1, now=1000.0)
    assert store.decision(request, now=10_000.0) is consent.Decision.DENIED


def test_forget_returns_a_request_to_pending(store):
    request = a_request()
    store.record(request, consent.Decision.GRANTED)
    store.forget(request)
    assert store.decision(request) is consent.Decision.PENDING


def test_pending_lists_only_undecided_requests(store):
    yes, no, undecided = a_request(args={"n": 1}), a_request(args={"n": 2}), a_request(args={"n": 3})
    store.record(yes, consent.Decision.GRANTED)
    store.record(no, consent.Decision.DENIED)
    assert store.pending([yes, no, undecided]) == [undecided]


def test_history_records_what_was_decided(store):
    store.record(a_request(), consent.Decision.GRANTED)
    entries = store.history()
    assert entries[0]["decision"] == "granted"
    assert "ultron_heal" in entries[0]["description"]


def test_the_store_survives_a_restart(tmp_path):
    path = tmp_path / "consent.db"
    consent.ConsentStore(path).record(a_request(), consent.Decision.GRANTED)
    assert consent.ConsentStore(path).allows(a_request()) is True


# ── the gate ───────────────────────────────────────────────────────────────


def test_without_an_asker_an_unknown_request_stays_pending(store):
    """A missing UI must not become a silent grant."""
    assert consent.gate(a_request(), store) is consent.Decision.PENDING


def test_require_raises_and_carries_the_request(store):
    request = a_request()
    with pytest.raises(consent.ConsentRequired) as info:
        consent.require(request, store)
    assert info.value.request is request
    assert "ultron_heal" in str(info.value)


def test_an_asker_can_grant_and_it_is_remembered(store):
    asked = []

    def asker(request):
        asked.append(request)
        return consent.Decision.GRANTED

    request = a_request()
    assert consent.gate(request, store, asker=asker) is consent.Decision.GRANTED
    assert len(asked) == 1
    # Second time: no question, the answer is already known.
    assert consent.gate(request, store, asker=asker) is consent.Decision.GRANTED
    assert len(asked) == 1


def test_an_asker_can_refuse_and_it_sticks(store):
    def asker(request):
        return consent.Decision.DENIED

    request = a_request()
    assert consent.gate(request, store, asker=asker) is consent.Decision.DENIED
    with pytest.raises(consent.ConsentRequired):
        consent.require(request, store)  # no asker this time; the no is on file


def test_a_pending_answer_from_the_asker_is_not_saved_as_a_decision(store):
    """Closing a dialog is not consenting."""
    def asker(request):
        return consent.Decision.PENDING

    request = a_request()
    assert consent.gate(request, store, asker=asker) is consent.Decision.PENDING
    assert store.decision(request) is consent.Decision.PENDING


# ── autonomy is the user's setting, not the model's ────────────────────────


def test_auto_covers_low_risk_work_without_asking(store):
    request = consent.Request(tool="system_snapshot", args={}, risk="low")
    assert consent.gate(request, store, autonomy="auto") is consent.Decision.GRANTED


def test_auto_does_not_cover_the_tools_whose_errors_are_invisible(store):
    """Healing and forging change the code that is running. Always ask."""
    for tool in ("ultron_heal", "ultron_forge_skill"):
        request = consent.Request(tool=tool, args={}, risk="low")
        assert consent.gate(request, store, autonomy="auto") is consent.Decision.PENDING, tool


def test_auto_does_not_cover_medium_risk_work(store):
    request = consent.Request(tool="file_write", args={"path": "x"}, risk="medium")
    assert consent.gate(request, store, autonomy="auto") is consent.Decision.PENDING


def test_confirm_asks_even_for_low_risk(store):
    request = consent.Request(tool="snapshot", args={}, risk="low")
    assert consent.gate(request, store, autonomy="confirm") is consent.Decision.PENDING


def test_a_stored_decision_beats_the_autonomy_setting(store):
    """The user's explicit answer outranks a default."""
    request = consent.Request(tool="file_write", args={"path": "x"}, risk="medium")
    store.record(request, consent.Decision.GRANTED)
    assert consent.gate(request, store, autonomy="confirm") is consent.Decision.GRANTED


# ── risk ───────────────────────────────────────────────────────────────────


def test_a_writing_tool_is_never_low_risk():
    assert consent.risk_of("file_write", {"path": "x"}) == "medium"


def test_a_destructive_word_is_high_risk_wherever_it_appears():
    assert consent.risk_of("file_op", {"action": "delete", "path": "x"}) == "high"
    assert consent.risk_of("system", {"action": "kill", "pid": 4}) == "high"


def test_a_read_only_tool_is_low_risk():
    assert consent.risk_of("system_snapshot", {}) == "low"


def test_self_modification_is_high_risk_whatever_the_arguments_say():
    assert consent.risk_of("ultron_heal", {"dry_run": True}) == "high"
