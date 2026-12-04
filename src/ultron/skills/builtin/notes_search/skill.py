"""Search Ultron's long-term memory from inside a skill."""
from __future__ import annotations

from typing import Any, Dict

from ultron.memory import Memory
from ultron.permissions import require


def execute(query: str = "", limit: int = 8, **_: Any) -> Dict[str, Any]:
    require("files.read")
    if not query.strip():
        return {"error": "query is required"}
    memory = Memory()
    hits = memory.recall(query, limit=max(1, int(limit)))
    return {"query": query, "count": len(hits), "memories": hits, "rules": memory.rules()}
