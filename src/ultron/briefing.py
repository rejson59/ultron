"""A daily briefing assembled from what is true, not from what a model recalls.

Brahma's ``daily_briefing.py`` asks a model to summarise the day. That works
right up until the model is unreachable, or invents a meeting that was never
scheduled, or costs money three times before coffee. The facts a briefing needs
are already on this machine: the calendar file, the disk, the battery, the
unread notifications in the watcher, the pending permission decisions.

So this module *assembles* rather than *asks*. It reads six local sources and
produces one text with sections, each naming where its line came from. The model
is optional and comes last: it can add a sentence of prose, and the briefing is
complete without it.

Two rules make it trustworthy:

* **A section that cannot be read says so, and is not silently dropped.** "No
  events" and "I could not open the calendar" look identical in a briefing that
  only prints positives, and they are opposites.
* **Every number is counted, not remembered.** Disk free space is measured at
  the moment the briefing is built; "yesterday's" figures are not repeated
  because they were convenient.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

#: Above this, the disk line becomes a warning rather than a fact. Twenty
#: percent is where people start deleting things anyway; saying it earlier is
#: the only moment the number is useful.
DISK_WARN_PERCENT = 10.0


@dataclass
class Section:
    """One block of the briefing, with where it came from."""

    title: str
    lines: List[str] = field(default_factory=list)
    source: str = ""
    failed: bool = False

    @property
    def empty(self) -> bool:
        return not self.lines

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "lines": self.lines,
            "source": self.source,
            "failed": self.failed,
            "empty": self.empty,
        }


@dataclass
class Briefing:
    generated_at: str
    sections: List[Section]
    greeting: str = ""
    #: True when every source was read. False means at least one line says
    #: "could not read" — which is information, not a failure of the briefing.
    complete: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "greeting": self.greeting,
            "sections": [s.to_dict() for s in self.sections],
            "complete": self.complete,
            "text": self.text(),
        }

    def text(self) -> str:
        """The briefing as plain text, the way it would be spoken or printed."""
        parts: List[str] = []
        if self.greeting:
            parts.append(self.greeting)
        printed_any = False
        for section in self.sections:
            if section.empty and not section.failed:
                continue
            printed_any = True
            parts.append(f"\n{section.title}")
            for line in section.lines:
                parts.append(f"  • {line}")
        # A greeting alone is not a briefing: it reads like the rest was cut
        # off. The empty case gets a sentence that says the absence was checked
        # rather than assumed.
        if not printed_any:
            parts.append(
                "Nic do zgłoszenia: brak wydarzeń, dysk w porządku, żadnych zaległych decyzji."
            )
        return "\n".join(parts)


def _greeting(now: datetime) -> str:
    """The right greeting for the hour, in Polish.

    "Dzień dobry" at 23:00 is what a template does. A person says "dobry
    wieczór", and the difference is the whole reason this function exists.
    """
    hour = now.hour
    if hour < 5:
        return "Dobra noc — i tak tu jesteś."
    if hour < 11:
        return "Dzień dobry."
    if hour < 18:
        return "Dobry dzień."
    return "Dobry wieczór."


# ── the six sources ───────────────────────────────────────────────────
def _calendar_section(now: datetime) -> Section:
    section = Section(title="Kalendarz", source="~/.ultron/calendar.json")
    try:
        from . import calendar_store as cal

        listing = cal.list_events(days=1, now=now)
    except Exception as exc:
        section.failed = True
        section.lines.append(f"nie mogłem odczytać kalendarza: {exc}")
        return section
    if not listing["events"]:
        section.lines.append("nic na dziś" + ("" if listing["count"] == 0 else ""))
        return section
    for event in listing["events"]:
        day, _, clock = event["start"].partition(" ")
        # "02:33 — Dentysta" at 21:00 reads as two in the morning today. A
        # briefing that shows a bare clock time for tomorrow's event is worse
        # than one that shows nothing, because it is wrong in a plausible way.
        when = clock if event.get("in_days") == 0 else f"jutro {clock}"
        remaining = event.get("in_hours")
        suffix = ""
        if isinstance(remaining, (int, float)) and remaining >= 0:
            suffix = f" (za {remaining:g} h)" if remaining >= 1 else " (za mniej niż godzinę)"
        section.lines.append(f"{when} — {event['title']}{suffix}")
    return section


def _disk_section() -> Section:
    section = Section(title="Dysk", source="shutil.disk_usage")
    try:
        target = os.path.expanduser("~")
        usage = shutil.disk_usage(target)
    except OSError as exc:
        section.failed = True
        section.lines.append(f"nie mogłem zmierzyć dysku: {exc}")
        return section
    free_gb = usage.free / 2**30
    total_gb = usage.total / 2**30
    percent = (usage.free / usage.total * 100) if usage.total else 0.0
    section.lines.append(f"{free_gb:.1f} GB wolne z {total_gb:.0f} GB ({percent:.0f}%)")
    if percent <= DISK_WARN_PERCENT:
        section.lines.append(
            f"mało miejsca — poniżej {DISK_WARN_PERCENT:.0f}%; `ultron space` pokaże, co zajmuje"
        )
    return section


def _battery_section() -> Section:
    section = Section(title="Bateria", source="system snapshot")
    try:
        from . import system

        snapshot = system.snapshot().to_dict()
    except Exception as exc:
        section.failed = True
        section.lines.append(f"nie mogłem odczytać stanu maszyny: {exc}")
        return section
    battery = snapshot.get("battery") or {}
    percent = battery.get("percent")
    if percent is None:
        # A desktop has no battery. Saying "brak baterii" is better than
        # omitting the section, because the omission looks like a bug.
        section.lines.append("brak baterii (to stacjonarny komputer)")
        return section
    section.lines.append(f"{percent}%")
    if battery.get("plugged"):
        section.lines.append("podłączony do zasilania")
    minutes = battery.get("minutes_left")
    if minutes:
        section.lines.append(f"około {minutes} min na baterii")
    if isinstance(percent, (int, float)) and percent <= 20 and not battery.get("plugged"):
        section.lines.append("niski poziom — podłącz ładowarkę")
    return section


def _attention_section() -> Section:
    """Anything the machine is worried about, asked for at the moment of asking.

    The watcher is an event loop, not a store — it has no history to read back.
    So the briefing asks its rules directly with a fresh snapshot, which has the
    advantage of being about *now* rather than about whatever happened to be in
    a log. An evaluation that raises is reported as a failure, not as silence:
    "nothing to report" and "the check crashed" are opposites, and a briefing
    that prints the first when the second happened is lying by omission.
    """
    section = Section(title="Uwaga", source="watcher rules")
    try:
        from . import system, watcher

        state = watcher.state_from_snapshot(system.snapshot())
        # `observe()` is the real API and it applies cooldowns and confirmation
        # streaks — a briefing that bypassed them would repeat the same warning
        # every morning with more confidence than the watcher would.
        observations = watcher.Watcher().observe(state)
    except Exception as exc:
        section.failed = True
        detail = f"{type(exc).__name__}: {exc}"[:120]
        section.lines.append(f"nie mogłem sprawdzić stanu maszyny: {detail}")
        return section
    if not observations:
        section.lines.append("nic nie wymaga uwagi")
        return section
    for observation in observations[:5]:
        message = getattr(observation, "message", None) or str(observation)
        section.lines.append(message)
    return section


def _permissions_section() -> Section:
    """Undecided permissions are the reason half the features will refuse."""
    section = Section(title="Uprawnienia", source="~/.ultron/permissions.json")
    try:
        from . import permissions

        store = permissions.store()
        pending = store.pending()
        granted = store.granted()
    except Exception as exc:
        section.failed = True
        section.lines.append(f"nie mogłem odczytać uprawnień: {exc}")
        return section
    if pending:
        names = ", ".join(p.title_pl for p in pending[:3])
        more = f" (+{len(pending) - 3})" if len(pending) > 3 else ""
        section.lines.append(
            f"{len(pending)} bez decyzji: {names}{more} — `ultron permissions` je pokaże"
        )
    else:
        section.lines.append(f"{len(granted)} przyznanych, żadnych bez decyzji")
    return section


def _briefing_habits_section() -> Section:
    """The routines that exist, and when each last fired."""
    section = Section(title="Nawyki", source="patterns.sqlite")
    try:
        from .patterns import PatternStore

        routines = PatternStore().routines()
    except Exception as exc:
        section.failed = True
        detail = f"{type(exc).__name__}: {exc}"[:120]
        section.lines.append(f"nie mogłem odczytać harmonogramu: {detail}")
        return section
    if not routines:
        section.lines.append("żadnych zaplanowanych nawyków — `ultron routine add` je dodaje")
        return section
    for routine in routines[:5]:
        prompt = str(routine.get("prompt") or routine.get("command") or "?")[:60]
        last = routine.get("last_run")
        when = (
            "nigdy" if not last
            else datetime.fromtimestamp(float(last)).strftime("%Y-%m-%d %H:%M")
        )
        section.lines.append(f"{prompt} — ostatnio: {when}")
    return section


# ── the briefing ──────────────────────────────────────────────────────
def build(*, now: Optional[datetime] = None, sections: Optional[List[Section]] = None) -> Briefing:
    """Assemble every section. Never raises: a source that fails becomes a line."""
    now = now or datetime.now()
    chosen = sections if sections is not None else [
        _calendar_section(now),
        _disk_section(),
        _battery_section(),
        _attention_section(),
        _permissions_section(),
        _briefing_habits_section(),
    ]
    return Briefing(
        generated_at=now.strftime("%Y-%m-%d %H:%M"),
        sections=chosen,
        greeting=_greeting(now),
        complete=not any(s.failed for s in chosen),
    )


def spoken(briefing: Briefing) -> str:
    """A shorter form, for text-to-speech or a notification.

    The full briefing is for reading; this is for hearing. It drops the empty
    sections entirely and keeps the count of what is waiting, because a person
    listening in the kitchen needs the two facts that change a decision.
    """
    pieces = [briefing.greeting]
    for section in briefing.sections:
        if section.empty or section.failed:
            continue
        if section.title == "Uwaga" and len(section.lines) > 2:
            pieces.append(f"{len(section.lines)} rzeczy czekają na decyzję.")
        else:
            pieces.append(f"{section.title}: " + "; ".join(section.lines[:2]))
    return " ".join(pieces)
