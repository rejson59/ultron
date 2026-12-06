"""Disk pressure: a report, never a deletion."""
from __future__ import annotations

from typing import Any, Dict

from ultron import space as space_mod
from ultron.permissions import require


def execute(path: str = "", files: bool = False, limit: int = 10, **_: Any) -> Dict[str, Any]:
    require("files.read")
    limit = max(1, min(int(limit or 10), 50))

    if files:
        found = space_mod.biggest_files(path or None, limit=limit)
        return {"ok": True, "files": found, "count": len(found),
                "note": "Read-only. Nothing here has been deleted or moved."}

    report = space_mod.scan(path or None)
    entries = [
        {"path": entry.path, "size_gb": round(entry.size_gb, 2), "files": entry.files, "kind": entry.kind}
        for entry in report.entries[:limit]
    ]
    return {
        "ok": True,
        "free_gb": round(report.free_gb, 1),
        "total_gb": round(report.total_gb, 1),
        "entries": entries,
        "complete": report.complete,
        "stop_reason": report.stop_reason,
        "scanned": report.entries_scanned,
        "note": "Read-only. The next step is a command you choose, not something this already did.",
    }
