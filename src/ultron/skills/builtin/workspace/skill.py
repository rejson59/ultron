"""Save and restore a working set, without reading anyone's window titles."""
from __future__ import annotations

from typing import Any, Dict, List

from ultron import workspace as ws
from ultron.permissions import require


def execute(
    action: str = "list",
    name: str = "",
    entries: List[Dict[str, Any]] | None = None,
    apply: bool = False,
    **_: Any,
) -> Dict[str, Any]:
    action = (action or "list").lower().strip()

    if action == "list":
        require("files.read")
        return {"workspaces": ws.list_saved()}

    if not name:
        return {"error": "podaj nazwę stanu pracy"}

    if action == "save":
        require("files.write")
        if not entries:
            # Nothing is captured automatically: reading window titles would mean
            # recording documents nobody agreed to record. Without a list, the
            # right answer is to ask for one, not to save an empty shell.
            return {
                "needs": "entries",
                "detail": (
                    "Podaj, co ma się znaleźć w stanie pracy: "
                    "[{kind: url|path|app|command, target: ...}]. "
                    "Nie zapisuję nic automatycznie, bo to znaczyłoby spisywanie "
                    "twoich otwartych dokumentów bez pytania."
                ),
            }
        parsed = [
            ws.Entry(
                kind=str(raw.get("kind", "")),
                target=str(raw.get("target", "")),
                label=str(raw.get("label", "")),
                args=[str(a) for a in raw.get("args", [])],
            )
            for raw in (entries or [])
        ]
        try:
            path = ws.save(ws.Workspace(name=name, entries=parsed))
        except ws.WorkspaceError as exc:
            return {"error": str(exc)}
        return {"saved": name, "path": str(path), "entries": len(parsed)}

    if action == "show":
        require("files.read")
        try:
            saved = ws.load(name)
        except ws.WorkspaceError as exc:
            return {"error": str(exc)}
        return {"name": saved.name, "entries": [e.to_dict() for e in saved.entries]}

    if action == "delete":
        require("files.write")
        return {"deleted": name, "found": ws.delete(name)}

    if action == "restore":
        # Launching applications and opening pages is an action on the machine.
        require("apps.launch")
        try:
            saved = ws.load(name)
        except ws.WorkspaceError as exc:
            return {"error": str(exc)}
        return ws.restore(saved, dry_run=not apply)

    return {"error": f"nieznana akcja {action!r}; użyj save, list, show, restore lub delete"}
