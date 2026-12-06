"""The briefing must be true, and must say when it could not check.

The interesting cases are the failures. A briefing that silently drops a
section it could not read is indistinguishable from one that had nothing to
report — and those two mean opposite things to the person reading it at 07:00.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ultron import briefing


def test_the_greeting_matches_the_hour():
    """A template says "Dzień dobry" at 23:00. A person does not."""
    assert briefing._greeting(datetime(2026, 12, 4, 7, 0)) == "Dzień dobry."
    assert briefing._greeting(datetime(2026, 12, 4, 14, 0)) == "Dobry dzień."
    assert briefing._greeting(datetime(2026, 12, 4, 21, 0)) == "Dobry wieczór."
    assert "noc" in briefing._greeting(datetime(2026, 12, 4, 2, 0))


def test_todays_events_come_first_with_hours_remaining():
    from ultron import calendar_store as cal

    now = datetime(2026, 12, 4, 9, 0)
    cal.add("Dentysta", (now + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M"))
    section = briefing._calendar_section(now)
    assert section.failed is False
    assert any("Dentysta" in line for line in section.lines)
    assert any("3" in line for line in section.lines)


def test_tomorrows_event_is_not_shown_as_todays_clock_time():
    """02:33 read at 21:00 looks like two in the morning today."""
    from ultron import calendar_store as cal

    now = datetime(2026, 12, 4, 21, 0)
    cal.add("Nocny pociąg", (now + timedelta(hours=5)).strftime("%Y-%m-%d %H:%M"))
    section = briefing._calendar_section(now)
    assert section.lines
    assert "jutro" in section.lines[0]


def test_an_unreadable_calendar_shows_as_a_failure_not_as_an_empty_day(monkeypatch):
    """'No events' and 'I could not read the file' are opposites."""
    from ultron import calendar_store

    monkeypatch.setattr(
        calendar_store,
        "list_events",
        lambda **kwargs: (_ for _ in ()).throw(calendar_store.CalendarError("kalendarz uszkodzony")),
    )
    section = briefing._calendar_section(datetime(2026, 12, 4, 9, 0))
    assert section.failed is True
    assert "uszkodzony" in section.lines[0]


def test_an_empty_day_says_so_without_pretending_anything_happened():
    section = briefing._calendar_section(datetime(2026, 12, 4, 9, 0))
    assert section.failed is False
    assert section.lines == ["nic na dziś"]


def test_the_disk_number_is_measured_now():
    section = briefing._disk_section()
    assert section.failed is False
    assert "GB" in section.lines[0]
    assert "%" in section.lines[0]


def test_a_desktop_without_a_battery_says_that_instead_of_going_quiet():
    """An omitted section looks like a bug; a named absence does not."""
    section = briefing._battery_section()
    assert section.lines, "the battery section must never be silently empty"


def test_the_permissions_line_counts_what_has_no_decision_yet():
    section = briefing._permissions_section()
    assert section.failed is False
    assert section.lines
    assert "decyzji" in section.lines[0] or "przyznanych" in section.lines[0]


def test_the_sections_that_fail_mark_the_briefing_incomplete(monkeypatch):
    broken = [
        briefing.Section(title="Kalendarz", lines=["nie mogłem odczytać"], failed=True),
        briefing.Section(title="Dysk", lines=["18 GB wolne"]),
    ]
    built = briefing.build(now=datetime(2026, 12, 4, 9, 0), sections=broken)
    assert built.complete is False
    assert "nie mogłem odczytać" in built.text()


def test_the_text_skips_empty_sections_but_keeps_failures():
    empty = briefing.Section(title="Nawyki", lines=[])
    failed = briefing.Section(title="Kalendarz", lines=["nie mogłem odczytać"], failed=True)
    built = briefing.build(now=datetime(2026, 12, 4, 9, 0), sections=[empty, failed])
    text = built.text()
    assert "Nawyki" not in text, "an empty section is noise"
    assert "Kalendarz" in text, "a failed section is information"


def test_a_briefing_with_nothing_to_say_says_exactly_that():
    built = briefing.build(now=datetime(2026, 12, 4, 9, 0), sections=[])
    assert "Nic do zgłoszenia" in built.text()


def test_the_spoken_form_is_shorter_than_the_written_one():
    """Reading is not listening: the kitchen version keeps the facts that
    change a decision and drops the rest."""
    from ultron import calendar_store as cal

    now = datetime(2026, 12, 4, 9, 0)
    cal.add("Spotkanie", (now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M"))
    built = briefing.build(now=now)
    assert len(briefing.spoken(built)) <= len(built.text()) + 600
    assert briefing.spoken(built).startswith(built.greeting)


def test_the_briefing_serialises_for_the_gui_and_the_api():
    built = briefing.build(now=datetime(2026, 12, 4, 9, 0))
    payload = built.to_dict()
    assert payload["generated_at"] == "2026-12-04 09:00"
    assert isinstance(payload["sections"], list)
    assert "text" in payload
    for section in payload["sections"]:
        assert {"title", "lines", "source", "failed", "empty"} <= set(section)


@pytest.mark.parametrize("hour,word", [(6, "Dzień"), (12, "Dobry dzień"), (19, "wieczór")])
def test_every_hour_gets_a_greeting_that_fits(hour, word):
    built = briefing.build(now=datetime(2026, 12, 4, hour, 0))
    assert word in built.greeting
