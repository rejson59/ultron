"""Routines that actually run.

``PatternStore`` has stored routines since it was written: ``add_routine``,
``due_routines``, ``mark_run``. The API listed what was due and the CLI showed
it. **Nothing ever ran one.** A scheduled thing that is listed and never executed
is worse than no scheduler: it looks like a feature from every angle except the
one that matters.

This is the missing half, and it is deliberately small. The three decisions that
matter in a scheduler are not about cron syntax:

1. **When nobody is there, do not run things.** A routine that fires at 09:00
   into an empty house produces a notification nobody reads and, worse, an agent
   turn that acts on stale context. Presence comes from :mod:`ultron.sensorium`,
   and "unknown" is treated as absent — the quiet failure.
2. **A failure is not a licence to retry every tick.** ``mark_run`` moves the
   last-run mark forward whatever the outcome, so a routine that always fails
   fails once per period, not once per minute.
3. **Catching up is capped.** If the machine was off for a week, three daily
   routines owe twenty-one runs. Firing them at once is a wall of windows; one
   run each, then back to schedule, is what a person wants.

Nothing here decides *what* a routine does — that is the agent's job, passed in
as a callable. This module decides only whether, now, once.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

#: How often to look. Minutely is finer than any schedule here and cheap.
TICK_S = 60.0

#: A routine is due if its period has elapsed; a little slack stops a routine
#: scheduled exactly on the hour from missing by a second and waiting another day.
SLACK_S = 30.0

#: Most routines to run in one tick, so waking a laptop does not launch a dozen
#: agent turns at once.
MAX_PER_TICK = 3


@dataclass
class Run:
    name: str
    ok: bool
    result: str = ""
    error: str = ""
    at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "result": self.result[:400],
            "error": self.error[:400],
            "at": self.at,
        }


class Scheduler:
    """Runs due routines on a timer, with presence and backoff for sense."""

    def __init__(
        self,
        store: Optional[Any] = None,
        runner: Optional[Callable[[Dict[str, Any]], str]] = None,
        *,
        presence: Optional[Callable[[], Optional[bool]]] = None,
        tick_s: float = TICK_S,
        max_per_tick: int = MAX_PER_TICK,
        clock: Callable[[], float] = time.time,
    ):
        self._store = store
        self._runner = runner
        self._presence = presence
        self._tick_s = max(1.0, float(tick_s))
        self._max_per_tick = max(1, int(max_per_tick))
        self._clock = clock
        self.runs: List[Run] = []
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._warned_no_presence = False

    # ── dependencies resolved lazily, so importing this costs nothing ──
    @property
    def store(self):
        if self._store is None:
            from .patterns import PatternStore

            self._store = PatternStore()
        return self._store

    # ── one pass, callable directly in tests ────────────────────────────
    def tick(self) -> List[Run]:
        """Run what is due now, and say what happened.

        Returns the runs performed, so a caller — or a test — can see the
        decision rather than infer it from side effects.
        """
        if self._runner is None:
            return []

        if not self._should_run_now():
            return []

        try:
            due = self.store.due_routines(now=self._clock())
        except Exception:
            logger.exception("could not read due routines")
            return []

        performed: List[Run] = []
        for routine in due[: self._max_per_tick]:
            performed.append(self._run_one(routine))
        return performed

    def _should_run_now(self) -> bool:
        """Whether this machine is in a state where a routine should fire.

        Unknown presence means no. An empty room is the common case, and running
        an agent turn into it wastes tokens and can act on yesterday's context.
        """
        if self._presence is None:
            if not self._warned_no_presence:
                logger.info(
                    "scheduler has no presence source; routines will run regardless. "
                    "Pass presence=sensorium probe to respect absence."
                )
                self._warned_no_presence = True
            return True
        try:
            present = self._presence()
        except Exception:
            logger.debug("presence probe failed; skipping routines", exc_info=True)
            return False
        return present is True

    def _run_one(self, routine: Dict[str, Any]) -> Run:
        name = str(routine.get("name", "?"))
        try:
            result = self._runner(routine)
            run = Run(name=name, ok=True, result=str(result or ""))
        except Exception as exc:
            run = Run(name=name, ok=False, error=f"{type(exc).__name__}: {exc}")
            logger.warning("routine %r failed: %s", name, exc)
        finally:
            # Whatever happened, the period restarts here. Otherwise a routine
            # that always raises is retried on every tick for the rest of the day.
            try:
                self.store.mark_run(routine["id"])
            except Exception:
                logger.debug("could not mark routine %r as run", name, exc_info=True)
        self.runs.append(run)
        del self.runs[:-100]
        return run

    # ── the loop ────────────────────────────────────────────────────────
    def start(self) -> None:
        """Begin ticking in a daemon thread. Idempotent."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ultron-scheduler", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self._tick_s):
            try:
                self.tick()
            except Exception:
                logger.exception("scheduler tick failed; continuing")

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "tick_s": self._tick_s,
            "recent": [r.to_dict() for r in self.runs[-10:]],
        }


def default_runner(agent: Any) -> Callable[[Dict[str, Any]], str]:
    """Turn a routine's prompt into an agent turn, and return what it said.

    Kept here rather than in the scheduler so the scheduler needs no agent and
    stays testable with a two-line fake.
    """

    def run(routine: Dict[str, Any]) -> str:
        prompt = str(routine.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("routine has no prompt")
        turn = agent.chat(prompt)
        return getattr(turn, "text", str(turn))

    return run
