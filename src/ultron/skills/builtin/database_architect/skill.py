"""Read a schema, name the problems. Never migrates."""
from __future__ import annotations

from typing import Any, Dict

from ultron import dbcheck
from ultron.permissions import require


def execute(path: str = "", **_: Any) -> Dict[str, Any]:
    require("files.read")
    if not path:
        return {"error": "brak ścieżki do pliku bazy"}
    try:
        return dbcheck.check(path)
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # a corrupt file must say so, not raise through the skill
        return {"error": f"{type(exc).__name__}: {exc}"}
