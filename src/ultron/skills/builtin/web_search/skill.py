"""Web search as a skill: cited, or an admission that it could not check."""
from __future__ import annotations

from typing import Any, Dict

from ultron import web_search as search_mod
from ultron.permissions import require


def execute(query: str = "", mode: str = "auto", language: str = "pl", **_: Any) -> Dict[str, Any]:
    require("network.read")
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "podaj czego szukać — np. „co to jest fotosynteza”."}
    try:
        result = search_mod.search(query, language=language or "pl", mode=mode or "auto")
    except search_mod.SearchError as exc:
        # The refusal is the feature: no invented answer, just the reason.
        return {"ok": False, "error": str(exc), "answer": None, "guessed": False}

    result["answer"] = search_mod.answer_text(result, language=language or "pl")
    result["guessed"] = False
    return result
