"""Tests for the planner: a plan is data that must be validated before it runs.

A half-executed plan has already changed the world, so most of these are about
refusing bad plans *before* the first tool call, not about recovering after.
"""

from __future__ import annotations

import time

import pytest

from ultron import planner


# ── validation ─────────────────────────────────────────────────────────────


def test_a_step_needs_a_tool():
    with pytest.raises(planner.PlanError, match="brak nazwy narzędzia"):
        planner.parse_steps([{"id": "a"}])


def test_duplicate_ids_are_refused():
    with pytest.raises(planner.PlanError, match="powtarza się"):
        planner.parse_steps([{"id": "a", "tool": "t"}, {"id": "a", "tool": "t"}])


def test_a_forward_reference_is_refused():
    """Pointing at a later step is a typo or a cycle; neither can be executed."""
    with pytest.raises(planner.PlanError, match="nieistniejący albo późniejszy"):
        planner.parse_steps(
            [
                {"id": "a", "tool": "t", "depends_on": ["b"]},
                {"id": "b", "tool": "t"},
            ]
        )


def test_the_step_limit_is_enforced():
    steps = [{"id": f"s{i}", "tool": "t"} for i in range(planner.MAX_STEPS + 1)]
    with pytest.raises(planner.PlanError, match="limit"):
        planner.parse_steps(steps)


def test_an_empty_plan_is_refused():
    with pytest.raises(planner.PlanError):
        planner.parse_steps([])


def test_ids_may_not_contain_spaces():
    with pytest.raises(planner.PlanError, match="dozwolone"):
        planner.parse_steps([{"id": "step one", "tool": "t"}])


def test_parameters_is_accepted_as_a_synonym_for_args():
    steps = planner.parse_steps([{"id": "a", "tool": "t", "parameters": {"x": 1}}])
    assert steps[0].args == {"x": 1}


# ── placeholders ───────────────────────────────────────────────────────────


def test_a_whole_placeholder_becomes_the_actual_value_not_a_string():
    outcomes = {"a": planner.StepOutcome(id="a", tool="t", ok=True, result={"n": 3})}
    assert planner.resolve_args({"v": "$steps.a.result"}, outcomes) == {"v": {"n": 3}}


def test_placeholders_work_inside_a_string_tree():
    outcomes = {"a": planner.StepOutcome(id="a", tool="t", ok=True, result="42")}
    resolved = planner.resolve_args({"cmd": "echo $steps.a.result", "list": ["$steps.a.ok"]}, outcomes)
    # Inside a longer string it is text; standing alone it keeps its type, so a
    # boolean reaches the tool as a boolean rather than the string "True".
    assert resolved == {"cmd": "echo 42", "list": [True]}


def test_an_unknown_placeholder_is_left_visible():
    """A missing value must reach the tool as written, not as None."""
    assert planner.resolve_args("$steps.nope.result", {}) == "$steps.nope.result"


# ── execution ──────────────────────────────────────────────────────────────


def test_independent_steps_run_concurrently():
    started = time.monotonic()

    def run_tool(name, args):
        time.sleep(0.3)
        return name

    steps = planner.parse_steps(
        [{"id": "a", "tool": "one"}, {"id": "b", "tool": "two"}, {"id": "c", "tool": "three"}]
    )
    report = planner.execute("równolegle", steps, run_tool)
    elapsed = time.monotonic() - started

    assert report.complete
    # Serial would be 0.9s; three workers finish in about one step's time.
    assert elapsed < 0.75, f"biegło szeregowo: {elapsed:.2f}s"


def test_dependencies_run_in_order():
    seen = []

    def run_tool(name, args):
        seen.append((name, args.get("input")))
        return f"{name}-out"

    steps = planner.parse_steps(
        [
            {"id": "first", "tool": "scan"},
            {"id": "second", "tool": "archive", "depends_on": ["first"], "args": {"input": "$steps.first.result"}},
        ]
    )
    report = planner.execute("po kolei", steps, run_tool)

    assert report.complete
    assert seen == [("scan", None), ("archive", "scan-out")]
    assert report.by_id("second").result == "archive-out"


def test_a_failure_skips_only_its_own_descendants():
    def run_tool(name, args):
        if name == "boom":
            raise RuntimeError("nie wyszło")
        return "ok"

    steps = planner.parse_steps(
        [
            {"id": "bad", "tool": "boom"},
            {"id": "after_bad", "tool": "t", "depends_on": ["bad"]},
            {"id": "after_that", "tool": "t", "depends_on": ["after_bad"]},
            {"id": "unrelated", "tool": "t"},
        ]
    )
    report = planner.execute("częściowa awaria", steps, run_tool)

    assert report.by_id("bad").ok is False
    assert "RuntimeError" in report.by_id("bad").error
    assert report.by_id("after_bad").skipped_because.startswith("zależy od")
    assert report.by_id("after_that").skipped_because
    assert report.by_id("unrelated").ok is True, "gałąź obok nie może ucierpieć"
    assert report.failed == 1
    assert report.skipped == 2


