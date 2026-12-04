"""An assistant that comments on every spike is one people mute.

The behaviour worth testing is restraint: silence on noise, speech only after a
problem persists, and a long quiet period afterwards. Every test here is more
about what is *not* said than what is.
"""

from __future__ import annotations

from ultron.watcher import Rule, Watcher, state_from_snapshot


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _watcher(**kwargs) -> tuple[Watcher, Clock]:
    clock = Clock()
    return Watcher(clock=clock, **kwargs), clock


def test_a_single_spike_says_nothing():
    watcher, _ = _watcher()
    assert watcher.observe({"memory_percent": 99}) == [], "one reading is a moment, not a problem"


def test_a_sustained_problem_is_reported_once():
    watcher, _ = _watcher()
    assert watcher.observe({"memory_percent": 93}) == []
    assert watcher.observe({"memory_percent": 94}) == []
    fired = watcher.observe({"memory_percent": 95})

    assert [o.rule for o in fired] == ["memory_pressure"]
    assert "95%" in fired[0].message
    assert fired[0].action, "an observation without an action is just worrying out loud"


def test_it_stays_quiet_until_the_cooldown_expires():
    watcher, clock = _watcher()
    for _ in range(3):
        watcher.observe({"memory_percent": 95})
    assert watcher.observe({"memory_percent": 96}) == [], "not again immediately"
    clock.now = 100
    assert watcher.observe({"memory_percent": 96}) == [], "cooldown has not passed yet"
    clock.now = 301
    assert [o.rule for o in watcher.observe({"memory_percent": 96})] == ["memory_pressure"]


def test_recovering_resets_the_streak():
    watcher, _ = _watcher()
    watcher.observe({"memory_percent": 93})
    watcher.observe({"memory_percent": 94})
    watcher.observe({"memory_percent": 40})  # recovered
    assert watcher.observe({"memory_percent": 95}) == [], "the count must start over"
    assert watcher.observe({"memory_percent": 95}) == []
    assert [o.rule for o in watcher.observe({"memory_percent": 95})] == ["memory_pressure"]


def test_a_disk_about_to_fill_is_urgent_and_rare():
    watcher, clock = _watcher()
    fired = []
    for _ in range(3):  # three confirmations, then it speaks on the third
        fired = watcher.observe({"disk_free_percent": 3})

    assert any(o.rule == "disk_pressure" for o in fired)
    urgent = [o for o in fired if o.rule == "disk_pressure"][0]
    assert urgent.severity == "urgent"
    # An hour of silence: a full disk cannot be fixed every five minutes anyway.
    clock.now = 1200
    watcher.rules[1].streak = 3
    assert not any(o.rule == "disk_pressure" for o in watcher.observe({"disk_free_percent": 3}))


def test_a_charging_battery_is_not_a_problem():
    watcher, _ = _watcher()
    state = {"battery_percent": 8, "battery_charging": True}
    for _ in range(5):
        assert watcher.observe(state) == []


def test_a_draining_battery_warns_once_then_stops():
    watcher, _ = _watcher()
    state = {"battery_percent": 9, "battery_charging": False}
    assert watcher.observe(state) == []
    fired = watcher.observe(state)

    assert [o.rule for o in fired] == ["battery_low"]
    assert fired[0].severity == "urgent"


def test_late_work_is_a_nudge_not_a_warning():
    watcher, _ = _watcher(late_hour=23)
    fired = watcher.observe({"hour": 1, "user_active": True})

    assert [o.rule for o in fired] == ["late_session"]
    assert fired[0].severity == "info"
    assert "?" in fired[0].message, "a suggestion, not an order"


def test_a_broken_rule_does_not_stop_the_others():
    def explode(state, watcher):
        raise RuntimeError("bug in a rule")

    from ultron.watcher import _disk_pressure

    watcher, _ = _watcher(
        rules=[
            Rule("broken", explode, confirmations=1),
            Rule("disk_pressure", _disk_pressure, confirmations=1),
        ]
    )
    fired = watcher.observe({"disk_free_percent": 2})

    assert [o.rule for o in fired] == ["disk_pressure"]


def test_status_explains_why_it_is_quiet():
    watcher, _ = _watcher()
    watcher.observe({"memory_percent": 93})

    status = watcher.status()

    assert status["thresholds"]["memory_percent"] == 88.0
    rule = next(r for r in status["rules"] if r["name"] == "memory_pressure")
    assert rule["streak"] == 1
    assert rule["last_spoke_ago_s"] is None, "never spoken must not read as 'just spoke'"


def test_snapshot_flattening_uses_the_numbers_we_collect():
    class Snapshot:
        def to_dict(self):
            return {
                "memory": {"percent": 91.5},
                "disks": [{"total": 1000, "free": 60}],
                "battery": {"percent": 15, "power_plugged": False},
            }

    state = state_from_snapshot(Snapshot())

    assert state["memory_percent"] == 91.5
    assert state["disk_free_percent"] == 6.0
    assert state["battery_percent"] == 15
    assert state["battery_charging"] is False
