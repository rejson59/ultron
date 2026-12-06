"""Put a real briefing on the landing page, generated from a real calendar.

The page says "here is what tomorrow morning looks like". If that were typed by
hand it would be a screenshot of a promise; instead this runs the same
``ultron.briefing.build`` the program runs, against a scratch home containing
two events, and stamps the output between markers. A test compares the checked-in
copy with a fresh build, so the section cannot drift from the code it describes.

    python tools/stamp_briefing.py site/index.html
"""

from __future__ import annotations

import html
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List

MARKER_START = "<!-- BRIEFING:BEGIN -->"
MARKER_END = "<!-- BRIEFING:END -->"

#: The demo's clock. Fixed so the page does not change on every build — a diff
#: on every deploy because the hour moved is a diff nobody reads.
DEMO_NOW = datetime(2026, 12, 4, 8, 15)

#: The two events. They are examples, not claims about the user's day, and the
#: caption says so.
DEMO_EVENTS = [
    ("Codzienny przegląd kodu", 2),
    ("Lekarz", 9),
]

#: Disk readings in the demo are pinned. The page is checked in, so a measured
#: value would change on every build and on every machine (91% here, 92% in the
#: test run) — a diff nobody can review, about a number that is true of the
#: build machine and not of the reader's. The live figure belongs in the app,
#: where it is measured at the moment it is read. The caption says this is an
#: example, and pinning it is what makes that caption honest.
PINNED_DISK = {"free_gb": 168.4, "total_gb": 512.0}


def _pin_disk(briefing_module) -> Callable[[], None]:
    """Replace the disk probe for the demo build, and hand back a restore.

    ``shutil`` is one module shared by the whole process: patching an attribute
    on it and walking away leaks into every later caller, which is exactly what
    happened — the page build left a two-field fake in place and broke
    ``ultron.system`` in the same test run. The caller must undo it, and the
    undo runs in a ``finally``.
    """
    original = briefing_module.shutil.disk_usage
    free_bytes = int(PINNED_DISK["free_gb"] * 2**30)
    total_bytes = int(PINNED_DISK["total_gb"] * 2**30)

    class _Usage:
        free = free_bytes
        total = total_bytes
        used = total_bytes - free_bytes

    def fake_disk_usage(_path):
        return _Usage()

    briefing_module.shutil.disk_usage = fake_disk_usage

    def restore() -> None:
        briefing_module.shutil.disk_usage = original

    return restore


def build_payload() -> Dict[str, Any]:
    """Run the real briefing against a throwaway home and return what it said."""
    with tempfile.TemporaryDirectory(prefix="ultron-briefing-") as home:
        previous = os.environ.get("ULTRON_HOME")
        os.environ["ULTRON_HOME"] = home
        try:
            # Import after the environment is set: `paths` is read at call time,
            # but permissions and the calendar both resolve through it.
            from ultron import briefing, calendar_store, permissions

            restore_disk = _pin_disk(briefing)

            for permission in ("files.read", "files.write", "system.read"):
                try:
                    permissions.store().grant(permission)
                except KeyError:
                    pass
            for title, hours in DEMO_EVENTS:
                calendar_store.add(title, (DEMO_NOW + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M"))

            built = briefing.build(now=DEMO_NOW)
            return {
                "greeting": built.greeting,
                "sections": [s.to_dict() for s in built.sections],
                "complete": built.complete,
                "spoken": briefing.spoken(built),
            }
        finally:
            restore_disk()
            if previous is None:
                os.environ.pop("ULTRON_HOME", None)
            else:
                os.environ["ULTRON_HOME"] = previous


def render(payload: Dict[str, Any]) -> str:
    cards: List[str] = []
    for section in payload["sections"]:
        if section["empty"] and not section["failed"]:
            continue
        lines = "".join(
            f"<li>{html.escape(line)}</li>" for line in section["lines"]
        )
        state = " failed" if section["failed"] else ""
        cards.append(
            f'      <div class="brief-card reveal{state}">\n'
            f'        <div class="brief-head"><b>{html.escape(section["title"])}</b>'
            f'<code>{html.escape(section["source"])}</code></div>\n'
            f"        <ul>{lines}</ul>\n"
            f"      </div>"
        )
    return (
        f"{MARKER_START}\n"
        f'    <div class="brief reveal">\n'
        f'      <p class="brief-greeting">{html.escape(payload["greeting"])}</p>\n'
        f'      <div class="brief-grid">\n' + "\n".join(cards) + "\n      </div>\n"
        f'      <p class="brief-spoken"><span data-en="Read aloud:" data-pl="Czytane na głos:">Read aloud:</span> '
        f'<em>{html.escape(payload["spoken"])}</em></p>\n'
        f"    </div>\n"
        f"{MARKER_END}"
    )


def stamp(page: Path) -> bool:
    text = page.read_text(encoding="utf-8")
    if MARKER_START not in text or MARKER_END not in text:
        raise SystemExit(f"{page} has no {MARKER_START} … {MARKER_END} block")
    head, rest = text.split(MARKER_START, 1)
    _, tail = rest.split(MARKER_END, 1)
    page.write_text(head + render(build_payload()) + tail, encoding="utf-8")
    return True


def main(argv: List[str]) -> int:
    targets = [Path(a) for a in argv[1:]] or [Path("site/index.html")]
    for target in targets:
        if not target.is_file():
            print(f"no such file: {target}", file=sys.stderr)
            return 2
        stamp(target)
        print(f"briefing stamped into {target}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
