"""Delegation is only worth having if it survives agents that fail.

The interesting cases are not three healthy subagents — they are a timeout, a
crash in the middle, and a model that sends a shape nobody asked for.
"""

from __future__ import annotations

import threading
import time

from ultron.subagents import (
    SubAgentRunner,
    SubTask,
    delegate,
    synthesize,
    tasks_from_payload,
)

GOOD = lambda system, brief: f"wynik dla: {brief}"  # noqa: E731


def test_tasks_run_concurrently_not_in_sequence():
    def slow(system, brief):
        time.sleep(0.3)
        return "gotowe"

    tasks = [SubTask(f"z{i}", f"zadanie {i}") for i in range(3)]
    started = time.monotonic()
    results = SubAgentRunner(slow, max_workers=3).run(tasks)
    elapsed = time.monotonic() - started

    assert all(r.ok for r in results)
    assert elapsed < 0.75, f"three 0.3s tasks took {elapsed:.2f}s — that is sequential"


def test_results_come_back_in_the_order_asked():
    def uneven(system, brief):
        time.sleep(0.2 if brief == "wolne" else 0.01)
        return brief

    tasks = [SubTask("pierwsze", "wolne"), SubTask("drugie", "szybkie")]
    results = SubAgentRunner(uneven, max_workers=2).run(tasks)

    assert [r.name for r in results] == ["pierwsze", "drugie"]


def test_one_failure_does_not_take_down_the_others():
    def flaky(system, brief):
        if "padnij" in brief:
            raise RuntimeError("model odrzucił żądanie")
        return "dobrze"

    tasks = [SubTask("dobry", "zrób coś"), SubTask("zły", "padnij"), SubTask("też dobry", "też")]
    results = SubAgentRunner(flaky, max_workers=3).run(tasks)

    assert [r.ok for r in results] == [True, False, True]
    assert "model odrzucił żądanie" in results[1].error
    assert results[0].answer == "dobrze"


def test_a_hung_subagent_becomes_a_named_timeout():
    release = threading.Event()

    def hang(system, brief):
        release.wait(10)
        return "za późno"

    started = time.monotonic()
    results = SubAgentRunner(hang, task_timeout_s=0.3).run([SubTask("zawieszony", "x")])
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 3
    assert results[0].ok is False
    assert "przekroczono czas" in results[0].error


def test_the_number_of_parallel_tasks_is_bounded():
    asked: list[str] = []

    def record(system, brief):
        asked.append(brief)
        return "ok"

    tasks = [SubTask(f"z{i}", f"zadanie {i}") for i in range(10)]
    results = SubAgentRunner(record).run(tasks)

    assert len(results) <= 4, "ten briefs must not become ten model calls"


def test_answers_are_truncated_so_one_agent_cannot_flood_the_merge():
    def verbose(system, brief):
        return "x" * 10_000

    results = SubAgentRunner(verbose).run([SubTask("gadatliwy", "x")])

    assert len(results[0].answer) < 3000
    assert results[0].answer.endswith("[…]")


def test_synthesis_names_failures_before_findings():
    from ultron.subagents import SubResult

    results = [
        SubResult("rynek", "research", ok=True, answer="ceny rosną"),
        SubResult("regulacje", "research", ok=False, error="przekroczono czas"),
    ]
    prompt = synthesize("oszacować koszt", results)

    assert prompt.index("NIE UDAŁY") < prompt.index("ceny rosną"), "the hole must come first"
    assert "przekroczono czas" in prompt
    assert "nie zgaduj" in prompt.lower()


def test_delegation_reports_partial_success_rather_than_raising():
    calls: list[str] = []

    def ask(system, prompt):
        calls.append(prompt)
        if "Główne zadanie" in prompt:  # the synthesis call
            return "Połączony wniosek."
        if "padnij" in prompt:
            raise RuntimeError("awaria")
        return "znalezisko"

    report = delegate(
        "sprawdź rynek",
        [SubTask("a", "zbierz dane"), SubTask("b", "padnij"), SubTask("c", "oceń")],
        ask,
    )
    data = report.to_dict()

    assert report.ok is True
    assert data["succeeded"] == 2 and data["failed"] == 1
    assert report.synthesis == "Połączony wniosek."
    assert len(calls) == 4, "three subagents plus one merge"


def test_a_failed_merge_still_returns_the_findings():
    def ask(system, prompt):
        if "Główne zadanie" in prompt:
            raise RuntimeError("synteza padła")
        return "znalezisko"

    report = delegate("cokolwiek", [SubTask("a", "x")], ask)

    assert report.results[0].ok is True
    assert report.synthesis == ""
    assert "synteza padła" in report.synthesis_error


def test_all_failures_do_not_get_synthesised():
    """Merging three failures gives the model a licence to invent the content."""

    def ask(system, prompt):
        raise RuntimeError("model niedostępny")

    report = delegate("cokolwiek", [SubTask("a", "x"), SubTask("b", "y")], ask)

    assert report.ok is False
    assert report.synthesis == ""
    assert "nie ma czego łączyć" in report.synthesis_error


def test_payload_shapes_models_actually_send():
    assert tasks_from_payload([{"name": "a", "brief": "zrób A"}])[0].brief == "zrób A"
    assert tasks_from_payload({"tasks": [{"task": "zrób B"}]})[0].brief == "zrób B"
    assert tasks_from_payload(["zrób C"])[0].brief == "zrób C"
    assert tasks_from_payload([{"brief": "x", "role": "critique"}])[0].role == "critique"
    assert tasks_from_payload([{"brief": "x", "role": "wymyślona"}])[0].role == "research"

    # Unusable input must yield nothing, not an exception in the tool loop.
    assert tasks_from_payload(None) == []
    assert tasks_from_payload({"nic": 1}) == []
    assert tasks_from_payload([{"bez": "treści"}]) == []


def test_an_empty_delegation_says_why():
    report = delegate("cokolwiek", [], GOOD)

    assert report.ok is False
    assert report.synthesis_error == "brak zadań do wykonania"


def test_a_time_budget_skips_the_merge_and_says_so():
    def slow(system, brief):
        time.sleep(0.35)
        return "znalezisko"

    report = delegate("cokolwiek", [SubTask("a", "x")], slow, timeout_s=0.1)

    assert report.results[0].ok is True
    assert report.synthesis == ""
    assert "przekroczono czas całości" in report.synthesis_error


def test_a_timed_out_subagent_does_not_keep_the_process_alive():
    """The pool must not outlive the answer.

    ThreadPoolExecutor joins its workers at interpreter exit, so an agent still
    blocked on a socket after we reported a timeout held the whole process open
    for its full duration — 30s for a 0.2s timeout. Measured, not assumed: this
    runs in a subprocess and fails if teardown waits for the hung worker.
    """
    import subprocess
    import sys

    script = """
import sys, threading, time
sys.path.insert(0, %r)
from ultron.subagents import SubAgentRunner, SubTask
release = threading.Event()
def hang(system, brief):
    release.wait(20)
    return "za późno"
t0 = time.monotonic()
SubAgentRunner(hang, task_timeout_s=0.2).run([SubTask("zawieszony", "x")])
print(f"{time.monotonic() - t0:.2f}")
""" % str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src")

    started = time.monotonic()
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=25)
    elapsed = time.monotonic() - started

    assert result.returncode == 0, result.stderr
    assert elapsed < 5, f"process took {elapsed:.1f}s to exit after a 0.2s timeout"
    assert float(result.stdout.strip()) < 2.0
