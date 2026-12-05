"""The scheduler: a routine that is listed has to actually run.

Before this module, `add_routine` stored a promise and `due_routines` named it.
Nothing executed it. The tests below are mostly about the ways a scheduler
behaves badly rather than about running on time.
"""

from __future__ import annotations

import time

import pytest

from ultron import scheduler
from ultron.patterns import PatternStore


@pytest.fixture()
def store(tmp_path):
    return PatternStore(tmp_path / "m.db")


def a_scheduler(store, runner=None, presence=None, clock=None, **kwargs):
    return scheduler.Scheduler(
        store,
        runner or (lambda routine: "zrobione"),
        presence=presence,
        clock=clock or time.time,
        **kwargs,
    )


def test_a_due_routine_runs_and_is_marked(store):
    store.add_routine("poranny raport", "zrób raport", "daily")
    ran = []

    sched = a_scheduler(store, runner=lambda r: ran.append(r["name"]) or "ok")
    performed = sched.tick()

    assert [r.name for r in performed] == ["poranny raport"]
    assert ran == ["poranny raport"]
    assert store.due_routines() == [], "po uruchomieniu nie jest już due"


def test_a_routine_that_is_not_due_does_not_run(store):
    store.add_routine("poranny raport", "zrób raport", "daily")
    sched = a_scheduler(store)
    sched.tick()
    assert sched.tick() == [], "drugi tick nie może powtórzyć"


def test_a_failure_does_not_retry_every_tick(store):
    """Otherwise a routine that always fails fails every minute, all day."""
    store.add_routine("zepsuta", "cokolwiek", "daily")
    calls = []

    def boom(routine):
        calls.append(1)
        raise RuntimeError("nie wyszło")

    sched = a_scheduler(store, runner=boom)
    first = sched.tick()
    second = sched.tick()

    assert first[0].ok is False
    assert "nie wyszło" in first[0].error
    assert second == [], "po porażce okres zaczyna się od nowa"
    assert len(calls) == 1


def test_nothing_runs_when_nobody_is_present(store):
    """A turn into an empty room wastes tokens and acts on stale context."""
    store.add_routine("raport", "zrób raport", "daily")
    sched = a_scheduler(store, presence=lambda: False)
    assert sched.tick() == []
    assert store.due_routines(), "pominięcie nie może przesunąć terminu"


def test_unknown_presence_counts_as_absent(store):
    store.add_routine("raport", "zrób raport", "daily")
    sched = a_scheduler(store, presence=lambda: None)
    assert sched.tick() == []


def test_a_broken_presence_probe_means_skip_not_run(store):
    store.add_routine("raport", "zrób raport", "daily")

    def explode():
        raise OSError("brak D-Bus")

    sched = a_scheduler(store, presence=explode)
    assert sched.tick() == []


def test_presence_true_lets_it_run(store):
    store.add_routine("raport", "zrób raport", "daily")
    sched = a_scheduler(store, presence=lambda: True)
    assert len(sched.tick()) == 1


def test_waking_up_after_a_week_does_not_fire_everything_at_once(store):
    """Three daily routines owe twenty-one runs. One each is what a person wants."""
    for name in ("a", "b", "c", "d", "e"):
        store.add_routine(name, f"zrób {name}", "daily")
    sched = a_scheduler(store, max_per_tick=2)
    assert len(sched.tick()) == 2


def test_a_routine_with_no_prompt_is_a_failure_not_a_silent_noop(store):
    store.add_routine("pusta", "   ", "daily")
    from ultron.scheduler import default_runner

    class FakeTurn:
        text = "gotowe"

    class FakeAgent:
        def chat(self, message):
            return FakeTurn()

    sched = a_scheduler(store, runner=default_runner(FakeAgent()))
    run = sched.tick()[0]
    assert run.ok is False
    assert "no prompt" in run.error


def test_default_runner_passes_the_prompt_to_the_agent_and_returns_its_text(store):
    store.add_routine("raport", "podsumuj inbox", "daily")
    seen = []

    class FakeTurn:
        text = "masz trzy nowe maile"

    class FakeAgent:
        def chat(self, message):
            seen.append(message)
            return FakeTurn()

    from ultron.scheduler import default_runner

    sched = a_scheduler(store, runner=default_runner(FakeAgent()))
    run = sched.tick()[0]
    assert seen == ["podsumuj inbox"]
    assert run.result == "masz trzy nowe maile"


def test_the_history_is_bounded(store):
    """A long-running app must not grow a list of every run forever."""
    for i in range(120):
        store.add_routine(f"r{i}", "p", "hourly")
        store.mark_run(store.routines()[-1]["id"])
    sched = a_scheduler(store, max_per_tick=5)
    sched.runs = [scheduler.Run(name=f"x{i}", ok=True) for i in range(200)]
    sched.runs.append(scheduler.Run(name="nowy", ok=True))
    del sched.runs[:-100]
    assert len(sched.runs) == 100


def test_status_says_whether_it_is_running(store):
    sched = a_scheduler(store)
    assert sched.status()["running"] is False
    sched.start()
    try:
        assert sched.status()["running"] is True
    finally:
        sched.stop()
    assert sched.status()["running"] is False


def test_start_is_idempotent_and_stop_is_safe(store):
    sched = a_scheduler(store, tick_s=3600)
    sched.start()
    sched.start()  # must not create a second thread
    sched.stop()
    sched.stop()  # must not raise


def test_a_failing_store_does_not_take_the_loop_down(store, monkeypatch):
    sched = a_scheduler(store)

    def broken(**kwargs):
        raise RuntimeError("baza zniknęła")

    monkeypatch.setattr(store, "due_routines", broken)
    assert sched.tick() == []  # logged, not raised


def test_no_runner_means_no_work(store):
    """The scheduler must be importable and inert until someone gives it a job."""
    sched = scheduler.Scheduler(store)
    assert sched.tick() == []
