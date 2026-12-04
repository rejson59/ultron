"""Reverse the last state-changing action.

An assistant that mishears has already moved the file by the time it apologises.
This is the remedy that costs nothing until it is used: the action ran
immediately, and saying "cofnij" puts it back.
"""
from __future__ import annotations

from typing import Any, Dict

from ultron import undo as undo_module


def execute(steps: int = 1, list: bool = False, **_: Any) -> Dict[str, Any]:  # noqa: A002 - matches the manifest
    if list:
        return {
            "available": undo_module.history(),
            "count": len(undo_module.history()),
        }

    if not undo_module.can_undo():
        return {
            "undone": [],
            "message": "Nie ma czego cofać — nic w tej sesji nie zmieniło stanu.",
        }

    result = undo_module.undo(steps=max(1, int(steps)))
    if result["empty"]:
        return {"undone": [], "message": "Nie ma czego cofać."}

    lines = []
    for item in result["undone"]:
        if item["ok"]:
            lines.append(f"cofnięto: {item['label']} → {item['result']}")
        else:
            lines.append(f"nie udało się cofnąć „{item['label']}”: {item['error']}")
    return {
        "undone": result["undone"],
        "message": " ".join(lines),
        "remaining": result["remaining"],
        "ok": result["ok"],
    }
