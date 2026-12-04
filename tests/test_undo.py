"""Undo is the remedy for a misheard instruction that already ran.

The properties that matter: it reverses things in the right order, it stops
instead of continuing past a failure, it never takes down the action that
succeeded, and it is wired to the one thing users actually change — files.
"""

from __future__ import annotations

import pytest

from ultron import undo


@pytest.fixture(autouse=True)
def clean_stack():
    undo.clear()
    yield
    undo.clear()


def test_undo_reverses_the_most_recent_first():
    order: list[str] = []
    undo.push("pierwsza", lambda: order.append("cofnięto pierwszą") or "ok")
    undo.push("druga", lambda: order.append("cofnięto drugą") or "ok")

    result = undo.undo(steps=2)

    assert result["ok"] is True
    assert order == ["cofnięto drugą", "cofnięto pierwszą"], "newest must be reversed first"
    assert result["remaining"] == 0


def test_nothing_to_undo_is_reported_not_raised():
    result = undo.undo()
    assert result["empty"] is True
    assert result["ok"] is False
    assert undo.can_undo() is False


def test_a_failed_reversal_stops_instead_of_continuing():
    order: list[str] = []

    def broken():
        order.append("próba")
        raise RuntimeError("plik zniknął")

    undo.push("starsza", lambda: order.append("starsza") or "ok")
    undo.push("nowsza", broken)

    result = undo.undo(steps=2)

    assert result["ok"] is False
    assert result["undone"][-1]["ok"] is False
    assert "plik zniknął" in result["undone"][-1]["error"]
    assert order == ["próba"], "an older undo must not run after a failure"


def test_pushing_never_raises_even_for_a_bad_callable(monkeypatch):
    undo.push("cokolwiek", "not callable")  # type: ignore[arg-type]
    assert undo.can_undo() is False

    def explode():
        raise RuntimeError("stop")

    undo.push("x", explode)
    assert undo.can_undo() is True


def test_the_stack_is_bounded_oldest_dropped():
    for index in range(undo.MAX_DEPTH + 5):
        undo.push(f"akcja {index}", lambda: "ok")

    labels = [item["label"] for item in undo.history(limit=100)]
    assert len(labels) == undo.MAX_DEPTH
    assert "akcja 0" not in labels, "the oldest must be dropped, not the newest"
    assert f"akcja {undo.MAX_DEPTH + 4}" in labels


def test_history_and_peek_describe_without_reversing():
    undo.push("zapisano notatkę", lambda: "ok")

    assert undo.peek()["label"] == "zapisano notatkę"
    assert undo.history()[0]["label"] == "zapisano notatkę"
    assert undo.can_undo() is True


def test_a_file_write_is_reversible_in_both_directions(tmp_path):
    path = tmp_path / "raport.txt"

    # New file: undo removes it.
    undo.reversible_file_replace(path, "pierwsza wersja")
    assert path.read_text(encoding="utf-8") == "pierwsza wersja"
    undo.undo()
    assert not path.exists()

    # Existing file: undo restores the previous content.
    path.write_text("oryginał", encoding="utf-8")
    undo.reversible_file_replace(path, "nadpisane")
    assert path.read_text(encoding="utf-8") == "nadpisane"
    undo.undo()
    assert path.read_text(encoding="utf-8") == "oryginał"
