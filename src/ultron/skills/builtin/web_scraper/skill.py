"""One page, or a shallow crawl. Text, not markup."""
from __future__ import annotations

from typing import Any, Dict

from ultron import scraper
from ultron.permissions import require


def execute(url: str = "", selector: str = "", fields: Dict[str, str] | None = None,
            depth: int = 0, **_: Any) -> Dict[str, Any]:
    require("network.read")
    if not url:
        return {"error": "no url"}
    try:
        if depth and depth > 0:
            pages = scraper.crawl(url, depth=int(depth), limit=5)
            return {"pages": [p.to_dict() for p in pages], "count": len(pages)}
        page = scraper.scrape(url, selector=selector or "", include_html=bool(fields))
        payload = page.to_dict()
        if fields:
            payload["fields"] = scraper.extract_fields(page.html, fields)
        return payload
    except scraper.ScrapeError as exc:
        return {"error": str(exc)}
