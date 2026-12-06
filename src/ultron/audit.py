"""Append-only audit trail.

Every irreversible-ish action Ultron takes on itself — writing a skill,
applying a patch, rolling one back, invoking the reverse-engineering arm —
lands here as one JSON line. The trail is the primary defence against a
self-modifying system quietly mutating its own behaviour.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List

from .paths import audit_log_path

logger = logging.getLogger(__name__)

_MAX_LIST = 500


def record(event: str, **fields: Any) -> None:
    """Append one event to the audit log. Never raises."""
    path: Path = audit_log_path()
    entry = {"ts": time.time(), "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event, **fields}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:
        # An audit log that drops an entry without a word is worse than no audit
        # log: the absence of a record then means "nothing happened" and
        # "the disk was full" at the same time. Writing is best-effort — it must
        # never break the operation being audited — so the failure goes to the
        # process log and to stderr, which is where a person will see it.
        logger.warning("audit entry dropped (%s): %s", event, exc)


def tail(limit: int = 50) -> List[Dict[str, Any]]:
    """Return the most recent audit entries (chronological order)."""
    path = audit_log_path()
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except Exception:
        return []
    entries: List[Dict[str, Any]] = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except Exception:
            continue
    return entries
