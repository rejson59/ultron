"""Reversing what was just done, without asking permission first.

The problem this solves is not technical. An assistant mishears, moves the file,
and says "sorry" — but the file is already somewhere else. The obvious fix is to
confirm before every action, and it is worse: each confirmation is a round trip,
and nobody keeps using an assistant that asks whether it may lower the volume.

So the rule is: **act, remember how to reverse it, and let the user say undo.**

Only the action knows what its inverse is — the reverse of "move A to B" is
"move B to A", and nothing central can work that out. What is central, and what
this module provides, is the stack: ordering, a depth limit, thread safety, and
a description a person can read before choosing.

Deliberately small. Pushing an entry is a list append behind a lock and costs
microseconds; nothing here runs until someone asks to undo, so it cannot make
the assistant slower.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# Roughly "this conversation": far enough back to catch a mistake noticed a few
# commands later, short enough that closures holding file contents cannot grow
# without bound.
MAX_DEPTH = 12


@dataclass
class Entry:
    label: str
    undo: Callable[[], str]
    at: float = field(default_factory=time.monotonic)
    permission: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "at": self.at,
            "permission": self.permission,
            "age_s": round(time.monotonic() - self.at, 1),
        }


_stack: List[Entry] = []
_lock = threading.Lock()


class UndoError(RuntimeError):
    """The reversal was attempted and failed — the message says how."""


def push(label: str, undo: Callable[[], str], *, permission: str = "") -> None:
    """Record that ``label`` just happened and ``undo()`` reverses it.

    Never raises. A failure to register an undo must not take down the action
    that has already succeeded — the user would then have a completed change
    *and* an error, which is strictly worse than a missing undo entry.
    """
    if not callable(undo):
        return
    try:
        with _lock:
            _stack.append(Entry(label=str(label)[:140], undo=undo, permission=permission))
            # Drop the oldest rather than refusing the newest: the recent past
            # is what people ask to undo.
            del _stack[:-MAX_DEPTH]
    except Exception:
        logger.exception("could not register undo for %r", label)


def can_undo() -> bool:
    with _lock:
        return bool(_stack)


def peek() -> Optional[Dict[str, Any]]:
    """What `undo` would reverse, without reversing it."""
    with _lock:
        return _stack[-1].to_dict() if _stack else None


def history(limit: int = MAX_DEPTH) -> List[Dict[str, Any]]:
    with _lock:
        return [entry.to_dict() for entry in _stack[-limit:]][::-1]


def clear() -> int:
    with _lock:
        count = len(_stack)
        _stack.clear()
        return count


def undo(steps: int = 1) -> Dict[str, Any]:
    """Reverse the most recent ``steps`` actions, newest first.

    Stops at the first failure rather than continuing blindly: if the newest
    reversal did not work, applying older ones can leave a state nobody chose.
    """
    results: List[Dict[str, Any]] = []
    for _ in range(max(1, int(steps))):
        with _lock:
            if not _stack:
                break
            entry = _stack.pop()
        try:
            message = entry.undo()
            results.append({"label": entry.label, "ok": True, "result": str(message)[:200]})
            logger.info("undid %r: %s", entry.label, message)
        except Exception as exc:
            logger.warning("undoing %r failed: %s", entry.label, exc)
            results.append({"label": entry.label, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]})
            break
    return {
        "ok": all(item["ok"] for item in results) if results else False,
        "undone": results,
        "remaining": len(history()),
        "empty": not results,
    }


# ── helpers for the actions themselves ────────────────────────────────
def reversible_file_replace(path: Any, new_content: str) -> Optional[str]:
    """Write ``new_content`` to ``path`` and register the restore.

    Returns the previous content if there was one, so a caller can mention it.
    This is the shape most actions should use: do the thing, then hand back the
    inverse.
    """
    from pathlib import Path

    target = Path(path)
    previous = target.read_text(encoding="utf-8") if target.is_file() else None

    def restore() -> str:
        if previous is None:
            if target.exists():
                target.unlink()
                return f"usunięto {target.name} (wcześniej nie istniał)"
            return "nie było czego cofać"
        target.write_text(previous, encoding="utf-8")
        return f"przywrócono poprzednią treść {target.name}"

    target.write_text(new_content, encoding="utf-8")
    push(f"zapisano {target.name}", restore, permission="files.write")
    return previous
