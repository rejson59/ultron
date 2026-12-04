"""Pattern engine — Ultron notices what you keep asking for.

Brahma calls this "proactive intelligence"; the mechanism is usually a cron.
Ultron's version is evidence-based and conservative:

1. Every successful conversation turn records a *signature* (normalised
   tokens, no stopwords) in SQLite.
2. When a signature recurs ``min_occurrences`` times on different days,
   ``candidate_skills()`` proposes forging it — with the actual examples and
   the count as justification.
3. Nothing is forged without an explicit call from the agent, and the
   suggestion includes the evidence so the user (or model) can judge.

Routines (scheduled habits) are the other half: "every Monday, summarise my
inbox" can be stored, listed and fired by the API.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .paths import memory_db_path
from .semantic import tokenize

_SIGNATURE_STOP = {
    "please", "can", "you", "could", "would", "ultron", "hey", "ok", "okay",
    "proszę", "mi", "mnie", "czy", "możesz", "zrób", "teraz", "jeszcze",
}


_NUMERIC = re.compile(r"^\d+([.,]\d+)*$")


def signature(text: str, width: int = 6) -> str:
    """A stable fingerprint of a request, with its variables removed.

    "zrób raport za 2024" and "zrób raport za 2025" are the same habit, so
    numbers (dates, amounts, ids) collapse into a single ``*`` placeholder.
    Without this, every routine with a different argument would look new.
    """
    tokens = []
    for token in tokenize(text):
        if token in _SIGNATURE_STOP:
            continue
        tokens.append("*" if _NUMERIC.match(token) else token)
    # Collapse runs of placeholders so "* * *" (a date) is one variable.
    collapsed: List[str] = []
    for token in tokens:
        if token == "*" and collapsed and collapsed[-1] == "*":
            continue
        collapsed.append(token)
    return " ".join(collapsed[:width])


@dataclass
class PatternSuggestion:
    signature: str
    count: int
    distinct_days: int
    examples: List[str]
    suggested_goal: str

    def render(self) -> str:
        return (
            f"'{self.signature}' occurred {self.count}× on {self.distinct_days} day(s).\n"
            f"Suggested skill goal: {self.suggested_goal}\n"
            "Examples:\n" + "\n".join(f"  - {e}" for e in self.examples[:3])
        )


class PatternStore:
    def __init__(self, db_path: Optional[Any] = None):
        self.db_path = memory_db_path() if db_path is None else db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS turn_signatures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signature TEXT NOT NULL,
                message TEXT NOT NULL,
                day TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_turn_sig ON turn_signatures(signature);
            CREATE TABLE IF NOT EXISTS routines (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                prompt TEXT NOT NULL,
                schedule TEXT NOT NULL DEFAULT 'daily',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run REAL NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );
            """
        )
        self._conn.commit()

    # ── observation ─────────────────────────────────────────────────────
    def record_turn(self, message: str) -> str:
        sig = signature(message)
        if not sig:
            return ""
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        self._conn.execute(
            "INSERT INTO turn_signatures (signature, message, day, created_at) VALUES (?,?,?,?)",
            (sig, message[:400], day, now),
        )
        self._conn.commit()
        return sig

    def candidates(self, min_occurrences: int = 3, min_days: int = 2, limit: int = 5) -> List[PatternSuggestion]:
        rows = self._conn.execute(
            """
            SELECT signature, COUNT(*) AS n, COUNT(DISTINCT day) AS days
            FROM turn_signatures
            WHERE signature != ''
            GROUP BY signature
            HAVING n >= ? AND days >= ?
            ORDER BY n DESC, days DESC
            LIMIT ?
            """,
            (min_occurrences, min_days, limit),
        ).fetchall()
        out: List[PatternSuggestion] = []
        for row in rows:
            examples = [
                r["message"]
                for r in self._conn.execute(
                    "SELECT message FROM turn_signatures WHERE signature=? ORDER BY created_at DESC LIMIT 3",
                    (row["signature"],),
                ).fetchall()
            ]
            out.append(
                PatternSuggestion(
                    signature=row["signature"],
                    count=int(row["n"]),
                    distinct_days=int(row["days"]),
                    examples=examples,
                    suggested_goal=examples[0] if examples else row["signature"],
                )
            )
        return out

    # ── routines ────────────────────────────────────────────────────────
    SCHEDULES = {"hourly": 3600, "daily": 86400, "weekly": 7 * 86400}

    def add_routine(self, name: str, prompt: str, schedule: str = "daily") -> Dict[str, Any]:
        import uuid

        if schedule not in self.SCHEDULES:
            raise ValueError(f"unknown schedule {schedule!r}; use one of {sorted(self.SCHEDULES)}")

        rid = uuid.uuid4().hex[:10]
        now = time.time()
        try:
            self._conn.execute(
                "INSERT INTO routines (id, name, prompt, schedule, enabled, created_at) VALUES (?,?,?,?,1,?)",
                (rid, name, prompt, schedule, now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            self._conn.execute(
                "UPDATE routines SET prompt=?, schedule=?, enabled=1 WHERE name=?", (prompt, schedule, name)
            )
            self._conn.commit()
            rid = self._conn.execute("SELECT id FROM routines WHERE name=?", (name,)).fetchone()["id"]
        return {"success": True, "id": rid, "name": name, "schedule": schedule}

    def routines(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM routines ORDER BY created_at").fetchall()]

    def due_routines(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        intervals = self.SCHEDULES
        due = []
        for row in self.routines():
            if not row["enabled"]:
                continue
            period = intervals.get(row["schedule"], 86400)
            if now - float(row["last_run"] or 0) >= period:
                due.append(row)
        return due

    def remove_routine(self, name: str) -> bool:
        """Delete a routine by name. Returns whether anything was removed."""
        cursor = self._conn.execute("DELETE FROM routines WHERE name=?", (name,))
        self._conn.commit()
        return cursor.rowcount > 0

    def mark_run(self, routine_id: str) -> None:
        self._conn.execute("UPDATE routines SET last_run=? WHERE id=?", (time.time(), routine_id))
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


_ = re  # kept for future signature tuning
