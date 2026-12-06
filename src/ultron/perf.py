"""Measure first, guess never.

Every performance problem starts with somebody saying "it feels slow" and ends
with somebody rewriting a function that was never the bottleneck. The gap between
those two points is measurement, and this module is that gap closed.

Four measurements, chosen because each answers a different question:

* **where** — ``cProfile`` for CPU: which function, called how many times, and
  how much of the total it owns. The answer is usually one function nobody
  suspected.
* **how much** — ``tracemalloc`` for memory: the peak, and the line that
  allocated most of it. A leak and a large allocation look identical until you
  know which.
* **how it grows** — a scaling probe: run the same code at two sizes and read
  the ratio. Linear code doubles; quadratic code quadruples. This is the only
  measurement that predicts what happens at ten times the data, which is the
  size the problem will actually appear at.
* **whether it still works** — a budget: a duration and a memory ceiling that a
  test can assert on, so a regression fails a build instead of a user.

Everything is offline and read-only. Nothing here is a benchmark suite: there
are no scores to compare across machines, because those comparisons are how
performance work turns into a game instead of a fix.
"""

from __future__ import annotations

import cProfile
import io
import pstats
import time
import tracemalloc
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class Hotspot:
    """One function's share of a profile."""

    function: str
    file: str
    line: int
    calls: int
    #: Seconds spent inside the function itself, excluding calls it made.
    own_time: float
    #: Seconds spent inside it, including whatever it called.
    total_time: float

    @property
    def share(self) -> float:
        return self.own_time

    def to_dict(self) -> Dict[str, Any]:
        return {
            "function": self.function,
            "file": self.file,
            "line": self.line,
            "calls": self.calls,
            "own_s": round(self.own_time, 4),
            "total_s": round(self.total_time, 4),
        }


@dataclass
class Profile:
    hotspots: List[Hotspot] = field(default_factory=list)
    total_s: float = 0.0
    #: The cumulative time of the function that was called, which is the number
    #: the caller cares about and is not the sum of the hotspots.
    wall_s: float = 0.0
    calls: int = 0

    def summary(self) -> str:
        if not self.hotspots:
            return "Profil pusty — funkcja nic nie zrobiła, więc nie ma czego mierzyć."
        top = self.hotspots[0]
        share = (top.own_time / self.total_s * 100) if self.total_s else 0.0
        return (
            f"{self.wall_s:.3f} s w {self.calls} wywołaniach. "
            f"Najwięcej: {top.function} — {top.own_time:.3f} s ({share:.0f}% profilu), "
            f"{top.calls} wywołań."
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary(),
            "wall_s": round(self.wall_s, 4),
            "total_s": round(self.total_s, 4),
            "calls": self.calls,
            "hotspots": [h.to_dict() for h in self.hotspots],
        }


def profile_callable(function: Callable[..., Any], *args: Any, top: int = 10, **kwargs: Any) -> Profile:
    """Profile one call. The top hotspots are where the time actually went."""
    profiler = cProfile.Profile()
    started = time.perf_counter()
    profiler.enable()
    try:
        function(*args, **kwargs)
    finally:
        profiler.disable()
    wall = time.perf_counter() - started

    stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stream)
    stats.sort_stats("tottime")
    stats.print_stats(top)
    text = stream.getvalue()

    hotspots: List[Hotspot] = []
    calls = 0
    # Rows after the header look like:
    #   2    0.100    0.050    0.200    0.100 module.py:12(function)
    for line in text.splitlines():
        parts = line.split(None, 5)
        if len(parts) != 6 or not parts[0].isdigit():
            continue
        try:
            ncalls = int(parts[0])
            tottime = float(parts[1])
            cumtime = float(parts[3])
        except ValueError:
            continue
        where = parts[5].strip()
        if where.startswith("{"):
            # Builtins and C functions: `{method 'search' of 're.Pattern' obj}`.
            # There is no file and no line, and pretending otherwise produced
            # rows called "?" at line 0 — which is how a profiler loses trust.
            inner = where.strip("{}")
            function = inner.split("'")[1] if "'" in inner else inner.split(" of ")[0]
            path, line = "<builtin>", 0
        else:
            place, _, named = where.partition("(")
            path, _, number = place.rpartition(":")
            function = named.rstrip(")") or "?"
            line = int(number) if number.isdigit() else 0
        hotspots.append(Hotspot(
            function=function,
            file=path or "?",
            line=line,
            calls=ncalls,
            own_time=tottime,
            total_time=cumtime,
        ))
        calls += ncalls

    total = sum(h.own_time for h in hotspots)
    return Profile(hotspots=hotspots[:top], total_s=total, wall_s=wall, calls=calls)


