"""Inspect and drive windows with whatever the platform provides."""
from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, Dict, List

from ultron.permissions import require


def _windows() -> List[Dict[str, Any]]:
    if sys.platform == "win32":
        script = (
            "Get-Process | Where-Object {$_.MainWindowTitle} | "
            "Select-Object Id,ProcessName,MainWindowTitle | ConvertTo-Json -Compress"
        )
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, text=True, timeout=25,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        try:
            rows = json.loads(out) if out else []
        except json.JSONDecodeError:
            return []
        if isinstance(rows, dict):
            rows = [rows]
        return [{"id": r.get("Id"), "app": r.get("ProcessName"), "title": r.get("MainWindowTitle")} for r in rows]
    if sys.platform == "darwin":
        script = 'tell application "System Events" to get name of every process whose visible is true'
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20).stdout
        return [{"app": name.strip(), "title": name.strip()} for name in out.split(",") if name.strip()]
    out = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=15).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows.append({"id": parts[0], "app": parts[3], "title": parts[3]})
    return rows


def execute(action: str = "list", title: str = "", **_: Any) -> Dict[str, Any]:
    require("apps.control")
    action = (action or "list").lower()
    rows = _windows()
    if action == "list":
        return {"count": len(rows), "windows": rows[:60]}
    if not title:
        return {"error": "title is required for focus/minimise/close", "windows": [r.get("title") for r in rows[:20]]}
    match = next((r for r in rows if title.lower() in str(r.get("title", "")).lower()), None)
    if not match:
        return {"error": f"no window matching {title!r}", "windows": [r.get("title") for r in rows[:20]]}

    if sys.platform == "win32":
        if action == "close":
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Stop-Process -Id {match['id']} -ErrorAction SilentlyContinue"], timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"$w = Get-Process -Id {match['id']}; "
                            f"[void][System.Windows.Forms.SendKeys]::SendWait('%'); "
                            f"(New-Object -ComObject WScript.Shell).AppActivate({match['id']})"],
                           timeout=20, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    elif sys.platform == "darwin":
        script = {
            "focus": f'tell application "{match["app"]}" to activate',
            "minimise": f'tell application "System Events" to set visible of process "{match["app"]}" to false',
            "close": f'tell application "{match["app"]}" to quit',
        }.get(action)
        if script:
            subprocess.run(["osascript", "-e", script], timeout=20, capture_output=True)
    else:
        if action in ("focus", "close"):
            subprocess.run(["wmctrl", "-a", str(match["title"]) if action == "focus" else "-ic", str(match["id"])],
                           timeout=15, capture_output=True)
    result: Dict[str, Any] = {"action": action, "window": match}
    # Closing a window says a process is gone. That is checkable, and the check
    # is the only thing standing between "I closed it" and a window that is
    # still there behind another one. focus/minimise leave no such claim.
    if action == "close" and isinstance(match.get("id"), int):
        result["verify"] = {"gone_pid": match["id"]}
    return result
