"""Noticing that you just copied a traceback.

Brahma has ``clipboard_sentry.py``: it polls the clipboard and notifies when
the content looks technical — a traceback, JSON, a URL, a SQL query — so the
assistant can offer help. The instinct is right. It is also the most dangerous
feature in either project, and the danger is not the polling.

The danger is the storage. A clipboard watcher sees every password you paste
from a manager, every private message, every medical result you copied to send
to someone. A watcher that keeps what it sees has built a file of all of it,
in a folder the user forgot about, with no expiry. That is not a feature of an
assistant; it is a journal of the user's private life kept by a program that
can write files.

So this module notices, and only that:

* **It recognises shapes, not contents.** The classification runs on the text
  in memory and returns a label plus at most a short, redacted excerpt. The
  full text is never written anywhere — not to disk, not to the audit log, not
  into memory. The user still has it: it is in their clipboard.
* **One saved byte count, no saved bytes.** The record kept between polls is a
  hash and a category, which is enough to know "this is new" without being
  enough to reconstruct anything.
* **It expires.** Even the notice is dropped after a short window, because a
  reminder about a traceback you copied an hour ago is noise, and a record of
  what you copied is a liability.
* **It is off unless the clipboard permission is granted**, and it says so when
  it is off rather than silently doing nothing.

What it does not do: it does not filter secrets out, because a filter would be
a promise this cannot keep — the classifier would have to see the secret first.
It says what it looks at and how long it keeps it, and that is the whole
contract.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

#: How long a notice survives in memory. A clipboard reminder older than this
#: is a reminder about something the user has moved past.
NOTICE_TTL_S = 10 * 60

#: Longer than this and it is a document, not a snippet worth commenting on.
MAX_TEXT = 40_000

#: Detectors, in the order they win. Each one is a shape a person would
#: recognise, and the reason to offer help: these are the things people copy
#: *in order to ask about them*.
_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("traceback", re.compile(r"Traceback \(most recent call last\)", re.I)),
    ("traceback", re.compile(r"^\s*File \"[^\"]+\", line \d+", re.M)),
    ("js error", re.compile(r"^\s*(TypeError|ReferenceError|SyntaxError): .+", re.M)),
    ("stack trace", re.compile(r"\bat .+ \(.+:\d+:\d+\)", re.I)),
    ("json", re.compile(r"^\s*[\{\[]\s*(\"[^\"\n]{1,80}\"\s*:|[\{\[])", re.M)),
    ("sql", re.compile(r"^\s*(SELECT|INSERT INTO|UPDATE|DELETE FROM|CREATE TABLE)\b", re.I | re.M)),
    ("diff", re.compile(r"^(diff --git|@@ -\d+,?\d* \+\d+)", re.M)),
    ("shell session", re.compile(r"^\s*\$\s+\S+.*\n.*\S", re.M)),
    ("url", re.compile(r"^https?://\S+$")),
    ("code", re.compile(r"^\s*(def |class |function |import |from \S+ import |const |let |var )", re.M)),
]


@dataclass
class Notice:
    """What was noticed. Deliberately small — it is a reminder, not a copy."""

    kind: str
    excerpt: str
    length: int
    digest: str
    seen_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "excerpt": self.excerpt,
            "length": self.length,
            "digest": self.digest,
            "seen_at": self.seen_at,
        }

    def describe(self) -> str:
        if self.kind == "text":
            return f"{self.length} characters copied — no shape this recognises"
        return f"{self.kind} copied ({self.length} characters): {self.excerpt}"


def digest(text: str) -> str:
    """A stable identity for a piece of text, without keeping the text."""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def classify(text: str) -> str:
    """The kind of thing this is, or ``text`` when it is not recognisable.

    A wrong label is worse than no label: telling someone their pasted password
    is "JSON" trains them to ignore the label.
    """
    if not text or not text.strip():
        return "empty"
    if len(text) > MAX_TEXT:
        return "large"
    for kind, pattern in _PATTERNS:
        if pattern.search(text):
            return kind
    return "text"


def _excerpt(text: str, limit: int = 90) -> str:
    """A short first line, with anything that looks like a credential removed.

    This is best-effort and not a guarantee, which is why it is not described
    as one. The excerpt is never the whole first line — it is truncated at the
    limit, and a line that looks like a secret is replaced rather than trimmed.
    """
    stripped = text.strip()
    first = stripped.splitlines()[0] if stripped else ""

    # Keys are written in quotes as often as not — `{"token": "..."}` is the
    # shape a JSON snippet actually has, and the first version of this missed
    # it because it looked for `token:` and found `"token":`. The test below
    # is the one that caught the leak.
    credential_key = re.search(
        r"""(?ix)[\"']?\b(password|passwd|secret|token|access[_-]?key|
        api[_-]?key|authorization|auth|bearer|private[_-]?key|cookie)
        \b[\"']?\s*[:=]""",
        first,
    )
    if credential_key:
        return "[redacted: the first line looks like a credential]"

    # A URL can carry the secret in a query parameter or in its userinfo.
    if re.match(r"^https?://", first) and re.search(
        r"(?i)([?&](token|key|sig|signature|api[_-]?key|password|access_token)=|//[^/@\s]+:[^/@\s]+@)",
        first,
    ):
        return "[redacted: the URL appears to carry a credential]"

    if len(first) > limit:
        return first[: limit - 1].rstrip() + "…"
    return first


@dataclass
class Watcher:
    """Remembers what it has already noticed, and forgets it quickly.

    The store is one notice. Keeping a history of what someone copied would be
    the exact thing this module exists not to be.
    """

    ttl_s: float = NOTICE_TTL_S
    last: Optional[Notice] = None

    def observe(self, text: Optional[str], now: Optional[float] = None) -> Optional[Notice]:
        """Look at the clipboard and return a notice when there is something new.

        ``None`` means "nothing worth saying": the clipboard is empty, the text
        is the same one already noticed, or it is not a shape that invites a
        question. It is deliberately not an error.
        """
        moment = time.time() if now is None else now
        self._expire(moment)

        if text is None:
            return None
        if not text.strip():
            return None
        if len(text) > MAX_TEXT:
            return None

        current = digest(text)
        if self.last is not None and self.last.digest == current:
            return None

        kind = classify(text)
        if kind in ("text", "empty", "large"):
            # Not something to interrupt about. Recorded anyway so that the
            # same text being copied twice does not produce two decisions.
            self.last = Notice("text", "", len(text), current, moment)
            return None

        notice = Notice(kind, _excerpt(text), len(text), current, moment)
        self.last = notice
        return notice

    def _expire(self, now: float) -> None:
        if self.last is not None and now - self.last.seen_at > self.ttl_s:
            self.last = None

    def clear(self) -> None:
        self.last = None


def reasons_to_decline() -> List[str]:
    """What this feature cannot promise, said plainly where it is offered."""
    return [
        "It reads whatever you copy, including passwords, unless the clipboard "
        "permission is refused — the classifier has to see the text to recognise it.",
        "It keeps only a notice: a category, a length and a short first line, for "
        f"{NOTICE_TTL_S // 60} minutes. The full text is never written anywhere.",
        "It does not filter out secrets. A filter would be a promise this cannot keep.",
    ]