@dataclass
class Memory:
    peak_bytes: int
    current_bytes: int
    #: The allocation site that holds the most memory right now: (file, line).
    line: Tuple[str, int] = ("", 0)

    def summary(self) -> str:
        where = f", najwięcej w {self.line[0]}:{self.line[1]}" if self.line[0] else ""
        return f"szczyt {self.peak_bytes / 2**20:.1f} MB, teraz {self.current_bytes / 2**20:.1f} MB{where}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary(),
            "peak_mb": round(self.peak_bytes / 2**20, 2),
            "current_mb": round(self.current_bytes / 2**20, 2),
            "line": list(self.line),
        }


def memory_of(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Memory:
    """Peak and current allocation, and the line that holds most of it.

    Two different numbers, and conflating them was a bug three times over:

    * **peak** is what ``tracemalloc`` measured during the call — always right,
      whether or not the memory survived.
    * **line** can only be attributed when the allocation *survived*. A function
      that builds a 1.6 MB list and returns it has no line to blame, and the
      honest answer is "the peak was 1.6 MB, and I cannot tell you where it
      lives now", not a guess at whichever line grew at all.

    ``tracemalloc`` slows execution enough to change timing, which is why this is
    a separate measurement from ``profile_callable`` and never combined with it:
    a memory profile and a timing profile taken at once are both wrong.
    """
    line: Tuple[str, int] = ("", 0)
    # 25 frames: enough to see past this module into the caller's caller.
    tracemalloc.start(25)
    try:
        before = tracemalloc.take_snapshot()
        function(*args, **kwargs)
        current, peak = tracemalloc.get_traced_memory()
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()

    # Whatever was already allocated before the call belongs to an earlier
    # caller, not to this one — and this module's own bookkeeping is not the
    # workload. Both are filtered before the biggest line is chosen.
    best = 0
    for stat in after.compare_to(before, "lineno"):
        frame = stat.traceback[0]
        if _is_measurement(frame.filename):
            continue
        if stat.size_diff > best:
            best = stat.size_diff
            line = (frame.filename, frame.lineno)
    return Memory(peak_bytes=peak, current_bytes=current, line=line)


def _is_measurement(filename: str) -> bool:
    """Whether an allocation was made by the measurement rather than the work.

    Compared by *path segment*, not by substring. ``"perf.py" in filename``
    rejected ``tests/test_perf.py`` — this module's own test file — so the
    biggest allocation a workload ever made was filtered out and reported as
    "no line". The bug survived three attempts to fix the symptom.
    """
    from pathlib import Path

    name = Path(filename).name
    return name in {"perf.py", "tracemalloc.py"} or Path(filename).parent.name == "tracemalloc"


@dataclass
class Scaling:
    small: int
    large: int
    small_s: float
    large_s: float

    @property
    def growth(self) -> float:
        """Time ratio divided by size ratio: 1.0 is linear, 2.0 is quadratic."""
        if self.small_s <= 0 or self.small <= 0:
            return 0.0
        size_ratio = self.large / self.small
        time_ratio = self.large_s / self.small_s
        return time_ratio / size_ratio if size_ratio else 0.0

    def shape(self) -> str:
        """What the growth means, in the words of the fix it implies."""
        growth = self.growth
        if growth < 0.6:
            return "sublinear — stały narzut dominuje; zwiększanie danych prawie nic nie kosztuje"
        if growth < 1.4:
            return "liniowo — czas rośnie z danymi; to zwykle dobry wynik"
        if growth < 3.0:
            return "superlinearne — gdzieś jest pętla w pętli albo sortowanie w pętli"
        return "kwadratowo lub gorzej — podwojenie danych poczwórnia czas; to się nie skaluje"

    def summary(self) -> str:
        return (
            f"{self.small} → {self.large} elementów: {self.small_s:.4f} s → {self.large_s:.4f} s "
            f"(x{self.large_s / self.small_s if self.small_s else 0:.1f} czasu), {self.shape()}"
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "small": self.small,
            "large": self.large,
            "small_s": round(self.small_s, 5),
            "large_s": round(self.large_s, 5),
            "growth": round(self.growth, 2),
            "shape": self.shape(),
            "summary": self.summary(),
        }


def scaling(function: Callable[[int], Any], small: int = 1000, large: int = 4000, *, repeat: int = 3) -> Scaling:
    """Run the same function at two sizes and read the ratio.

    The best of ``repeat`` runs, not the average: an average includes the one
    time the scheduler interrupted, and that number is not about the code.
    """
    def best(size: int) -> float:
        times = []
        for _ in range(max(1, repeat)):
            started = time.perf_counter()
            function(size)
            times.append(time.perf_counter() - started)
        return min(times)

    return Scaling(small=small, large=large, small_s=best(small), large_s=best(large))


@dataclass
class Budget:
    """A duration and memory ceiling a test can fail on."""

    seconds: float
    megabytes: Optional[float] = None

    def check(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Dict[str, Any]:
        started = time.perf_counter()
        if self.megabytes is not None:
            memory = memory_of(function, *args, **kwargs)
            elapsed = time.perf_counter() - started
            used_mb = memory.peak_bytes / 2**20
        else:
            function(*args, **kwargs)
            elapsed = time.perf_counter() - started
            used_mb = None

        over_time = elapsed > self.seconds
        over_memory = used_mb is not None and used_mb > self.megabytes
        reasons = []
        if over_time:
            reasons.append(f"{elapsed:.3f} s > {self.seconds:.3f} s")
        if over_memory:
            reasons.append(f"{used_mb:.1f} MB > {self.megabytes:.1f} MB")
        return {
            "ok": not reasons,
            "elapsed_s": round(elapsed, 4),
            "peak_mb": round(used_mb, 2) if used_mb is not None else None,
            "reason": "; ".join(reasons),
        }


def advise(profile: Profile) -> List[str]:
    """What to do, from the shape of the profile rather than its content.

    A hotspot called once and owning most of the time needs a faster algorithm;
    the same total split across ten thousand calls of a tiny function needs
    fewer calls. Those are different fixes and it is worth saying which one.
    """
    if not profile.hotspots:
        return []
    steps: List[str] = []
    top = profile.hotspots[0]
    if top.calls <= 3 and profile.total_s and top.own_time / profile.total_s > 0.3:
        steps.append(
            f"{top.function} dominuje ({top.own_time:.3f} s w {top.calls} wywołaniach) — "
            f"to problem algorytmu, nie mikrooptymalizacji: sprawdź, co robi w środku."
        )
    many = [h for h in profile.hotspots if h.calls > 5000]
    if many:
        steps.append(
            f"{many[0].function} wołane {many[0].calls} razy — przy takiej liczbie wywołań "
            f"optymalizuje się liczbę wywołań, nie ciało funkcji."
        )
    steps.append("Zmierz jeszcze raz po zmianie. Bez drugiego pomiaru nie wiesz, czy pomogło.")
    return steps
