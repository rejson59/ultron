#!/usr/bin/env python3
"""Run the Ultron CLI from a source checkout (no install needed)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from ultron.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
