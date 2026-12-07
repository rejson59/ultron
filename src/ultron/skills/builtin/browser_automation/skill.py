"""A form in, an action out. Inspect before sending."""
from __future__ import annotations

from typing import Any, Dict

from ultron import browser
from ultron.permissions import require


def execute(url: str = "", goal: str = "", values: Dict[str, str] | None = None,
            send: bool = False, **_: Any) -> Dict[str, Any]:
    require("network.read")
    if not url:
        return {"error": "no url"}
    try:
        if not goal:
            state = browser.open_page(url)
            return state.to_dict()
        return browser.run(url, goal, values=values or {}, send=bool(send))
    except browser.BrowserError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # scraper errors travel under their own type
        return {"error": f"{type(exc).__name__}: {exc}"}