def test_a_dict_with_an_error_key_counts_as_failure():
    steps = planner.parse_steps([{"id": "a", "tool": "t"}])
    report = planner.execute("x", steps, lambda n, a: {"error": "brak uprawnień"})
    assert report.by_id("a").ok is False
    assert report.by_id("a").error == "brak uprawnień"


def test_a_hanging_tool_times_out_without_hanging_the_plan():
    started = time.monotonic()

    def run_tool(name, args):
        time.sleep(5)
        return "never"

    steps = planner.parse_steps([{"id": "slow", "tool": "t"}])
    report = planner.execute("timeout", steps, run_tool, step_timeout_s=0.2)

    assert report.by_id("slow").ok is False
    assert "czas" in report.by_id("slow").error
    assert time.monotonic() - started < 2.0


def test_events_describe_every_transition():
    events = []
    steps = planner.parse_steps([{"id": "a", "tool": "t"}])
    planner.execute(
        "x", steps, lambda n, a: "ok", event=lambda kind, payload: events.append(kind)
    )
    assert events == ["step_start", "step_done"]


def test_a_broken_event_listener_cannot_fail_the_plan():
    def listener(kind, payload):
        raise RuntimeError("GUI rozłączone")

    steps = planner.parse_steps([{"id": "a", "tool": "t"}])
    report = planner.execute("x", steps, lambda n, a: "ok", event=listener)
    assert report.complete


def test_the_summary_is_readable_and_names_every_step():
    def run_tool(name, args):
        if name == "boom":
            raise RuntimeError("awaria")
        return {"done": True}

    steps = planner.parse_steps([{"id": "a", "tool": "t"}, {"id": "b", "tool": "boom"}])
    summary = planner.execute("raport", steps, run_tool).summary()

    assert "Cel: raport" in summary
    assert "✓ a" in summary
    assert "✗ b" in summary


def test_report_round_trips_to_json_safe_dict():
    import json

    steps = planner.parse_steps([{"id": "a", "tool": "t"}])
    report = planner.execute("x", steps, lambda n, a: {"value": object()})
    json.dumps(report.to_dict(), default=str)  # must not raise


# ── parsing the model's plan ───────────────────────────────────────────────


def test_a_plan_inside_a_code_fence_is_found():
    steps = planner.plan_from_json(
        'Oto plan:\n```json\n{"steps": [{"id": "a", "tool": "t"}]}\n```\nGotowe.'
    )
    assert [s.id for s in steps] == ["a"]


def test_prose_without_a_plan_is_refused():
    with pytest.raises(planner.PlanError, match="brak planu"):
        planner.plan_from_json("Nie umiem tego zaplanować.")


def test_broken_json_is_refused_with_the_reason():
    with pytest.raises(planner.PlanError):
        planner.plan_from_json('{"steps": [{"id": "a", "tool": "t"},]}')


def test_an_unclosed_object_is_refused():
    with pytest.raises(planner.PlanError, match="niedomknięty"):
        planner.plan_from_json('{"steps": [{"id": "a", "tool": "t"}')


# ── dependencies are derived, not trusted ──────────────────────────────────


def test_reading_a_previous_result_creates_the_dependency():
    """A model that forgets `depends_on` must not get both steps at once.

    Otherwise the placeholder resolves before its source exists and the step
    runs with the literal text "$steps.a.result" — succeeding at the wrong thing.
    """
    steps = planner.parse_steps(
        [
            {"id": "a", "tool": "t"},
            {"id": "b", "tool": "t", "args": {"v": "$steps.a.result"}},
        ]
    )
    assert steps[1].depends_on == ["a"]


def test_a_self_reference_is_refused():
    with pytest.raises(planner.PlanError, match="samego siebie"):
        planner.parse_steps([{"id": "a", "tool": "t", "args": {"v": "$steps.a.result"}}])


def test_a_reference_to_a_later_step_is_refused_by_the_data_flow():
    with pytest.raises(planner.PlanError, match="późniejszego"):
        planner.parse_steps(
            [
                {"id": "a", "tool": "t", "args": {"v": "$steps.b.result"}},
                {"id": "b", "tool": "t"},
            ]
        )


def test_a_reference_to_a_missing_step_is_refused():
    with pytest.raises(planner.PlanError, match="nieistniejącego"):
        planner.parse_steps([{"id": "a", "tool": "t", "args": {"v": "$steps.ghost.result"}}])
