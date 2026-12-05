"""Volume and brightness, with undo and an honest report of what is impossible."""
from __future__ import annotations

from typing import Any, Dict

from ultron import hardware
from ultron.permissions import require


def execute(
    target: str = "volume",
    action: str = "get",
    percent: int = 0,
    capabilities: bool = False,
    **_: Any,
) -> Dict[str, Any]:
    if capabilities:
        require("system.read")
        return hardware.capabilities()

    target = (target or "volume").lower().strip()
    action = (action or "get").lower().strip()

    if target == "mute":
        require("input.control")
        return hardware.toggle_mute()

    if target not in ("volume", "brightness"):
        return {"error": f"nieznany cel {target!r}; użyj 'volume', 'brightness' lub 'mute'"}

    if action == "get":
        require("system.read")
        return hardware.get_volume() if target == "volume" else hardware.get_brightness()

    if action != "set":
        return {"error": f"nieznana akcja {action!r}; użyj 'get' lub 'set'"}

    require("input.control")
    setter = hardware.set_volume if target == "volume" else hardware.set_brightness
    return setter(percent)
