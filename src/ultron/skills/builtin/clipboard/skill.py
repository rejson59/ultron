"""Cross-platform clipboard access without adding a dependency."""
from __future__ import annotations

import shutil
import subprocess
import sys
from typing import Any, Dict

from ultron.permissions import require


def _read() -> str:
    if sys.platform == "win32":
        return subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                              capture_output=True, text=True, timeout=15,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    if sys.platform == "darwin":
        return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=10).stdout
    for tool in (["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "-b"]):
        if shutil.which(tool[0]):
            return subprocess.run(tool, capture_output=True, text=True, timeout=10).stdout
    return ""


def _write(text: str) -> bool:
    if sys.platform == "win32":
        subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard", "-Value", text],
                       timeout=15, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    if sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text, text=True, timeout=10, check=True)
        return True
    for tool in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-b", "-i"]):
        if shutil.which(tool[0]):
            subprocess.run(tool, input=text, text=True, timeout=10, check=True)
            return True
    return False


def execute(action: str = "read", text: str = "", **_: Any) -> Dict[str, Any]:
    require("clipboard")
    if (action or "read").lower() == "write":
        ok = _write(text)
        return {"ok": ok, "chars": len(text)} if ok else {"error": "no clipboard tool available"}
    content = _read()
    return {"chars": len(content), "text": content[:20000], "truncated": len(content) > 20000}
