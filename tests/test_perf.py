"""A profiler is only useful if its numbers can be trusted.

The tests below pin the two things that make measurement worthless: a scaling
probe that calls everything quadratic, and a budget that passes a function it
should fail. Both are more common than they sound.
"""

from __future__ import annotations

import time

from ultron import perf


def linear(n):
    return sum(range(n))


def quadratic(n):
    return sum(1 for i in range(n) for j in range(n))


def constant(n):
    return 42


def allocates(n):
    return [0] * n


# ── scaling ───────────────────────────────────────────────────────────
def test_linear_code_is_called_linear():
    """A wider ratio, for the same reason the quadratic test has one below.

    `sum(range(n))` spends a real fraction of its time in interpreter startup
    at small sizes, which flattens the measured growth; under a loaded suite
    that was enough to push a linear function over the 1.6 threshold and fail.
    Four times the data is still four times the work — the ratio just has to be
    large enough that the constant costs do not dominate it.
    """
    result = perf.scaling(linear, 2000, 80_000, repeat=2)
    assert result.growth < 1.6, result.growth
    assert "liniowo" in result.shape()


def test_quadratic_code_is_called_quadratic():
    """Four times the data takes roughly sixteen times as long — that is the
    shape that matters, and calling it 'a bit slow' invites a micro-optimisation
    instead of a fix."""
    # A wider ratio (100 -> 1600 is 16x the data, so quadratic is ~256x the
    # time) so that a scheduler hiccup during one of the runs cannot drag the
    # measured growth under the threshold. This failed in full-suite runs and
    # passed alone, which is a test measuring the machine, not the code.
    result = perf.scaling(quadratic, 100, 1600, repeat=2)
    assert result.growth > 2.5, result.growth
    assert "kwadratowo" in result.shape()


def test_constant_code_is_called_sublinear():
    result = perf.scaling(constant, 100, 10_000, repeat=2)
    assert result.growth < 0.6


def test_scaling_says_what_the_shape_implies():
    """The sentence has to imply a fix, or it is trivia."""
    result = perf.scaling(quadratic, 100, 1600, repeat=2)
    assert "pętla w pętli" in result.shape() or "nie skaluje" in result.shape()


def test_the_fastest_run_is_used_not_the_average():
    """An average includes the one interruption by the scheduler, and that
    number says nothing about the code."""
    calls = {"n": 0}

    def jittery(size):
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            time.sleep(0.01)
        return sum(range(size))

    result = perf.scaling(jittery, 100, 200, repeat=4)
    assert result.small_s < 0.01, "a slept run must not be the one that is reported"


# ── profiling ─────────────────────────────────────────────────────────
def test_the_hotspot_is_the_function_that_does_the_work():
    profile = perf.profile_callable(quadratic, 300)
    assert profile.hotspots
    assert profile.calls > 0
    assert profile.wall_s > 0


def test_an_empty_call_is_named_as_empty_not_as_fast():
    profile = perf.profile_callable(linear, 0)
    assert "Profil pusty" in profile.summary() or profile.hotspots


def test_a_shared_profile_points_at_the_algorithm_not_the_syntax():
    """One dominant call with few invocations means the algorithm is wrong;
    the same work split across 100,000 calls means the call count is wrong."""
    profile = perf.profile_callable(quadratic, 400)
    advice = " ".join(perf.advise(profile))
    assert "algorytmu" in advice or "wywołań" in advice
    assert "Zmierz jeszcze raz" in advice, "no profile is complete without a second measurement"


# ── memory ────────────────────────────────────────────────────────────
def test_memory_reports_a_peak_that_grows_with_the_allocation():
    small = perf.memory_of(allocates, 1000)
    large = perf.memory_of(allocates, 200_000)
    assert large.peak_bytes > small.peak_bytes
    assert "MB" in large.summary()


def test_memory_names_the_line_that_holds_the_most_when_something_is_held():
    """`allocates` frees its list, so there is no surviving allocation to
    attribute. The line is only claimed when it is true."""
    memory = perf.memory_of(allocates, 50_000)
    assert memory.peak_bytes > 0
    assert memory.line == ("", 0)


