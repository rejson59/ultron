"""A calendar that is a file you can read, not a service you must trust.

Brahma ships ``calendar_scheduler.py`` as a thin wrapper over Google Calendar,
which means: an OAuth app, a consent screen, a refresh token that expires while
you are on a plane, and an event that exists only if a company's servers agree
it does. For an assistant that runs on your own machine that trade is backwards.

So this calendar is JSON at ``~/.ultron/calendar.json``:

* **You can open it.** In an editor, with ``cat``, in a backup. Nothing here is
  a blob.
* **It works offline.** Adding "dentist, Thursday 15:00" never fails because a
  token expired.
* **It says what it does not know.** No timezone database games — times are
  local wall-clock, and the module states that instead of silently shifting
  your meeting by an hour twice a year.

What it deliberately does not do: recurrence rules (RRULE is a specification the
size of a small language, and half-implementing it produces the wrong dates),
attendee invitations, or reminders pushed through a phone. A reminder here is
computed on demand — "what is coming up" — because Ultron is not always running.

Events have stable ids so an edit or a cancel can name one thing precisely; a
delete is a real delete with the event returned first, so nothing vanishes
without a record of what it was.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

#: Wall-clock, local. Stated here once so every caller does not have to guess.
TIME_FORMAT = "%Y-%m-%d %H:%M"

#: How far ahead "what is coming up" looks when nobody says otherwise.
DEFAULT_HORIZON_DAYS = 7


class CalendarError(ValueError):
    """A message meant for the user, e.g. 'that date is not a date'."""


# ── storage ───────────────────────────────────────────────────────────
def _path():
    from .paths import ultron_home

    return ultron_home() / "calendar.json"


def _empty() -> Dict[str, Any]:
    return {"version": 1, "events": [], "note": "Local wall-clock times, no timezone conversion."}


def _load() -> Dict[str, Any]:
    """Read the file, tolerating a missing one and refusing to eat a broken one.

    A corrupt calendar is not silently replaced with an empty one: that is how
    people lose a year of appointments. The parse error is raised with the path
    so it can be fixed by hand.
    """
    path = _path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as exc:
        raise CalendarError(f"nie mogę odczytać kalendarza ({path}): {exc}") from exc
    if not raw.strip():
        return _empty()
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CalendarError(
            f"kalendarz ({path}) jest uszkodzony — nie nadpisuję go. Napraw plik albo go usuń. ({exc})"
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise CalendarError(f"kalendarz ({path}) ma nieoczekiwany kształt — nie nadpisuję go.")
    return data


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)  # atomic: a crash mid-write leaves the old file intact


# ── dates ─────────────────────────────────────────────────────────────
def parse_when(text: Optional[str], *, now: Optional[datetime] = None) -> datetime:
    """Parse the handful of ways people actually say a time.

    Accepted, because typing ``2026-12-06T15:00:00+01:00`` to book a dentist is
    not a feature: ``2026-12-06 15:00``, ``06.12.2026 15:00``, ``15:00`` (today
    or tomorrow if already past), ``tomorrow 9:00``, ``jutro 9:00``, ``dziś``,
    and a bare date (meaning 09:00 that day — a morning start is what a bare
    date usually means).
    """
    now = now or datetime.now()
    raw = (text or "").strip().lower()
    if not raw:
        raise CalendarError("podaj kiedy, np. „jutro 15:00” albo „2026-12-06 15:00”.")

    day = now.date()
    time_part: Optional[str] = None

    for word, offset in (("dziś", 0), ("dzis", 0), ("today", 0), ("jutro", 1), ("tomorrow", 1)):
        if raw.startswith(word):
            day = (now + timedelta(days=offset)).date()
            raw = raw[len(word):].strip(" ,")
            break

    if raw:
        # everything before the last space may be a date, the rest a time
        candidate_time = raw.split()[-1]
        if ":" in candidate_time:
            time_part = candidate_time
            raw = raw[: -len(candidate_time)].strip(" ,")

    if raw:
        day = _parse_date(raw)

    hour, minute = 9, 0
    if time_part:
        hour, minute = _parse_time(time_part)
    when = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)

    # "15:00" said at 16:00 means tomorrow, not two hours ago.
    if not text.lower().strip().startswith(("dziś", "dzis", "today", "jutro", "tomorrow")) and when < now and time_part and not _has_date(text):
        when += timedelta(days=1)
    return when


def _has_date(text: str) -> bool:
    return any(sep in text for sep in ("-", ".", "/"))


def _parse_date(raw: str):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if fmt == "%d.%m":
            parsed = parsed.replace(year=datetime.now().year)
        return parsed.date()
    raise CalendarError(f"„{raw}” nie wygląda mi na datę. Spróbuj „2026-12-06” albo „06.12.2026”.")


def _parse_time(raw: str):
    for fmt in ("%H:%M", "%H.%M", "%H"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.hour, parsed.minute
    raise CalendarError(f"„{raw}” nie wygląda mi na godzinę. Spróbuj „15:00”.")


# ── events ────────────────────────────────────────────────────────────
def _normalise(event: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": event["id"],
        "title": event.get("title") or "(bez tytułu)",
        "start": event["start"],
        "duration_min": int(event.get("duration_min") or 60),
        "notes": event.get("notes") or "",
        "created_at": event.get("created_at"),
    }


def add(
    title: str,
    when: str,
    *,
    duration_min: int = 60,
    notes: str = "",
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Add one event. Returns it, so the reply can repeat what was written."""
    title = (title or "").strip()
    if not title:
        raise CalendarError("wydarzenie potrzebuje tytułu — inaczej nie da się go później rozpoznać.")
    start = parse_when(when, now=now)
    if duration_min <= 0:
        raise CalendarError("czas trwania musi być dodatni.")

    data = _load()
    event = {
        "id": uuid.uuid4().hex[:10],
        "title": title,
        "start": start.strftime(TIME_FORMAT),
        "duration_min": int(duration_min),
        "notes": notes or "",
        "created_at": datetime.now().strftime(TIME_FORMAT),
    }
    data["events"].append(event)
    data["events"].sort(key=lambda e: e.get("start") or "")
    _save(data)
    return {"ok": True, "event": _normalise(event), "total": len(data["events"])}


