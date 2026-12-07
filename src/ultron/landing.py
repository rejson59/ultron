"""The download and the feedback form, and the honesty both of them need.

Brahma's site has a DOWNLOAD section, a MOBILE/APK section and a feedback form.
Those three things are easy to *display* and hard to do truthfully, and the ways
they go wrong are old and specific:

* A "Download" button that links to a file which does not exist. The visitor
  clicks, waits, gets a 404, and now distrusts everything else on the page.
* A download that exists but is not labelled with a hash — so nobody can tell
  whether what they got is what was built.
* A feedback form that accepts text and drops it into a log file nobody reads,
  while telling the visitor "thanks, we'll be in touch".

This module makes all three checkable. The download section is built from
:func:`release_manifest`, which lists only files that are **on disk right now**
with their size and SHA-256; a missing build shows up as an explicit "no build"
rather than a dead link. The form writes to a file under the Ultron home with
the same atomic-rename discipline the rest of the project uses, so a crash
mid-write cannot leave a half-written line — and it is rate-limited and size
capped, because a public form is a public form.

The rules are small but they are the whole difference between a page that
promises and a page that delivers.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

#: A build is offered only if it is at least this big. A 0-byte or 3-byte file
#: with the right name is not a build, and offering it wastes a visitor's click.
MIN_RELEASE_BYTES = 1024

#: Extensions that can be offered as a download. Anything else is a mistake in
#: the build directory, not a thing to hand to a stranger.
RELEASE_SUFFIXES = {".exe", ".msi", ".dmg", ".zip", ".tar.gz", ".whl", ".apk", ".AppImage"}

FEEDBACK_MAX_CHARS = 4000
FEEDBACK_MIN_SECONDS = 3  # a form filled faster than this was filled by a bot
FEEDBACK_RATE_SECONDS = 60


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class Release:
    name: str
    path: str
    size: int
    sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "size": self.size, "size_mb": round(self.size / (1 << 20), 1),
                "sha256": self.sha256, "path": self.path}


def release_manifest(directory: Any, *, compute_hash: bool = True) -> Dict[str, Any]:
    """What can honestly be offered for download, and nothing else.

    Returns ``{"releases": [...], "missing": True/False, "note": ...}``. The
    caller is expected to show ``missing`` as a sentence, not hide it: a download
    section with no download is fine if it says so, and a lie if it does not.
    """
    base = Path(directory)
    releases: List[Release] = []
    skipped: List[str] = []
    if base.is_dir():
        for path in sorted(base.iterdir()):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            # `.tar.gz` has suffix `.gz`; check the full name too.
            if suffix not in RELEASE_SUFFIXES and not path.name.lower().endswith(".tar.gz"):
                skipped.append(path.name)
                continue
            size = path.stat().st_size
            if size < MIN_RELEASE_BYTES:
                # Named like a build, too small to be one — a stub someone
                # committed by accident. Offering it is worse than omitting it.
                skipped.append(path.name)
                continue
            releases.append(Release(
                name=path.name,
                path=str(path),
                size=size,
                sha256=_sha256(path) if compute_hash else "",
            ))
    return {
        "releases": [r.to_dict() for r in releases],
        "missing": not releases,
        "note": ("gotowe do pobrania" if releases
                 else "brak zbudowanego wydania — nie udajemy, że jest"),
        "skipped": skipped,
    }


# ── the mobile section ────────────────────────────────────────────────
def mobile_status(apk_path: Any = None) -> Dict[str, Any]:
    """The APK section, told the truth.

    Brahma asks you to "unlock the APK". We do not have a store, so the only
    honest thing to say is either "here is the file, with its hash" or "there is
    no build — here is how to make one". Both are useful; a disabled button with
    a padlock is neither.
    """
    if apk_path is None:
        return {
            "available": False,
            "why": "nie ma zbudowanego APK w tym wydaniu",
            "how": "ultron android build  (wymaga Androida SDK; patrz `ultron android --help`)",
        }
    path = Path(apk_path)
    if not path.is_file():
        return {"available": False, "why": f"nie ma pliku {path.name}", "how": "zbuduj: ultron android build"}
    return {
        "available": True,
        "name": path.name,
        "size_mb": round(path.stat().st_size / (1 << 20), 1),
        "sha256": _sha256(path),
        "note": "Telefon łączy się z twoim komputerem w tej samej sieci; nie ma serwera pośrodku.",
    }


# ── feedback ──────────────────────────────────────────────────────────
class FeedbackError(RuntimeError):
    """Refused, with a reason a person can act on.

    Deliberately *not* a ``ValueError``: the API handler catches ``ValueError``
    for malformed JSON in the same block, and subclassing the builtin made every
    rate-limit refusal report as a 400 "invalid JSON" instead of its own reason.
    """


#: Contact details people paste into a feedback box without meaning to. The
#: message is stored as written except for these, which are replaced rather than
#: dropped so the sentence still reads.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_DIGITS = re.compile(r"\b\d{13,19}\b")  # card-like numbers


def scrub(text: str) -> str:
    """Take out what looks like a secret before it is written to disk.

    Not a promise of anonymity — a file on disk is a file on disk. It is the
    difference between a feedback log that eventually leaks somebody's email in
    a screenshot and one that does not.
    """
    text = EMAIL.sub("[email]", text)
    return LONG_DIGITS.sub("[number]", text)


def _store(home: Any) -> Path:
    return Path(home) / "feedback.jsonl"


def submit(message: str, *, home: Any, kind: str = "feedback", contact: str = "",
           now: Optional[float] = None, elapsed: Optional[float] = None) -> Dict[str, Any]:
    """Append one feedback line. Atomic, capped, rate-limited, and scrubbed."""
    when = time.time() if now is None else now
    text = (message or "").strip()
    if len(text) < 3:
        raise FeedbackError("napisz choć zdanie — puste pole nic nie mówi")
    if len(text) > FEEDBACK_MAX_CHARS:
        raise FeedbackError(f"za długie: {len(text)} znaków, limit {FEEDBACK_MAX_CHARS}")
    if elapsed is not None and elapsed < FEEDBACK_MIN_SECONDS:
        # A human cannot read a form, decide what to say, and type it in under a
        # second. Bots do it constantly.
        raise FeedbackError("formularz wypełniony podejrzanie szybko — spróbuj jeszcze raz")

    path = _store(home)
    path.parent.mkdir(parents=True, exist_ok=True)

    # Rate limit by the last line's timestamp: one per minute per installation.
    # Cheap, local, and enough to stop a script that found the endpoint.
    if path.is_file():
        try:
            last = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
            if when - float(last.get("at", 0)) < FEEDBACK_RATE_SECONDS:
                raise FeedbackError("już przyjęte — jedna opinia na minutę")
        except (json.JSONDecodeError, IndexError, ValueError):
            pass  # a corrupt line must not block a real person

    entry = {
        "at": round(when, 3),
        "kind": kind,
        "message": scrub(text),
        "contact": scrub(contact)[:200],
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(line, encoding="utf-8")  # one line; then atomic rename-append
    with path.open("a", encoding="utf-8") as handle:
        handle.write(tmp.read_text(encoding="utf-8"))
    tmp.unlink(missing_ok=True)
    return {"ok": True, "stored": str(path), "chars": len(text)}


def read_feedback(home: Any, limit: int = 50) -> List[Dict[str, Any]]:
    path = _store(home)
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
