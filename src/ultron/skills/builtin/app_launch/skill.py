"""Launch applications, URLs and folders across the three desktop platforms."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from ultron.permissions import require


def _candidates(target: str, args: str) -> List[List[str]]:
    extra = args.split() if args else []
    if sys.platform == "win32":
        entry = ["cmd", "/c", "start", "", target]
        if extra:
            entry = ["cmd", "/c", "start", "", target] + extra
        return [entry]
    if sys.platform == "darwin":
        return [["open", "-a", target] + extra, ["open", target]]
    # Linux: let the desktop resolve .desktop names, fall back to the binary.
    return [["gtk-launch", target], [target] + extra]


def execute(target: str = "", args: str = "", **_: Any) -> Dict[str, Any]:
    require("apps.launch")
    target = (target or "").strip()
    if not target:
        return {"error": "nothing to open"}

    # A path on disk: open with the platform's file handler.
    candidate = Path(target).expanduser()
    if candidate.exists():
        opener = {"win32": ["explorer"], "darwin": ["open"]}.get(sys.platform, ["xdg-open"])
        subprocess.Popen(opener + [str(candidate)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"opened": str(candidate), "kind": "path"}

    if target.startswith(("http://", "https://")):
        import webbrowser

        webbrowser.open(target)
        return {"opened": target, "kind": "url"}

    for command in _candidates(target, args):
        if command[0] not in ("cmd", "open", "gtk-launch") and not shutil.which(command[0]):
            continue
        try:
            subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True if os.name != "nt" else False)
            return {"opened": target, "kind": "app", "command": command}
        except OSError as exc:
            last = str(exc)
            continue
    return {"error": f"could not find anything to open {target!r}; try the full path or a URL",
            "detail": locals().get("last")}
