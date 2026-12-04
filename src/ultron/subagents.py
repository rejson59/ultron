"""Splitting one question into several, and putting the answers back together.

Why this exists: a single context that researches three unrelated things does
them in sequence, and by the third it is mostly remembering the first two.
Delegation gives each part its own context and runs them at the same time.

The design constraints that actually matter:

* **A subagent is not a conversation.** It gets one brief, one narrow role, and
  one answer. It never sees the chat history — that is the point, not a
  limitation, because the history is what makes the main context expensive.
* **Partial success is the normal case.** If one of three agents fails, the
  answer is two findings and a named failure, not an exception and not a lie.
* **Bounded by construction.** Tasks are capped, answers are truncated, and
  failures are timeouts rather than hangs. An agent that runs forever is worse
  than one that returns less.

The runner takes an ``ask`` callable — ``(system_prompt, user_prompt) -> str`` —
so everything here is testable without a model, a key or a network.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import wait as futures_wait
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_TASKS = 4
MAX_ANSWER_CHARS = 2400  # per subagent, before it reaches the synthesizer

ROLE_PROMPTS: Dict[str, str] = {
    "research": (
        "You are a research subagent. You have one question and no conversation history. "
        "Answer with findings, not with a plan: what is true, what evidence supports it, "
        "and what you could not determine. If you cannot verify something, say so plainly "
        "rather than guessing. Keep it under 250 words."
    ),
    "compute": (
        "You are a computation subagent. You have one task. Carry it through to a concrete "
        "result — a number, a list, a file, a decision — rather than describing how it could "
        "be done. State the result first, then the reasoning that produced it. Under 250 words."
    ),
    "critique": (
        "You are a critique subagent. Your job is to find what is wrong with the proposal you "
        "are given: unstated assumptions, cases that break it, claims without evidence. Be "
        "specific and be brief. If it is sound, say which parts you checked and how. "
        "Under 250 words."
    ),
}

DEFAULT_ROLE = "research"


@dataclass
class SubTask:
    """One question handed to one agent with its own context."""

    name: str
    brief: str
    role: str = DEFAULT_ROLE

    def system_prompt(self) -> str:
        return ROLE_PROMPTS.get(self.role, ROLE_PROMPTS[DEFAULT_ROLE])


@dataclass
class SubResult:
    name: str
    role: str
    ok: bool
    answer: str = ""
    error: str = ""
    elapsed_s: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "ok": self.ok,
            "answer": self.answer,
            "error": self.error,
            "elapsed_s": round(self.elapsed_s, 2),
        }


def _truncate(text: str, limit: int = MAX_ANSWER_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + " […]"


class _DaemonPool:
    """A tiny thread pool whose workers do not keep the process alive.

    ``concurrent.futures.ThreadPoolExecutor`` joins its workers at interpreter
    exit even when they are abandoned. A subagent blocked on an HTTP read that
    has already been reported as a timeout would therefore delay shutdown for
    as long as the socket stays open — the exact failure this module exists to
    avoid, moved from the answer to the exit.

    The surface is deliberately small: ``submit`` returns a future, ``shutdown``
    stops accepting work. That is all the runner uses.
    """

    def __init__(self, workers: int):
        from concurrent.futures import Future
        from queue import SimpleQueue
        import threading

        self._Future = Future
        self._queue: "SimpleQueue" = SimpleQueue()
        self._lock = threading.Lock()
        self._closed = False
        self._workers = []
        for index in range(max(1, workers)):
            thread = threading.Thread(
                target=self._work, daemon=True, name=f"ultron-subagent-{index}"
            )
            thread.start()
            self._workers.append(thread)

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:  # sentinel: shutdown
                return
            fn, future = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn())
            except BaseException as exc:  # noqa: BLE001 - mirrored to the future
                future.set_exception(exc)

    def submit(self, fn):
        future = self._Future()
        with self._lock:
            if self._closed:
                raise RuntimeError("pool is shut down")
            self._queue.put((fn, future))
        return future

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        for _ in self._workers:
            self._queue.put(None)
        if wait:
            for thread in self._workers:
                thread.join(timeout=1.0)


class SubAgentRunner:
    """Runs briefs concurrently and returns what survived."""

    def __init__(
        self,
        ask: Callable[[str, str], str],
        *,
        max_workers: int = 3,
        task_timeout_s: float = 120.0,
        max_tasks: int = MAX_TASKS,
    ):
        self._ask = ask
        self.max_workers = max(1, min(max_workers, MAX_TASKS))
        self.task_timeout_s = task_timeout_s
        self.max_tasks = max_tasks

    def _one(self, task: SubTask) -> SubResult:
        started = time.monotonic()
        try:
            answer = self._ask(task.system_prompt(), task.brief)
            if answer is None:
                raise ValueError("subagent returned nothing")
            return SubResult(
                name=task.name,
                role=task.role,
                ok=True,
                answer=_truncate(str(answer)),
                elapsed_s=time.monotonic() - started,
            )
        except Exception as exc:  # one failure must not take the others down
            logger.debug("subagent %s failed", task.name, exc_info=True)
            return SubResult(
                name=task.name,
                role=task.role,
                ok=False,
                error=str(exc) or exc.__class__.__name__,
                elapsed_s=time.monotonic() - started,
            )

    def run(self, tasks: List[SubTask]) -> List[SubResult]:
        """All tasks at once, in the order given, whether or not they succeeded."""
        accepted = tasks[: self.max_tasks]
        dropped = len(tasks) - len(accepted)
        if dropped:
            logger.info("subagents: dropped %d tasks beyond the cap", dropped)
        if not accepted:
            return []

        results: Dict[str, SubResult] = {}
        # A deliberately hand-rolled pool instead of ThreadPoolExecutor.
        # ThreadPoolExecutor threads are non-daemon and joined at interpreter
        # exit, so a subagent stuck on a socket after we already reported a
        # timeout keeps the process alive for its full duration — measured at
        # 30s for a 0.2s timeout. Daemon threads let the caller leave.
        pool = _DaemonPool(min(self.max_workers, len(accepted)))
        try:
            futures = {pool.submit(lambda t=task: self._one(t)): task for task in accepted}
            pending = set(futures)

            # One shared deadline for the whole batch: a batch that takes five
            # minutes has already failed, whatever the individual timings say.
            deadline = time.monotonic() + self.task_timeout_s
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                done, pending = futures_wait(pending, timeout=remaining)
                for future in done:
                    task = futures[future]
                    results[task.name] = future.result()  # _one never raises

            for future in pending:
                task = futures[future]
                results[task.name] = SubResult(
                    name=task.name,
                    role=task.role,
                    ok=False,
                    error=f"przekroczono czas ({self.task_timeout_s:g}s)",
                )
        finally:
            # Do not wait for hung workers: the caller has already been told
            # they timed out.
            pool.shutdown(wait=False)

        return [results[task.name] for task in accepted if task.name in results]


def synthesize(goal: str, results: List[SubResult]) -> str:
    """One prompt that puts the pieces back together, naming what is missing.

    The failed branches are stated first, so the merging model cannot quietly
    write around a hole and present a confident answer to a partial search.
    """
    lines = [f"Główne zadanie: {goal}", ""]
    failed = [r for r in results if not r.ok]
    if failed:
        lines.append("CZĘŚCI, KTÓRE SIĘ NIE UDAŁY (nie zgaduj ich treści):")
        for result in failed:
            lines.append(f"- {result.name}: {result.error}")
        lines.append("")

    for result in results:
        if not result.ok:
            continue
        lines.append(f"### {result.name} ({result.role})")
        lines.append(result.answer or "(brak treści)")
        lines.append("")

    lines.append(
        "Złóż te części w jedną odpowiedź dla użytkownika. Nie powtarzaj ich po kolei — "
        "rozstrzygnij, co wynika z całości. Jeśli któraś część się nie udała, powiedz to "
        "wprost zamiast wypełniać lukę domysłem."
    )
    return "\n".join(lines)


SYNTHESIS_SYSTEM = (
    "You are Ultron, merging reports from subagents into one answer. "
    "You did not do the work yourself; report what they found, resolve contradictions, "
    "and name anything that failed. Reply in the user's language."
)


@dataclass
class DelegationReport:
    """Everything one delegation produced, including what went wrong."""

    goal: str
    results: List[SubResult] = field(default_factory=list)
    synthesis: str = ""
    synthesis_error: str = ""

    @property
    def ok(self) -> bool:
        return any(r.ok for r in self.results)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal": self.goal,
            "ok": self.ok,
            "results": [r.to_dict() for r in self.results],
            "synthesis": self.synthesis,
            "synthesis_error": self.synthesis_error,
            "succeeded": sum(1 for r in self.results if r.ok),
            "failed": sum(1 for r in self.results if not r.ok),
        }


def delegate(
    goal: str,
    tasks: List[SubTask],
    ask: Callable[[str, str], str],
    *,
    max_workers: int = 3,
    task_timeout_s: float = 120.0,
    timeout_s: Optional[float] = None,
) -> DelegationReport:
    """Run the briefs, then ask for one merged answer.

    ``timeout_s`` caps the whole operation; when it is set the synthesis is
    skipped and the report carries the raw findings instead, because a late
    answer is worth less than a prompt one.
    """
    started = time.monotonic()
    runner = SubAgentRunner(ask, max_workers=max_workers, task_timeout_s=task_timeout_s or 120.0)
    report = DelegationReport(goal=goal, results=runner.run(tasks))

    if timeout_s is not None and time.monotonic() - started > timeout_s:
        report.synthesis_error = "pominięto syntezę: przekroczono czas całości"
        return report

    if not report.results:
        report.synthesis_error = "brak zadań do wykonania"
        return report

    if not report.ok:
        # Nothing to merge. Asking a model to synthesise three failures invites
        # it to invent the missing content, which is the one thing we must not do.
        report.synthesis_error = "wszystkie części zawiodły — nie ma czego łączyć"
        return report

    try:
        report.synthesis = (ask(SYNTHESIS_SYSTEM, synthesize(goal, report.results)) or "").strip()
    except Exception as exc:
        report.synthesis_error = str(exc) or exc.__class__.__name__
    return report


def tasks_from_payload(payload: Any) -> List[SubTask]:
    """Accepts the shapes a model actually emits, and refuses the rest quietly.

    Models send ``[{"name":…, "brief":…}]``, sometimes ``{"tasks": [...]}``, and
    sometimes key names from a different prompt. Rather than raising into the
    tool loop, anything unusable is skipped — a delegation of two tasks is still
    useful, and the model can try again with a shape it just had explained.
    """
    if isinstance(payload, dict):
        payload = payload.get("tasks") or payload.get("subtasks") or []
    if not isinstance(payload, list):
        return []
    tasks: List[SubTask] = []
    for index, item in enumerate(payload):
        if isinstance(item, str):
            brief = item.strip()
            if brief:
                tasks.append(SubTask(name=f"zadanie {index + 1}", brief=brief))
            continue
        if not isinstance(item, dict):
            continue
        brief = str(item.get("brief") or item.get("task") or item.get("question") or "").strip()
        if not brief:
            continue
        name = str(item.get("name") or item.get("title") or f"zadanie {index + 1}")[:80]
        role = str(item.get("role") or DEFAULT_ROLE).strip().lower()
        if role not in ROLE_PROMPTS:
            role = DEFAULT_ROLE
        tasks.append(SubTask(name=name, brief=brief, role=role))
    return tasks
