#!/usr/bin/env python3
"""Launch the Ultron desktop app from a source checkout (no install needed).

    python scripts/run_gui.py

Equivalent to ``pip install -e '.[gui]'`` then ``ultron gui``.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from ultron.gui.app import run  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(run())
