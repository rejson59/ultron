"""Read the history; never rewrite it. A tool that can amend can lose work."""
from __future__ import annotations

from typing import Any, Dict

from ultron import githistory
from ultron.permissions import require


def execute(count: int = 20, commit: str = "", range: str = "", root: str = "", **_: Any) -> Dict[str, Any]:
    require("files.read")
    where = root or "."
    if commit:
        history = githistory.check_commit(where, commit)
    else:
        history = githistory.read_history(where, count=max(1, min(int(count or 20), 200)), rev_range=range)
    payload = history.to_dict()
    payload["advice"] = githistory.advise(history)
    return payload
