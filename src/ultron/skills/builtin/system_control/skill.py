"""System introspection plus guarded mutation."""
from __future__ import annotations

from typing import Any, Dict

from ultron import system as system_mod
from ultron.permissions import require


def execute(action: str = "snapshot", pid: int = 0, force: bool = False, **_: Any) -> Dict[str, Any]:
    action = (action or "snapshot").lower()
    if action == "kill":
        require("shell.run")
        if not pid:
            return {"error": "pid is required"}
        return system_mod.kill_process(int(pid), force=bool(force))

    require("system.read")
    if action == "processes":
        return {"processes": system_mod.list_processes(20)}
    if action == "free_memory":
        heaviest = [p for p in system_mod.list_processes(10) if not p.get("protected")]
        return {
            "headroom": system_mod.snapshot().to_dict().get("memory"),
            "candidates": [{"pid": p["pid"], "name": p["name"], "rss_mb": p.get("rss_mb")} for p in heaviest],
            "note": "These are the largest processes. Ask which one to close; Ultron will not kill anything unprompted.",
        }
    return system_mod.snapshot().to_dict()
