"""A code review that reports only what it can point at a line."""
from __future__ import annotations

from typing import Any, Dict

from ultron import codereview
from ultron.permissions import require


def execute(path: str = "", diff: bool = False, **_: Any) -> Dict[str, Any]:
    require("files.read")
    review = codereview.review_paths([path or "."])
    if diff:
        change = codereview.review_change(path or ".")
        review.findings.extend(change.findings)
        review.files_reviewed += change.files_reviewed
        review.skipped.extend(change.skipped)
    payload = review.to_dict()
    payload["files_reviewed"] = review.files_reviewed
    return payload
