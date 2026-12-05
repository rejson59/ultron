"""A confirmation the model cannot forge.

Brahma's ``confirm.py`` exists because of a specific bug: an action was gated on
``params.get("confirmed") == "yes"``, where ``params`` came from the model. The
model could, and eventually would, pass ``confirmed=yes`` itself and skip the
gate — the gate was a suggestion to the model, not a constraint on it.

Ultron had the same shape in one place: :meth:`ultron.agent.Agent._dispatch`
built ``ultron_heal``'s ``dry_run`` out of the model's own arguments, so a model
that wrote ``dry_run: false`` also wrote ``verification: None`` — it could turn
off the check that a patch compiles before applying it.

The rule this module enforces: **a decision that belongs to the user is made by
the user, in a channel the model does not author.** A tool call carries an id
that the runtime issues and the model cannot mint; consent is stored against
that id by the UI, the CLI, or a policy file. When the model asks again, the
answer comes from the store, not from the arguments.

There is one more thing worth being explicit about, because it is the failure
mode of every "are you sure" dialog: saying no must be a first-class outcome.
A refusal that raises an exception gets caught somewhere and retried; a refusal
that returns ``Decision.DENIED`` is a fact the caller must handle.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)


class Decision(str, Enum):
    """What the store says about a request."""

    GRANTED = "granted"
    DENIED = "denied"
    """The user said no. Distinct from "not asked": a no is remembered."""

    PENDING = "pending"
    """Nobody has been asked yet. The action must not proceed."""

    def allows(self) -> bool:
        return self is Decision.GRANTED


@dataclass(frozen=True)
class Request:
    """One thing the model wants to do that needs a human decision.

    ``fingerprint`` is what makes consent specific: the same tool with different
    arguments is a different request. Without it, consenting once to "delete
    /tmp/x" would consent to deleting anything.
    """

    tool: str
    args: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    risk: str = "medium"

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            {"tool": self.tool, "args": self.args}, sort_keys=True, default=str
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def describe(self) -> str:
        brief = json.dumps(self.args, ensure_ascii=False, default=str)
        if len(brief) > 160:
            brief = brief[:157] + "…"
        return f"{self.tool} {brief}".strip()


class ConsentStore:
    """Remembers decisions, keyed by fingerprint.

    SQLite rather than a dict because a consent that survives a restart is the
    difference between "I said yes once" and "answer this every time".
    """

    def __init__(self, path: Optional[Path] = None):
        from .paths import ultron_home

        self.path = Path(path) if path is not None else ultron_home() / "consent.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS decisions (
                    fingerprint TEXT PRIMARY KEY,
                    tool TEXT NOT NULL,
                    description TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    decided_at REAL NOT NULL,
                    expires_at REAL
                );
                """
            )
            self._conn.commit()

    # ── reading ─────────────────────────────────────────────────────────
    def decision(self, request: Request, now: Optional[float] = None) -> Decision:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT decision, expires_at FROM decisions WHERE fingerprint=?",
                (request.fingerprint,),
            ).fetchone()
        if row is None:
            return Decision.PENDING
        if row["expires_at"] is not None and float(row["expires_at"]) < now:
            return Decision.PENDING
        return Decision(row["decision"])

    def allows(self, request: Request) -> bool:
        return self.decision(request).allows()

    def pending(self, requests: Iterable[Request]) -> List[Request]:
        """Those nobody has decided yet — what a UI should show."""
        return [r for r in requests if self.decision(r) is Decision.PENDING]

    # ── writing ─────────────────────────────────────────────────────────
    def record(
        self,
        request: Request,
        decision: Decision,
        *,
        ttl_s: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        """Store a decision. ``ttl_s`` expires a grant; a denial never expires."""
        now = time.time() if now is None else now
        expires = None if decision is Decision.DENIED else (now + ttl_s if ttl_s else None)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO decisions (fingerprint, tool, description, decision, decided_at, expires_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    decision=excluded.decision, decided_at=excluded.decided_at,
                    expires_at=excluded.expires_at
                """,
                (
                    request.fingerprint,
                    request.tool,
                    request.describe(),
                    decision.value,
                    now,
                    expires,
                ),
            )
            self._conn.commit()

    def forget(self, request: Request) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM decisions WHERE fingerprint=?", (request.fingerprint,)
            )
            self._conn.commit()

    def history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM decisions ORDER BY decided_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]


# ── the gate ───────────────────────────────────────────────────────────────


class ConsentRequired(RuntimeError):
    """Raised instead of performing an action nobody agreed to.

    It carries the request, so a caller can put it in front of the user with the
    arguments intact — asking "allow ultron_heal on this traceback?" is
    answerable; "permission denied" is not.
    """

    def __init__(self, request: Request):
        self.request = request
        super().__init__(
            f"Wymagana zgoda: {request.describe()}"
            + (f" — {request.reason}" if request.reason else "")
        )


#: Tools whose effects cannot be seen afterwards and so always need a decision,
#: even under "auto": writing into the live codebase, applying a patch, and
#: anything the model itself marks irreversible.
ALWAYS_ASK = frozenset({"ultron_heal", "ultron_forge_skill"})


def gate(
    request: Request,
    store: ConsentStore,
    *,
    autonomy: str = "confirm",
    asker: Optional[Callable[[Request], Decision]] = None,
) -> Decision:
    """Decide whether ``request`` may proceed.

    ``autonomy`` is the user's standing policy, not the model's: "auto" means
    low-risk read-only work needs no decision, "confirm" means everything does.
    The model never sees this parameter and cannot set it.

    ``asker`` is how a human is actually asked — the CLI prompt or a GUI dialog.
    When it is absent, an unknown request stays PENDING rather than defaulting to
    yes, because a missing UI must not become a silent grant.
    """
    known = store.decision(request)
    if known is not Decision.PENDING:
        return known

    # A standing "auto" policy covers ordinary work, but never the tools whose
    # mistakes are invisible until they are load-bearing.
    if autonomy == "auto" and request.tool not in ALWAYS_ASK and request.risk == "low":
        store.record(request, Decision.GRANTED)
        return Decision.GRANTED

    if asker is None:
        return Decision.PENDING

    answer = asker(request)
    if answer is Decision.GRANTED:
        store.record(request, Decision.GRANTED)
    elif answer is Decision.DENIED:
        store.record(request, Decision.DENIED)
    return answer


def require(
    request: Request,
    store: ConsentStore,
    *,
    autonomy: str = "confirm",
    asker: Optional[Callable[[Request], Decision]] = None,
) -> None:
    """Like :func:`gate`, but raises when the answer is not yes.

    A refusal and a pending request both stop the action; they differ in what
    the message tells the user, which is why they are not collapsed.
    """
    decision = gate(request, store, autonomy=autonomy, asker=asker)
    if decision is Decision.GRANTED:
        return
    if decision is Decision.PENDING:
        raise ConsentRequired(request)
    raise ConsentRequired(request)


def risk_of(tool: str, args: Dict[str, Any]) -> str:
    """Coarse risk for a request the model made.

    Deliberately not clever. A tool that writes, runs or deletes is never "low",
    whatever its arguments claim, because the arguments are the model's.
    """
    if tool in ALWAYS_ASK:
        return "high"
    blob = json.dumps(args, default=str).lower()
    for needle in ("delete", "remove", "kill", "shutdown", "format", "install"):
        if needle in blob:
            return "high"
    for needle in ("write", "save", "edit", "patch", "run", "exec", "set"):
        if needle in blob or needle in tool.lower():
            return "medium"
    return "low"