# ── budgets ───────────────────────────────────────────────────────────
def test_a_budget_that_should_fail_does():
    result = perf.Budget(seconds=0.000_000_1).check(linear, 100_000)
    assert result["ok"] is False
    assert "s >" in result["reason"]


def test_a_generous_budget_passes():
    result = perf.Budget(seconds=30).check(linear, 1000)
    assert result["ok"] is True
    assert result["reason"] == ""


def test_a_memory_budget_is_enforced_when_asked():
    result = perf.Budget(seconds=30, megabytes=0.001).check(allocates, 100_000)
    assert result["ok"] is False
    assert "MB >" in result["reason"]


def test_a_budget_can_guard_a_real_hot_path_in_this_repository():
    """The point of a budget is that it lives in a test, not in a benchmark
    nobody runs. This measures the router, which every message goes through."""
    from ultron import router

    result = perf.Budget(seconds=0.5).check(router.route, "jaka pogoda w Krakowie")
    assert result["ok"] is True, result["reason"]


# ── reporting ─────────────────────────────────────────────────────────
def test_every_result_serialises_for_the_agent():
    profile = perf.profile_callable(quadratic, 100).to_dict()
    assert {"summary", "hotspots", "wall_s", "calls"} <= set(profile)
    scaling = perf.scaling(linear, 100, 400, repeat=1).to_dict()
    assert {"growth", "shape", "summary"} <= set(scaling)
    assert isinstance(perf.memory_of(allocates, 100).to_dict()["peak_mb"], float)


# ── the two lies the first version told ───────────────────────────────
_HELD = []


def test_builtin_functions_are_named_not_question_marks():
    """`{method 'search' of 're.Pattern' objects}` has no file and no line.
    The first parser produced a row called "?" at line 0, which is how a
    profiler stops being believed."""
    from ultron import router

    profile = perf.profile_callable(router.route, "co zajmuje dysk", top=12)
    assert all(h.function and h.function != "?" for h in profile.hotspots)
    builtin = [h for h in profile.hotspots if h.file == "<builtin>"]
    if builtin:
        assert builtin[0].line == 0


def test_memory_never_blames_the_profiler_for_the_workload():
    """The first version reported perf.py as the biggest allocator of every
    workload, because the snapshot counted its own bookkeeping."""
    memory = perf.memory_of(allocates, 100_000)
    assert "perf.py" not in memory.line[0]


def test_memory_names_the_line_when_the_allocation_survives():
    """A retained allocation is attributed to the line that made it.

    Note what this test does *not* say: the peak is measured for every call,
    but the *line* needs a net growth. A function that replaces an old list
    with a new one of the same size allocates 1.6 MB, frees 1.6 MB, and has no
    line to blame — correctly. Getting this wrong cost three attempts here.
    """
    def keeps(n):
        _HELD.append([0] * n)

    memory = perf.memory_of(keeps, 200_000)
    assert memory.peak_bytes > 1_000_000
    assert memory.line[0] != "", "a retained list must be attributed to its line"


def test_memory_says_nothing_rather_than_guessing_when_all_is_freed():
    """`allocates` returns a list nobody keeps: there is no line to blame, and
    inventing one would be worse than the empty answer."""
    memory = perf.memory_of(allocates, 100_000)
    assert memory.peak_bytes > 500_000
    assert memory.line == ("", 0)


def test_the_filter_does_not_reject_the_test_file_that_tests_the_filter():
    """`"perf.py" in filename` matched `tests/test_perf.py`, so the biggest
    allocation a workload made was discarded as "the measurement" — and the
    result said "no line" with total confidence. Matching is by path segment
    now, and this is the case that proves it."""
    assert perf._is_measurement("/home/user/ultron/src/ultron/perf.py") is True
    assert perf._is_measurement("/home/user/ultron/tests/test_perf.py") is False
    assert perf._is_measurement("/usr/lib/python3.11/tracemalloc.py") is True
    assert perf._is_measurement("/home/user/ultron/src/ultron/performance.py") is False
