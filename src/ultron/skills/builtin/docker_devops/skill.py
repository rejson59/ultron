"""Read the files. Never run docker."""
from __future__ import annotations

from typing import Any, Dict

from ultron import dockercheck
from ultron.permissions import require


def execute(path: str = "", **_: Any) -> Dict[str, Any]:
    require("files.read")
    if not path:
        return {"error": "brak ścieżki"}
    try:
        return dockercheck.audit(path)
    except FileNotFoundError as exc:
        return {"error": str(exc)}
