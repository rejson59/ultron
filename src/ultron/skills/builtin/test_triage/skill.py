"""Run the tests, then diagnose rather than dump."""
from __future__ import annotations

import subprocess
import sys
from typing import Any, Dict

from ultron import triage
from ultron.permissions import require

DEFAULT = f"{sys.executable} -m pytest -q"


def _run(command: str) -> subprocess.CompletedProcess:
    return subprocess.run(command, shell=True, capture_output=True, text=True, timeout=1800)


def execute(command: str = "", rerun: bool = False, **_: Any) -> Dict[str, Any]:
    require("files.read")
    command = command or DEFAULT
    first = _run(command)
    report = triage.parse(first.stdout + first.stderr, first.returncode)
    if rerun and report.failures:
        second = _run(command)
        report = triage.merge_first_and_second(
            triage.parse(first.stdout + first.stderr, first.returncode),
            triage.parse(second.stdout + second.stderr, second.returncode),
        )
    payload = report.to_dict()
    payload["command"] = command
    payload["advice"] = triage.advise(report)
    return payload
