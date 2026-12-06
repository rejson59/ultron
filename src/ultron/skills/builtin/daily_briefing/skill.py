"""The briefing, as a skill: assembled from local truth, never guessed."""
from __future__ import annotations

from typing import Any, Dict

from ultron import briefing
from ultron.permissions import require


def execute(spoken: bool = False, **_: Any) -> Dict[str, Any]:
    require("files.read")
    built = briefing.build()
    payload = built.to_dict()
    payload["spoken"] = briefing.spoken(built)
    payload["mode"] = "spoken" if spoken else "written"
    return payload
