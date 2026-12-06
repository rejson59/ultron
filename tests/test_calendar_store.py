"""The calendar's promises, tested.

Three of these are about what happens when things go wrong, because that is
where a calendar earns or loses trust: a corrupt file must not be overwritten,
a wrong "delete" must hand back what it removed, and "15:00" said at 16:00 must
mean tomorrow rather than a time in the past.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from ultron import calendar_store as cal

NOW = datetime(2026, 12, 4, 10, 0)


def test_adding_an_event_returns_what_it_wrote():
    result = cal.add("Dentysta", "2026-12-06 15:00")
    assert result["ok"] is True
    assert result["event"]["title"] == "Dentysta"
    assert result["event"]["start"] == "2026-12-06 15:00"
    assert result["event"]["duration_min"] == 60, "an hour is the sensible default"
    assert len(result["event"]["id"]) >= 8


def test_the_event_is_readable_on_disk(isolated_home):
    """The file is the feature: plain JSON, sorted, nothing opaque."""
    cal.add("Kawa z Anią", "2026-12-05 09:30")
    import json

    stored = json.loads((isolated_home / "calendar.json").read_text(encoding="utf-8"))
    assert stored["events"][0]["title"] == "Kawa z Anią"
    assert stored["version"] == 1
    assert "timezone" in stored["note"]


def test_a_corrupt_file_is_reported_and_never_overwritten(isolated_home):
    """The worst possible bug here is silently replacing a year of plans."""
    path = isolated_home / "calendar.json"
    path.write_text("{ this is not json", encoding="utf-8")

    with pytest.raises(cal.CalendarError) as info:
        cal.list_events(now=NOW)
    assert "uszkodzony" in str(info.value)
    assert "nie nadpisuję" in str(info.value)
    assert path.read_text(encoding="utf-8") == "{ this is not json", "the broken file must survive untouched"


def test_cancel_returns_the_event_it_removed():
    """'Done' is not a receipt. The removed event is."""
    added = cal.add("Wyjazd", "2026-12-07 08:00")
    result = cal.cancel(added["event"]["id"])
    assert result["removed"]["title"] == "Wyjazd"
    assert result["total"] == 0
    assert cal.list_events(now=NOW)["events"] == []


def test_cancelling_something_that_is_not_there_says_so():
    with pytest.raises(cal.CalendarError) as info:
        cal.cancel("nope123")
    assert "nie ma wydarzenia" in str(info.value)


def test_upcoming_events_are_sorted_and_counted_in_days():
    cal.add("Później", "2026-12-08 12:00")
    cal.add("Wcześniej", "2026-12-05 12:00")
    result = cal.list_events(days=7, now=NOW)
    assert [e["title"] for e in result["events"]] == ["Wcześniej", "Później"]
    assert result["events"][0]["in_days"] == 1
    assert result["events"][1]["in_days"] == 4


def test_the_horizon_excludes_what_is_further_away():
    cal.add("Daleko", "2027-06-01 12:00")
    cal.add("Blisko", "2026-12-06 12:00")
    assert [e["title"] for e in cal.list_events(days=7, now=NOW)["events"]] == ["Blisko"]


def test_past_events_are_hidden_by_default_but_kept_on_disk():
    """Hiding is a view, not a delete — the appointment still happened."""
    cal.add("Wczoraj", "2026-12-03 12:00")
    assert cal.list_events(days=7, now=NOW)["events"] == []
    assert len(cal.list_events(days=7, now=NOW, include_past=True)["events"]) == 1


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2026-12-06 15:00", datetime(2026, 12, 6, 15, 0)),
        ("06.12.2026 15:00", datetime(2026, 12, 6, 15, 0)),
        ("06.12 08:15", datetime(2026, 12, 6, 8, 15)),
        ("jutro 9:00", datetime(2026, 12, 5, 9, 0)),
        ("tomorrow 09:00", datetime(2026, 12, 5, 9, 0)),
        ("dziś 18:30", datetime(2026, 12, 4, 18, 30)),
        ("2026-12-09", datetime(2026, 12, 9, 9, 0)),
    ],
)
def test_the_ways_people_actually_say_a_time(text, expected):
    assert cal.parse_when(text, now=NOW) == expected


def test_a_late_hour_means_tomorrow_not_the_past():
    """Saying '15:00' at 16:00 is a plan, not a time machine."""
    assert cal.parse_when("15:00", now=datetime(2026, 12, 4, 16, 0)) == datetime(2026, 12, 5, 15, 0)


def test_an_early_hour_means_today():
    assert cal.parse_when("15:00", now=datetime(2026, 12, 4, 9, 0)) == datetime(2026, 12, 4, 15, 0)


def test_nonsense_dates_are_refused_with_an_example():
    with pytest.raises(cal.CalendarError) as info:
        cal.parse_when("kiedyś we wtorek", now=NOW)
    assert "2026-12-06" in str(info.value)


def test_an_event_without_a_title_is_refused():
    with pytest.raises(cal.CalendarError) as info:
        cal.add("   ", "2026-12-06 15:00")
    assert "tytuł" in str(info.value)


def test_the_agenda_is_readable_text():
    cal.add("Dentysta", "2026-12-06 15:00", notes="zabrać skierowanie")
    text = cal.agenda(days=7, now=NOW)
    assert "2026-12-06 15:00" in text
    assert "Dentysta" in text
    assert "skierowanie" in text
    assert text.startswith("•")


def test_an_empty_agenda_says_pusto_rather_than_nothing():
    assert cal.agenda(days=7, now=NOW).startswith("Pusto")
