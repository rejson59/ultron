"""Sensorium: presence, and the refusal to invent it.

The watcher's late-session rule has read `user_active` all along and nothing fed
it, so the rule could never fire. These tests cover the source — and, more
importantly, that an unknowable presence stays unknown instead of becoming a
cheerful True.
"""

from __future__ import annotations

import pytest

from ultron import sensorium


def test_an_unknown_idle_time_leaves_activity_unknown(monkeypatch):
    """The whole point: no answer is not the same as "yes"."""
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: None)
    status = sensorium.presence()
    assert status.active is None
    assert status.idle_s is None
    assert status.source == "unknown"


def test_recent_input_means_present(monkeypatch):
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: 3.0)
    assert sensorium.presence().active is True


def test_a_long_absence_means_away(monkeypatch):
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: 900.0)
    assert sensorium.presence().active is False


def test_the_threshold_is_the_boundary(monkeypatch):
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: 120.0)
    assert sensorium.presence().active is False, "dokładnie na progu to już nieobecność"
    assert sensorium.presence(idle_threshold_s=121.0).active is True


def test_enriched_state_supplies_the_keys_the_watcher_reads(monkeypatch):
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: 1.0)
    state = sensorium.enriched_state({"memory": {}})
    assert state["user_active"] is True
    assert isinstance(state["hour"], int)
    assert state["memory"] == {}, "istniejące dane muszą przeżyć"


def test_enriched_state_does_not_overwrite_a_known_answer(monkeypatch):
    """A caller that knows better must not be second-guessed by a probe."""
    monkeypatch.setattr(sensorium, "idle_seconds", lambda: None)
    state = sensorium.enriched_state({"user_active": True, "hour": 23})
    assert state["user_active"] is True
    assert state["hour"] == 23


def test_unknown_presence_keeps_the_late_session_rule_quiet():
    """None is "no evidence", so no nudge is sent — a decision, not an accident.

    The rule requires `user_active` to be true; an unknown cannot satisfy that,
    and inventing a true to make it fire would be worse than silence.
    """
    from ultron import watcher

    observer = watcher.Watcher(clock=lambda: 0.0)
    assert observer.observe({"hour": 23, "user_active": None}) == []
    assert observer.observe({"hour": 23, "user_active": False}) == []


def test_the_late_session_rule_now_fires_with_a_real_signal():
    """Before this module, `user_active` was never supplied, so it never fired."""
    from ultron import watcher

    observer = watcher.Watcher(clock=lambda: 0.0)
    state = sensorium.enriched_state({"hour": 23, "user_active": True})
    observations = observer.observe(state)
    assert any(o.rule == "late_session" for o in observations)


def test_presence_serialises_cleanly():
    import json

    status = sensorium.Presence(active=True, idle_s=1.5, hour=9)
    json.dumps(status.to_dict())  # must not raise
    assert status.as_state() == {"user_active": True, "hour": 9}


@pytest.mark.parametrize("platform", ["nt", "darwin", "linux"])
def test_the_probe_chosen_per_platform_never_raises(platform, monkeypatch):
    """Whichever probe runs, it must answer or say None — never throw at the caller."""

    monkeypatch.setattr(sensorium.os, "name", platform if platform == "nt" else "posix", raising=False)
    monkeypatch.setattr(sensorium.os.sys, "platform", platform, raising=False)
    assert sensorium.idle_seconds() is None or isinstance(sensorium.idle_seconds(), float)
