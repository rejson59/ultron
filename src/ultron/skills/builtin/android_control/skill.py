"""Phone-side capabilities: telemetry, screen reading and intents."""
from __future__ import annotations

from typing import Any, Dict

from ultron.permissions import require


def _bridge() -> Any:
    from ultron import bootstrap  # local import: cheap, avoids a cycle

    current = getattr(bootstrap, "current_ultron", None)
    bridge = getattr(current, "android", None) if current else None
    if bridge is None:
        # A desktop asks the phone over the paired-peer channel instead.
        return None
    return bridge


def execute(action: str = "device", label: str = "", **_: Any) -> Dict[str, Any]:
    require("system.read")
    action = (action or "device").lower()
    bridge = _bridge()

    if action == "device":
        if bridge is None:
            from ultron import system as system_mod

            snap = system_mod.snapshot().to_dict()
            return {"platform": "desktop", **snap}
        return bridge.device()

    if bridge is None:
        return {
            "error": "this is a desktop; phone control needs a paired phone",
            "hint": "On the phone: ultron pair. On the desktop: ultron pair --connect <code>.",
        }

    if action == "screen":
        require("screen.capture")
        return bridge.screen()
    if action == "tap":
        require("input.control")
        if not label:
            return {"error": "label is required"}
        return bridge.tap(label)
    if action in ("back", "home", "recents"):
        require("input.control")
        return bridge.global_action(action)
    if action in ("open", "apps"):
        require("apps.launch")
        if action == "apps":
            return {"apps": bridge.list_apps()}
        if not label:
            return {"error": "label is required (a URL or package)"}
        return bridge.open_intent(label)
    return {"error": f"unknown action {action!r}"}
