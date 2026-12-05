"""Fill the numbers on the landing page that can be counted instead of typed.

A page that says "156 automated tests" when there are 595 is not a stale
detail, it is a false statement about the project printed in the place a
visitor looks for evidence. The fix is not to remember to update it — it is to
stop typing it.

index.html carries @@TESTS@@ wherever the count belongs. This script counts
the tests by asking pytest to collect them, and replaces the placeholder in the
copy it is given. The page in git keeps the placeholder so the diff stays
readable and no one has to trust a number in a commit.

    python tools/stamp_site.py site/index.html
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

PLACEHOLDER = "@@TESTS@@"


def count_tests(root: Path) -> int:
    """How many tests pytest can collect, right now.

    Collection, not execution: this runs before the deploy, and a full run
    already happened in the test job. If collection fails the deploy stops —
    a page that guesses is worse than a deploy that does not happen.
    """
    report = Path(tempfile.mkstemp(suffix=".txt")[1])
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
            cwd=str(root), capture_output=True, text=True, timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"could not count the tests: {exc}") from exc

    # pytest -q --collect-only prints "<file path>: <n>" per file and a total
    # line only in some versions, so sum the per-file counts instead of
    # parsing a summary that may not be there.
    total = 0
    found = False
    for line in proc.stdout.splitlines() + proc.stderr.splitlines():
        match = re.match(r"^(tests/\S+|tools/\S+):\s+(\d+)$", line.strip())
        if match:
            total += int(match.group(2))
            found = True
    if not found:
        # Collection working but printing nothing is the dangerous case: it
        # would put zero on the page and be believed.
        raise SystemExit(
            "pytest collected nothing recognisable; refusing to write a number\n"
            + (proc.stdout or "")[-2000:]
        )
    report.unlink(missing_ok=True)
    return total


def stamp(path: Path, count: int) -> bool:
    """Replace the placeholder in one file. Returns whether it changed."""
    text = path.read_text(encoding="utf-8")
    if PLACEHOLDER not in text:
        return False
    path.write_text(text.replace(PLACEHOLDER, f"{count:,}".replace(",", "")), encoding="utf-8")
    return True


def main(argv: list[str]) -> int:
    targets = [Path(a) for a in argv[1:]] or [Path("site/index.html")]
    missing = [t for t in targets if not t.is_file()]
    if missing:
        print(f"no such file: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2
    count = count_tests(Path.cwd())
    changed = sum(stamp(t, count) for t in targets)
    print(f"stamped {count} tests into {changed} file(s)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
