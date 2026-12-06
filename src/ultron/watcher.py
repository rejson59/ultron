"""Noticing things before being asked, and keeping quiet about the rest.

Everything here is a judgement call, so the judgements are explicit:

* **Speaking unprompted is a privilege, not a feature.** An assistant that
  comments on every CPU spike is one people mute. Every rule has a threshold, a
  cooldown, and a reason — and a rule that cannot name a useful action does not
  speak at all.
* **State, not samples.** A single reading of 90% RAM is noise; ninety seconds
  of it is a problem. Watchers here compare against their own history, so a
  momentary spike produces nothing.
* **One message per subject, not per tick.** Cooldowns are per rule, and they
  are long. Five minutes is the floor.

The data comes from what `system.py` already collects. Nothing here runs a
subprocess, touches the network or reads a file.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_COOLDOWN_S = 300.0  # five minutes: the floor for anything unprompted


@dataclass
class Observation:
    """Something worth saying, with the action that would help."""

    rule: str
    message: str
    severity: str = "info"  # info | warning | urgent
    action: str = ""  # a command the user could run, or a skill call
    value: Optional[float] = None
    #: A command that does the thing the message suggests, when there is one.
    #: Kept separate from ``action`` because ``action`` is a suggestion shown to
    #: a person and this is a string a shell would run; conflating them is how
    #: a notification turns into an execution.
    command: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule": self.rule,
            "message": self.message,
            "severity": self.severity,
            "action": self.action,
            "value": self.value,
            "command": self.command,
        }


@dataclass
class Rule:
    name: str
    check: Callable[[Dict[str, Any], "Watcher"], Optional[Observation]]
    cooldown_s: float = DEFAULT_COOLDOWN_S
    description: str = ""
    # None means "has never spoken". A zero would be indistinguishable from
    # having spoken at the instant a monotonic clock starts, which made a
    # confirmed problem silent for the first cooldown of every process.
    last_spoke: Optional[float] = None
    # How many consecutive readings must agree before the rule may speak.
    confirmations: int = 3
    streak: int = 0


def _memory_pressure(state: Dict[str, Any], watcher: "Watcher") -> Optional[Observation]:
    """RAM high and staying high.

    A single reading is not evidence: the machine may simply be loading
    something. The streak requirement is what separates a problem from a moment.
    """
    percent = state.get("memory_percent")
    if percent is None or percent < watcher.memory_threshold:
        return None
    return Observation(
        rule="memory_pressure",
        message=f"Pamięć zajęta w {percent:.0f}% od dłuższego czasu — może zwolnić?",
        severity="warning" if percent < 95 else "urgent",
        action="ultron memory --release",
        value=percent,
        command="ultron memory --release",
    )


def _disk_pressure(state: Dict[str, Any], watcher: "Watcher") -> Optional[Observation]:
    """A disk that is nearly full is the one problem that makes everything else fail."""
    free_percent = state.get("disk_free_percent")
    if free_percent is None or free_percent > watcher.disk_threshold:
        return None
    return Observation(
        rule="disk_pressure",
        message=f"Na dysku zostało {free_percent:.1f}% miejsca.",
        severity="urgent" if free_percent < 5 else "warning",
        action="ultron space",
        value=free_percent,
        command="ultron space",
    )


def _battery_low(state: Dict[str, Any], watcher: "Watcher") -> Optional[Observation]:
    percent = state.get("battery_percent")
    charging = state.get("battery_charging")
    if percent is None or charging or percent > watcher.battery_threshold:
        return None
    return Observation(
        rule="battery_low",
        message=f"Bateria {percent:.0f}% i nie ładuje się.",
        severity="urgent" if percent < 10 else "warning",
        action="",
        value=percent,
    )


def _long_session(state: Dict[str, Any], watcher: "Watcher") -> Optional[Observation]:
    """Past a certain hour and still working: a nudge, not a lecture."""
    hour = state.get("hour")
    if hour is None or not (watcher.late_hour <= hour or hour < 5):
        return None
    if not state.get("user_active", True):
        return None
    return Observation(
        rule="late_session",
        message="Jest późno. Zapisać stan pracy, żeby rano wrócić dokładnie tutaj?",
        severity="info",
        action="ultron desk save late-night --notes praca-po-nocy",
        value=float(hour),
        # The suggestion used to name a command that did not exist. A nudge
        # whose fix is not real is a nudge the user learns to ignore.
        command="ultron desk save late-night --notes praca-po-nocy",
    )


DEFAULT_RULES: List[Rule] = [
    Rule("memory_pressure", _memory_pressure, description="RAM above the threshold for several readings"),
    Rule("disk_pressure", _disk_pressure, cooldown_s=3600, description="a disk nearly full"),
    Rule("battery_low", _battery_low, cooldown_s=900, confirmations=2, description="battery draining"),
    Rule("late_session", _long_session, cooldown_s=7200, confirmations=1, description="late-night work"),
]


class Watcher:
    """Decides whether a reading deserves to interrupt someone."""

    def __init__(
        self,
        rules: Optional[List[Rule]] = None,
        *,
        memory_threshold: float = 88.0,
        disk_threshold: float = 8.0,
        battery_threshold: float = 20.0,
        late_hour: int = 23,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.rules = rules if rules is not None else [Rule(
            name=r.name,
            check=r.check,
            cooldown_s=r.cooldown_s,
            description=r.description,
            confirmations=r.confirmations,
        ) for r in DEFAULT_RULES]
        self.memory_threshold = memory_threshold
        self.disk_threshold = disk_threshold
        self.battery_threshold = battery_threshold
        self.late_hour = late_hour
        self._clock = clock
        self.spoken: List[Dict[str, Any]] = []

    # ── the loop ───────────────────────────────────────────────────────
    def observe(self, state: Dict[str, Any]) -> List[Observation]:
        """Feed one reading. Returns what deserves to be said right now (often nothing)."""
        now = self._clock()
        said: List[Observation] = []
        for rule in self.rules:
            try:
                found = rule.check(state, self)
            except Exception:  # a broken rule must not stop the others
                logger.debug("watcher rule %s failed", rule.name, exc_info=True)
                continue
            if found is None:
                rule.streak = 0
                continue
            rule.streak += 1
            if rule.streak < rule.confirmations:
                continue
            if rule.last_spoke is not None and now - rule.last_spoke < rule.cooldown_s:
                # Still true, still worth saying eventually — but not again yet.
                # The streak deliberately survives: resetting it here made a
                # confirmed problem fall silent for another three readings.
                continue
            rule.last_spoke = now
            said.append(found)
            self.spoken.append({**found.to_dict(), "at": now})
        return said

    def status(self) -> Dict[str, Any]:
        return {
            "rules": [
                {
                    "name": rule.name,
                    "description": rule.description,
                    "cooldown_s": rule.cooldown_s,
                    "confirmations": rule.confirmations,
                    "streak": rule.streak,
                    "last_spoke_ago_s": round(self._clock() - rule.last_spoke, 1) if rule.last_spoke is not None else None,
                }
                for rule in self.rules
            ],
            "thresholds": {
                "memory_percent": self.memory_threshold,
                "disk_free_percent": self.disk_threshold,
                "battery_percent": self.battery_threshold,
                "late_hour": self.late_hour,
            },
            "spoken": self.spoken[-20:],
        }


def state_from_snapshot(snapshot: Any, *, user_active: bool = True) -> Dict[str, Any]:
    """Flatten a SystemSnapshot into the handful of numbers the rules need."""
    data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else dict(snapshot or {})
    memory = data.get("memory") or {}
    internal = "percent" in memory
    disks = data.get("disks") or []
    free_percent = None
    if disks:
        total = sum(d.get("total") or 0 for d in disks)
        free = sum(d.get("free") or 0 for d in disks)
        if total:
            free_percent = 100.0 * free / total
    battery = data.get("battery") or {}
    return {
        "memory_percent": memory.get("percent") if internal else None,
        "disk_free_percent": free_percent,
        "battery_percent": battery.get("percent"),
        "battery_charging": battery.get("power_plugged"),
        "hour": time.localtime().tm_hour,
        "user_active": user_active,
    }
