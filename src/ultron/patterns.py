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
        self._migrate()

    def _migrate(self) -> None:
        """Add the hour column to a database written before habits were tracked.

        A store from an older version must keep its history: the rows already
        there simply have no hour, and a habit that cannot be dated is not
        guessed at.
        """
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(turn_signatures)")
        }
        if "hour" not in columns:
            self._conn.execute("ALTER TABLE turn_signatures ADD COLUMN hour INTEGER")
            self._conn.commit()

    # ── observation ─────────────────────────────────────────────────────
    def record_turn(self, message: str) -> str:
        sig = signature(message)
        if not sig:
            return ""
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        self._conn.execute(
            "INSERT INTO turn_signatures (signature, message, day, created_at, hour) VALUES (?,?,?,?,?)",
            (sig, message[:400], day, now, time.localtime(now).tm_hour),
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


# ── habits: when, not just how often ───────────────────────────────────────
#
# Brahma's memory_cortex keeps a "habit graph" correlating time of day with
# actions. The correlation is the only hard part: an average of 23 and 1 is 12,
# which is the opposite end of the day, so a habit at midnight would be reported
# as a habit at noon. Hours are angles on a circle, and the mean of angles is the
# circular mean — atan2 of the summed unit vectors — not the arithmetic mean.

HABIT_MIN_DAYS = 3
"""Below this, a "habit" is a coincidence. Three different days is the cheapest
threshold that survives a single unusual afternoon."""

HABIT_MAX_DISPERSION_RAD = 1.0
"""How far the hours may spread and still count as a time-of-day habit.

A radian is about 57 degrees, roughly a two-hour window. This is the circular
standard deviation, not 1 - R: comparing R against a radian threshold would be
comparing a length to an angle, and would call a habit spread over eight hours
"tight". A pattern spread across the whole day is a preference, not a habit, and
presenting it at one specific hour would be a guess.
"""


@dataclass
class Habit:
    """A recurring request with a time of day, and the confidence in both."""

    signature: str
    count: int
    distinct_days: int
    peak_hour: int
    """The circular mean, rounded to the hour: 0-23 in local time."""
    dispersion: float
    """Circular standard deviation in radians. 0 = one exact hour, pi = uniform."""
    window_hours: int
    """Half-width of the typical window, from the dispersion."""
    example: str = ""
    concentration: float = 0.0
    """R, the length of the mean vector: 0 uniformly spread, 1 always the same hour."""

    @property
    def confident(self) -> bool:
        """Whether this is worth telling the user about.

        Enough days *and* tight enough to name an hour. Either one alone is a
        coincidence dressed up as advice.
        """
        return (
            self.distinct_days >= HABIT_MIN_DAYS
            and self.dispersion <= HABIT_MAX_DISPERSION_RAD
        )

    def render(self) -> str:
        if self.distinct_days < HABIT_MIN_DAYS:
            return (
                f"'{self.signature}' seen {self.count}× on {self.distinct_days} day(s) — "
                f"too few days for a habit (need {HABIT_MIN_DAYS})"
            )
        span = f"±{self.window_hours}h"
        return (
            f"around {self.peak_hour:02d}:00 {span}, usually '{self.example}' "
            f"({self.count}× on {self.distinct_days} days, spread ±{self.dispersion:.2f} rad)"
        )


def circular_hour(hours: List[int]) -> tuple:
    """Mean hour on a 24-hour clock, and how tightly the hours cluster.

    Returns ``(peak_hour, concentration)`` where concentration is the length of
    the mean vector, 0 to 1. Both are computed on the circle: the arithmetic mean
    of 23 and 1 is 12, which is as wrong as it is possible to be.
    """
    import math

    if not hours:
        return 0, 0.0
    angles = [2 * math.pi * (h % 24) / 24 for h in hours]
    sin_sum = sum(math.sin(a) for a in angles)
    cos_sum = sum(math.cos(a) for a in angles)
    n = len(angles)
    concentration = math.hypot(sin_sum, cos_sum) / n
    mean_angle = math.atan2(sin_sum, cos_sum)
    if mean_angle < 0:
        mean_angle += 2 * math.pi
    peak = int(round(mean_angle * 24 / (2 * math.pi))) % 24
    return peak, round(concentration, 3)


def dispersion_of(concentration: float) -> float:
    """Circular standard deviation in radians, from R.

    ``sd = sqrt(-2 ln R)``. R = 1 is one exact hour (sd = 0); R = 0 is uniform
    (sd unbounded, reported as pi).
    """
    import math

    if concentration >= 1.0:
        return 0.0
    if concentration <= 1e-9:
        return math.pi
    return min(math.pi, math.sqrt(-2 * math.log(concentration)))


def _window_hours(dispersion: float) -> int:
    """Half-width of the typical window, from the circular deviation."""
    if dispersion <= 0:
        return 1
    return max(1, min(12, int(round(dispersion * 24 / (2 * 3.141592653589793)))))


def habits(store: "PatternStore", min_days: int = HABIT_MIN_DAYS, limit: int = 5) -> List[Habit]:
    """The habits this store can support, strongest first.

    A signature with no recorded hour — everything written before hours were
    tracked — is left out rather than given hour 0.
    """
    rows = store._conn.execute(
        """
        SELECT signature, COUNT(*) AS n, COUNT(DISTINCT day) AS days,
               GROUP_CONCAT(hour) AS hours
        FROM turn_signatures
        WHERE signature != '' AND hour IS NOT NULL
        GROUP BY signature
        HAVING days >= ?
        ORDER BY n DESC
        LIMIT ?
        """,
        (min_days, limit * 3),
    ).fetchall()

    found: List[Habit] = []
    for row in rows:
        hours = [int(h) for h in (row["hours"] or "").split(",") if h.strip().isdigit()]
        if not hours:
            continue
        peak, concentration = circular_hour(hours)
        example_row = store._conn.execute(
            "SELECT message FROM turn_signatures WHERE signature=? ORDER BY created_at DESC LIMIT 1",
            (row["signature"],),
        ).fetchone()
        dispersion = dispersion_of(concentration)
        found.append(
            Habit(
                signature=row["signature"],
                count=int(row["n"]),
                distinct_days=int(row["days"]),
                peak_hour=peak,
                dispersion=round(dispersion, 3),
                window_hours=_window_hours(dispersion),
                example=example_row["message"] if example_row else row["signature"],
                concentration=concentration,
            )
        )
    # Strongest habits first: confidence before raw count, because the point of
    # this list is what to suggest, not what was used most.
    found.sort(key=lambda h: (h.dispersion, -h.distinct_days))
    return found[:limit]


def due_now(store: "PatternStore", hour: Optional[int] = None, within_hours: int = 1) -> List[Habit]:
    """Habits whose usual time includes ``hour`` (default: now, local).

    Used to answer "is now a time this person usually asks for X".
    """
    hour = time.localtime().tm_hour if hour is None else hour % 24
    out = []
    for habit in habits(store, limit=50):
        if not habit.confident:
            continue
        distance = min((hour - habit.peak_hour) % 24, (habit.peak_hour - hour) % 24)
        if distance <= max(within_hours, habit.window_hours):
            out.append(habit)
    return out
