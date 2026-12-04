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
