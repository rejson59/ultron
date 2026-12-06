"""Measure the router — the path every message takes — and say where the time goes."""
from __future__ import annotations

from typing import Any, Dict

from ultron import perf, router
from ultron.permissions import require

DEFAULT_MESSAGE = "co zajmuje dysk"


def execute(mode: str = "profile", top: int = 8, message: str = "", **_: Any) -> Dict[str, Any]:
    require("files.read")
    text = message or DEFAULT_MESSAGE
    limit = max(1, min(int(top or 8), 50))

    if mode == "memory":
        return perf.memory_of(router.route, text).to_dict()
    if mode == "scaling":
        def many(n: int) -> None:
            for _ in range(n):
                router.route(text)

        return perf.scaling(many, 200, 800, repeat=2).to_dict()

    profile = perf.profile_callable(router.route, text, top=limit)
    payload = profile.to_dict()
    payload["advice"] = perf.advise(profile)
    return payload