def list_events(
    *,
    days: int = DEFAULT_HORIZON_DAYS,
    include_past: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """What is coming up, in order, with the days remaining spelled out."""
    now = now or datetime.now()
    horizon = now + timedelta(days=max(0, int(days)))
    picked: List[Dict[str, Any]] = []
    for event in _load()["events"]:
        try:
            start = datetime.strptime(event.get("start", ""), TIME_FORMAT)
        except ValueError:
            continue  # an unreadable row is skipped, not fatal for the whole list
        if not include_past and start + timedelta(minutes=int(event.get("duration_min") or 60)) < now:
            continue
        if start > horizon:
            continue
        item = _normalise(event)
        item["start"] = start.strftime(TIME_FORMAT)
        item["in_days"] = (start.date() - now.date()).days
        item["in_hours"] = round((start - now).total_seconds() / 3600, 1)
        picked.append(item)
    return {"ok": True, "events": picked, "count": len(picked), "horizon_days": days}


def cancel(event_id: str) -> Dict[str, Any]:
    """Remove one event by id, returning what was removed.

    The returned event is the receipt: a cancel that reports only "done" gives
    the user no way to notice it deleted the wrong thing.
    """
    data = _load()
    for index, event in enumerate(data["events"]):
        if event.get("id") == event_id:
            removed = _normalise(event)
            data["events"].pop(index)
            _save(data)
            return {"ok": True, "removed": removed, "total": len(data["events"])}
    raise CalendarError(f"nie ma wydarzenia o id „{event_id}”. Sprawdź listę — może zostało już usunięte.")


def agenda(*, days: int = DEFAULT_HORIZON_DAYS, now: Optional[datetime] = None) -> str:
    """A short text agenda, fit for a chat reply."""
    result = list_events(days=days, now=now)
    if not result["events"]:
        return f"Pusto — nic w najbliższych {days} dniach."
    lines: Iterable[str] = (
        f"• {event['start']} — {event['title']}"
        + (f" ({event['notes']})" if event.get("notes") else "")
        for event in result["events"]
    )
    return "\n".join(lines)
