"""Generate, then prove: the report is the checks, not the file list."""
from __future__ import annotations

from typing import Any, Dict

from ultron import scaffold
from ultron.permissions import require


def execute(name: str = "", template: str = "api", path: str = ".",
            **_: Any) -> Dict[str, Any]:
    require("files.write")
    if not name:
        return {"error": "brak nazwy projektu"}
    try:
        return scaffold.build(name, template, path)
    except scaffold.ScaffoldError as exc:
        return {"error": str(exc)}
