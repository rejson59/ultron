"""Answer from a contract. Nothing is guessed outside it."""
from __future__ import annotations

from typing import Any, Dict

from ultron import apimock
from ultron.permissions import require


def execute(contract: str, path: str, method: str = "GET", **_: Any) -> Dict[str, Any]:
    require("files.read")
    routes = apimock.load_contract(contract)
    mock = apimock.MockAPI(routes)
    reply = mock.handle(method, path)
    return {
        "status": reply.status,
        "body": reply.body,
        "headers": reply.headers,
        "routes": [r.to_dict() for r in routes],
        "unused": mock.unused(),
    }
