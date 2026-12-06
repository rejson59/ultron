"""Leaked credentials: find them, never print them, say what to do first."""
from __future__ import annotations

from typing import Any, Dict

from ultron import secretscan
from ultron.permissions import require


def execute(path: str = "", max_files: int = 4000, **_: Any) -> Dict[str, Any]:
    require("files.read")
    report = secretscan.scan(path or ".", max_files=max(1, min(int(max_files or 4000), 20000)))
    payload = report.to_dict()
    payload["advice"] = secretscan.advise(report)
    return payload
