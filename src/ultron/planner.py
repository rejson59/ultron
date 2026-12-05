"""Plan first, then act: a dependency graph of tool calls, executed in order.

The agent loop in :mod:`ultron.agent` thinks one tool call at a time. That is
right for "turn the volume down" and wrong for "check which disks are full, then
archive the largest directory on each, then tell me what moved" — a task whose
middle step depends on what the first one found. Bounded by ``max_steps``, a
one-call-at-a-time loop spends its whole budget on the first branch and reports
a step limit as if it were a failure.

This module is the missing shape: a **plan** is a small DAG, each node names a
tool and arguments, and ``depends_on`` says what must finish first. Nodes whose
dependencies are met run concurrently; a failed node fails only its own
descendants, not its siblings.

What is deliberately different from Brahma's ``omni_planner``:

* Theirs recognises goals with regexes and maps them onto hard-coded subsystems,
  so it only plans what its author anticipated. Plans here are produced by the
  model, and this module only **validates and executes** them.
* Theirs executes in one thread. Independent branches here run together.
* A step's output is addressable — ``{"archive": {"out": "$steps.scan.result"}}``
  — so step three can use what step one found without the model re-typing it.

The plan is data. It can be printed, stored, reviewed, or refused, which a
sequence of side effects buried in a loop cannot.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

logger = logging.getLogger(__name__)

#: How deep a plan may go. A plan is a means to an end; if it needs more than a
#: dozen steps the model has lost the thread and a human should look.
MAX_STEPS = 12

#: How long one node may take before it is abandoned. Failing a node lets its
#: dependents fail cleanly instead of waiting on a socket.
DEFAULT_STEP_TIMEOUT_S = 120.0

_PLACEHOLDER = re.compile(r"\$steps\.([A-Za-z0-9_\-]+)\.(result|ok|error)")


class PlanError(ValueError):
    """The plan is malformed. Raised before anything is executed."""


@dataclass
class Step:
    """One node of the plan."""

    id: str
    tool: str
    args: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "tool": self.tool,
            "args": self.args,
            "depends_on": list(self.depends_on),
            "description": self.description,
        }


@dataclass
class StepOutcome:
    id: str
    tool: str
    ok: bool
    result: Any = None
    error: str = ""
    elapsed_s: float = 0.0
    skipped_because: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "tool": self.tool,
            "ok": self.ok,
            "result": self.result,
            "error": self.error,
            "elapsed_s": round(self.elapsed_s, 3),
            "skipped_because": self.skipped_because,
        }


@dataclass
class PlanReport:
    goal: str
    outcomes: List[StepOutcome]
    elapsed_s: float = 0.0

    @property
    def succeeded(self) -> int:
        return sum(1 for o in self.outcomes if o.ok)

    @property
    def failed(self) -> int:
        return sum(1 for o in self.outcomes if not o.ok and not o.skipped_because)

    @property
    def skipped(self) -> int:
        return sum(1 for o in self.outcomes if o.skipped_because)

    @property
    def complete(self) -> bool:
        return self.failed == 0 and self.skipped == 0

    def by_id(self, step_id: str) -> Optional[StepOutcome]:
        for outcome in self.outcomes:
            if outcome.id == step_id:
                return outcome
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal": self.goal,
            "ok": self.complete,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "skipped": self.skipped,
            "elapsed_s": round(self.elapsed_s, 3),
            "steps": [o.to_dict() for o in self.outcomes],
        }

    def summary(self) -> str:
        """A short account a person can read without the trace."""
        lines = [f"Cel: {self.goal}"]
        for outcome in self.outcomes:
            if outcome.skipped_because:
                mark, note = "–", f"pominięte ({outcome.skipped_because})"
            elif outcome.ok:
                mark, note = "✓", _short(outcome.result)
            else:
                mark, note = "✗", outcome.error or "błąd"
            lines.append(f"  {mark} {outcome.id} [{outcome.tool}] {note}")
        lines.append(
            f"{self.succeeded} ok, {self.failed} błędów, {self.skipped} pominiętych, "
            f"{self.elapsed_s:.1f}s"
        )
        return "\n".join(lines)


def _short(value: Any, limit: int = 120) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ── validation ─────────────────────────────────────────────────────────────


def parse_steps(payload: Any) -> List[Step]:
    """Turn what the model wrote into steps, or say exactly what is wrong.

    Every failure names the offending step and the reason. A plan that cannot be
    understood must be refused *before* any of it runs — a half-executed plan
    has already changed the world.
    """
    if isinstance(payload, dict):
        payload = payload.get("steps", payload.get("plan"))
    if not isinstance(payload, list) or not payload:
        raise PlanError("plan musi być niepustą listą kroków")

    steps: List[Step] = []
    seen: Set[str] = set()
    for index, raw in enumerate(payload):
        if not isinstance(raw, dict):
            raise PlanError(f"krok {index + 1}: musi być obiektem")
        step_id = str(raw.get("id") or f"step{index + 1}")
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", step_id):
            raise PlanError(f"krok {index + 1}: id {step_id!r} — dozwolone litery, cyfry, _ i -")
        if step_id in seen:
            raise PlanError(f"krok {step_id}: id powtarza się")
        tool = raw.get("tool") or raw.get("name")
        if not isinstance(tool, str) or not tool.strip():
            raise PlanError(f"krok {step_id}: brak nazwy narzędzia")
        args = raw.get("args") or raw.get("parameters") or {}
        if not isinstance(args, dict):
            raise PlanError(f"krok {step_id}: args musi być obiektem")
        depends = raw.get("depends_on") or []
        if not isinstance(depends, list):
            raise PlanError(f"krok {step_id}: depends_on musi być listą")
        depends = [str(d) for d in depends]
        missing = [d for d in depends if d not in seen]
        if missing:
            # Referencing a later step would be a forward edge, and a plan that
            # points forward is either a typo or a cycle. Both are refusals.
            raise PlanError(
                f"krok {step_id}: depends_on wskazuje na nieistniejący albo późniejszy krok: "
                + ", ".join(missing)
            )
        seen.add(step_id)
        steps.append(
            Step(
                id=step_id,
                tool=tool.strip(),
                args=dict(args),
                depends_on=depends,
                description=str(raw.get("description") or ""),
            )
        )

    if len(steps) > MAX_STEPS:
        raise PlanError(f"plan ma {len(steps)} kroków; limit to {MAX_STEPS}")
    return _infer_dependencies(steps)


def _infer_dependencies(steps: List[Step]) -> List[Step]:
    """A step that reads ``$steps.x.result`` depends on x, whether or not it said so.

    Without this, a model that forgets ``depends_on`` gets both steps started at
    once and the placeholder resolves against an outcome that does not exist yet
    — the step then runs with the literal text ``$steps.x.result`` and appears to
    succeed. The dependency is a fact about the data flow, so it is derived from
    the data flow rather than trusted to be restated.
    """
    positions = {step.id: index for index, step in enumerate(steps)}
    for index, step in enumerate(steps):
        blob = json.dumps(step.args, default=str)
        for match in _PLACEHOLDER.finditer(blob):
            source = match.group(1)
            if source == step.id:
                raise PlanError(f"krok {step.id}: odwołuje się do samego siebie")
            if source not in positions:
                raise PlanError(
                    f"krok {step.id}: odwołuje się do nieistniejącego kroku {source!r}"
                )
            if positions[source] > index:
                raise PlanError(
                    f"krok {step.id}: odwołuje się do późniejszego kroku {source!r}"
                )
            if source not in step.depends_on:
                step.depends_on.append(source)
    return steps


# ── placeholders ───────────────────────────────────────────────────────────


def resolve_args(args: Any, outcomes: Dict[str, StepOutcome]) -> Any:
    """Replace ``$steps.<id>.result`` with what that step actually produced.

    Nested structures are walked, so a placeholder can sit inside a list or a
    deeper object. An unknown id is left as written: a missing value is better
    seen by the tool than silently turned into ``None``.
    """
    if isinstance(args, str):
        whole = _PLACEHOLDER.fullmatch(args.strip())
        if whole:
            outcome = outcomes.get(whole.group(1))
            if outcome is None:
                return args
            return getattr(outcome, whole.group(2))
        return _PLACEHOLDER.sub(
            lambda m: _as_text(getattr(outcomes[m.group(1)], m.group(2)))
            if m.group(1) in outcomes
            else m.group(0),
            args,
        )
    if isinstance(args, dict):
        return {k: resolve_args(v, outcomes) for k, v in args.items()}
    if isinstance(args, list):
        return [resolve_args(v, outcomes) for v in args]
    return args


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


# ── execution ──────────────────────────────────────────────────────────────


def execute(
    goal: str,
    steps: Sequence[Step],
    run_tool: Callable[[str, Dict[str, Any]], Any],
    *,
    step_timeout_s: float = DEFAULT_STEP_TIMEOUT_S,
    max_workers: int = 4,
    event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> PlanReport:
    """Run the plan, respecting ``depends_on`` and failing only downstream.

    ``run_tool`` is whatever the caller already uses to dispatch a tool; this
    module does not know about skills, MCP, or permissions. That keeps it
    testable and keeps the policy — what a tool may do — in one place.

    A node fails when it raises, returns a dict with an ``error`` key, or
    exceeds ``step_timeout_s``. Its dependents are marked skipped with the name
    of the step that failed, which is the difference between "it did not work"
    and "you could not have known it would not work".
    """
    started = time.monotonic()
    outcomes: Dict[str, StepOutcome] = {}
    order: List[str] = [s.id for s in steps]
    by_id = {s.id: s for s in steps}

    def say(kind: str, **payload: Any) -> None:
        if event is not None:
            try:
                event(kind, payload)
            except Exception:  # a broken listener must not fail the plan
                logger.debug("plan event listener raised", exc_info=True)

    remaining = {s.id for s in steps}
    running: Dict[concurrent.futures.Future, str] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        while remaining or running:
            # Anything whose dependencies all succeeded may start now.
            ready = [
                sid
                for sid in remaining
                if all(d in outcomes for d in by_id[sid].depends_on)
                and not any(
                    not outcomes[d].ok for d in by_id[sid].depends_on
                )
            ]

            # Anything downstream of a failure is skipped, and so is everything
            # downstream of that, hence the loop rather than a single pass.
            changed = True
            while changed:
                changed = False
                for sid in list(remaining):
                    if sid in ready:
                        continue
                    step = by_id[sid]
                    blockers = [d for d in step.depends_on if d in outcomes and not outcomes[d].ok]
                    blockers += [d for d in step.depends_on if d in outcomes and outcomes[d].skipped_because]
                    if blockers:
                        outcomes[sid] = StepOutcome(
                            id=sid,
                            tool=step.tool,
                            ok=False,
                            skipped_because=f"zależy od nieudanego kroku {blockers[0]}",
                        )
                        remaining.discard(sid)
                        say("step_skipped", id=sid, because=blockers[0])
                        changed = True

            if not ready and not running:
                # Nothing runnable and nothing in flight: the rest depends on
                # steps that do not exist, which parse_steps already rejects —
                # so this is a defensive stop, not an expected path.
                for sid in list(remaining):
                    step = by_id[sid]
                    outcomes[sid] = StepOutcome(
                        id=sid, tool=step.tool, ok=False, error="nieosiągalny krok"
                    )
                    remaining.discard(sid)
                break

            for sid in ready:
                step = by_id[sid]
                remaining.discard(sid)
                args = resolve_args(step.args, outcomes)
                say("step_start", id=sid, tool=step.tool, args=args)
                future = pool.submit(_run_one, step, args, run_tool, step_timeout_s)
                running[future] = sid

            if not running:
                continue

            done, _pending = concurrent.futures.wait(
                list(running), return_when=concurrent.futures.FIRST_COMPLETED
            )
            for future in done:
                sid = running.pop(future)
                outcome = future.result()
                outcomes[sid] = outcome
                say(
                    "step_done" if outcome.ok else "step_failed",
                    id=sid,
                    tool=outcome.tool,
                    ok=outcome.ok,
                    error=outcome.error,
                    elapsed_s=round(outcome.elapsed_s, 3),
                )

    return PlanReport(
        goal=goal,
        outcomes=[outcomes[sid] for sid in order if sid in outcomes],
        elapsed_s=time.monotonic() - started,
    )


def _run_one(
    step: Step,
    args: Dict[str, Any],
    run_tool: Callable[[str, Dict[str, Any]], Any],
    timeout_s: float,
) -> StepOutcome:
    """Run one node, never raise. A plan is not allowed to take its caller down."""

    started = time.monotonic()
    box: Dict[str, Any] = {}

    def call() -> None:
        try:
            box["value"] = run_tool(step.tool, args)
        except BaseException as exc:  # noqa: BLE001 — reported, not swallowed
            box["error"] = f"{type(exc).__name__}: {exc}"

    worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = worker.submit(call)
        try:
            future.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError:
            return StepOutcome(
                id=step.id,
                tool=step.tool,
                ok=False,
                error=f"przekroczono czas ({timeout_s:g}s)",
                elapsed_s=time.monotonic() - started,
            )
    finally:
        # The worker thread is abandoned if it is still running: a stuck tool
        # cannot be waited for, and the caller has already been told.
        worker.shutdown(wait=False)

    elapsed = time.monotonic() - started
    if "error" in box:
        return StepOutcome(id=step.id, tool=step.tool, ok=False, error=str(box["error"]), elapsed_s=elapsed)

    value = box.get("value")
    if isinstance(value, dict) and value.get("error"):
        return StepOutcome(
            id=step.id, tool=step.tool, ok=False, error=str(value["error"]), elapsed_s=elapsed
        )
    return StepOutcome(id=step.id, tool=step.tool, ok=True, result=value, elapsed_s=elapsed)


def plan_from_json(text: str) -> List[Step]:
    """Read a plan out of whatever the model produced.

    Models wrap JSON in prose and fences. The first balanced object that parses
    wins; anything else is a refusal rather than a guess.
    """
    candidate = text.strip()
    start = candidate.find("{")
    if start == -1:
        raise PlanError("brak planu w odpowiedzi modelu")
    depth = 0
    for offset, char in enumerate(candidate[start:], start=start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(candidate[start : offset + 1])
                except json.JSONDecodeError as exc:
                    raise PlanError(f"plan nie jest poprawnym JSON-em: {exc}") from exc
                return parse_steps(parsed)
    raise PlanError("plan jest niedomknięty")
