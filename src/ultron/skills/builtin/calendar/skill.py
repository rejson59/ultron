"""Calendar as a skill. Local file, real ids, receipts on delete."""
from __future__ import annotations

from typing import Any, Dict

from ultron import calendar_store as cal
from ultron.permissions import require


def execute(
    action: str = "list",
    title: str = "",
    when: str = "",
    duration_min: int = 60,
    event_id: str = "",
    days: int = 7,
    **_: Any,
) -> Dict[str, Any]:
    action = (action or "list").strip().lower()
    # Writing a local file still needs the permission that covers writing files:
    # "works offline" is not the same as "touches nothing".
    require("files.write" if action == "add" else "files.read")

    try:
        if action == "add":
            if not title:
                return {"ok": False, "error": "do kalendarza potrzebny jest tytuł i kiedy, np. „Dentysta, jutro 15:00”."}
            added = cal.add(title, when, duration_min=int(duration_min or 60))
            upcoming = cal.list_events(days=7)
            return {
                "ok": True,
                "event": added["event"],
                "total": added["total"],
                "upcoming": upcoming["events"],
                "note": "Zapisane lokalnie w ~/.ultron/calendar.json — bez chmury i bez konta.",
            }
        if action == "cancel":
            if not event_id:
                pending = cal.list_events(days=30)
                return {
                    "ok": False,
                    "error": "podaj id wydarzenia do anulowania",
                    "candidates": [{"id": e["id"], "title": e["title"], "start": e["start"]} for e in pending["events"]],
                }
            result = cal.cancel(event_id)
            return {"ok": True, **result, "note": "Usunięte wydarzenie wróciło powyżej — to potwierdzenie, co zniknęło."}
        if action == "agenda":
            return {"ok": True, "text": cal.agenda(days=int(days or 7))}
        listing = cal.list_events(days=int(days or 7))
        return {
            "ok": True,
            "events": listing["events"],
            "count": listing["count"],
            "horizon_days": listing["horizon_days"],
            "text": cal.agenda(days=int(days or 7)),
        }
    except cal.CalendarError as exc:
        return {"ok": False, "error": str(exc)}
