"""Tests for pattern detection and routines."""

from __future__ import annotations

import time

import pytest

from ultron.patterns import PatternStore, signature


def test_signature_normalises_variables():
    a = signature("sprawdź cenę bitcoin na giełdzie")
    b = signature("Sprawdź   cenę   bitcoin  na giełdzie!")
    assert a == b
    assert signature("zrób raport za 2024") == signature("zrób raport za 2025")
    assert "*" in signature("zrób raport za 2024")


def test_signature_strips_numbers_and_paths():
    assert "123" not in signature("otwórz plik 123")
    # Dates arrive tokenised as 01 02 2024 — one placeholder, not three.
    assert signature("pobierz dane z 01.02.2024") == signature("pobierz dane z 05.06.2025")
    assert signature("pobierz dane z 01.02.2024").count("*") == 1


def test_record_turn_and_candidates(tmp_path):
    store = PatternStore(db_path=tmp_path / "p.db")
    for _ in range(4):
        store.record_turn("sprawdź cenę bitcoina")
    candidates = store.candidates(min_occurrences=3, min_days=1)
    assert candidates
    assert candidates[0].count >= 3
    assert "bitcoin" in candidates[0].signature.lower()
    assert candidates[0].suggested_goal


def test_candidates_require_enough_days(tmp_path):
    store = PatternStore(db_path=tmp_path / "p.db")
    for _ in range(5):
        store.record_turn("wyślij raport tygodniowy")
    # Five occurrences on a single day is not a habit yet.
    assert store.candidates(min_occurrences=3, min_days=2) == []


def test_routine_lifecycle(tmp_path):
    store = PatternStore(db_path=tmp_path / "p.db")
    routine = store.add_routine("poranne newsy", "podsumuj wiadomości", "daily")
    assert routine["name"] == "poranne newsy"
    assert len(store.routines()) == 1
    due = store.due_routines(now=time.time() + 90_000)
    assert [r["name"] for r in due] == ["poranne newsy"]
    store.mark_run(routine["id"])
    # mark_run uses the real clock, so "just ran" must not be due *now*.
    assert store.due_routines() == []
    # …but a day later it is due again.
    assert [r["name"] for r in store.due_routines(now=time.time() + 86_400)] == ["poranne newsy"]


def test_add_routine_rejects_unknown_schedule(tmp_path):
    store = PatternStore(db_path=tmp_path / "p.db")
    with pytest.raises(ValueError):
        store.add_routine("x", "y", "co-minutę")


def test_render_is_human_readable(tmp_path):
    store = PatternStore(db_path=tmp_path / "p.db")
    for _ in range(3):
        store.record_turn("podsumuj maile z ostatniej godziny")
    text = store.candidates(min_occurrences=3, min_days=1)[0].render()
    assert "3" in text and "skill" in text.lower()


# ── habits: the hour must be computed on a circle ──────────────────────────
#
# The bug this prevents: averaging 23:00 and 01:00 as numbers gives 12:00, which
# is the opposite half of the day, and a midnight habit would be suggested at
# lunchtime.


def test_the_mean_of_2300_and_0100_is_midnight_not_noon():
    from ultron.patterns import circular_hour

    peak, _ = circular_hour([23, 23, 0, 1, 23, 0])
    assert peak in (23, 0), f"średnia arytmetyczna dałaby 12, a wyszło {peak}"


def test_a_tight_habit_is_recognised_as_tight():
    from ultron.patterns import circular_hour

    _, concentrated = circular_hour([9, 9, 9, 10, 9])
    _, scattered = circular_hour([1, 5, 9, 13, 17, 21])
    assert concentrated > 0.9
    assert scattered < 0.3, "rozrzucone godziny nie są nawykiem"


def test_no_hours_is_not_a_habit():
    from ultron.patterns import circular_hour

    assert circular_hour([]) == (0, 0.0)


def test_a_habit_needs_several_different_days(tmp_path):
    from ultron.patterns import PatternStore, habits

    store = PatternStore(tmp_path / "m.db")
    with store._conn:
        for day in ("2026-01-01", "2026-01-02"):
            store._conn.execute(
                "INSERT INTO turn_signatures (signature, message, day, created_at, hour) VALUES (?,?,?,?,?)",
                ("raport dzienny", "zrób raport", day, 1.0, 9),
            )
    found = habits(store, min_days=3)
    assert found == [], "dwa dni to za mało, żeby mówić o nawyku"


def test_a_real_habit_surfaces_with_its_window(tmp_path):
    from ultron.patterns import PatternStore, habits

    store = PatternStore(tmp_path / "m.db")
    with store._conn:
        for day, hour in (("2026-01-01", 9), ("2026-01-02", 9), ("2026-01-03", 10), ("2026-01-04", 9)):
            store._conn.execute(
                "INSERT INTO turn_signatures (signature, message, day, created_at, hour) VALUES (?,?,?,?,?)",
                ("raport dzienny", "zrób raport kwartalny", day, 1.0, hour),
            )
    found = habits(store, min_days=3)
    assert len(found) == 1
    habit = found[0]
    assert habit.peak_hour in (9, 10)
    assert habit.confident is True
    assert habit.window_hours <= 2
    assert "raport" in habit.render()


def test_due_now_matches_the_usual_hour_and_wraps_at_midnight(tmp_path):
    from ultron.patterns import PatternStore, due_now

    store = PatternStore(tmp_path / "m.db")
    with store._conn:
        for day in ("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"):
            store._conn.execute(
                "INSERT INTO turn_signatures (signature, message, day, created_at, hour) VALUES (?,?,?,?,?)",
                ("nocne porzadki", "posprzątaj pobrane", day, 1.0, 23),
            )
    assert due_now(store, hour=23), "o zwykłej porze nawyk ma się zgłosić"
    assert due_now(store, hour=0), "północ sąsiaduje z 23"
    assert due_now(store, hour=11) == [], "w południe nie ma czego sugerować"


def test_a_row_without_an_hour_is_left_out_not_given_midnight(tmp_path):
    """History from before hours were recorded must not invent one."""
    from ultron.patterns import PatternStore, habits

    store = PatternStore(tmp_path / "m.db")
    with store._conn:
        for day in ("2026-01-01", "2026-01-02", "2026-01-03"):
            store._conn.execute(
                "INSERT INTO turn_signatures (signature, message, day, created_at) VALUES (?,?,?,?)",
                ("stary wpis", "cokolwiek", day, 1.0),
            )
    assert habits(store) == []


def test_a_database_from_before_habits_gains_the_column(tmp_path):
    """The migration must keep existing rows, not recreate the table."""
    import sqlite3

    db = tmp_path / "old.db"
    raw = sqlite3.connect(db)
    raw.executescript(
        """
        CREATE TABLE turn_signatures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            signature TEXT NOT NULL, message TEXT NOT NULL,
            day TEXT NOT NULL, created_at REAL NOT NULL
        );
        INSERT INTO turn_signatures (signature, message, day, created_at)
        VALUES ('raport', 'zrób raport', '2026-01-01', 1.0);
        """
    )
    raw.commit()
    raw.close()

    from ultron.patterns import PatternStore

    store = PatternStore(db)
    rows = store._conn.execute("SELECT * FROM turn_signatures").fetchall()
    assert len(rows) == 1, "migracja nie może zgubić historii"
    assert "hour" in {r["name"] for r in store._conn.execute("PRAGMA table_info(turn_signatures)")}
