"""Write or append a text file, keeping a backup of what it replaces."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict

from ultron.permissions import require


def execute(path: str = "", content: str = "", mode: str = "write", **_: Any) -> Dict[str, Any]:
    require("files.write")
    target = Path(path).expanduser()
    if target.is_dir():
        return {"error": f"{target} is a directory"}
    target.parent.mkdir(parents=True, exist_ok=True)

    backup = None
    if target.exists() and mode != "append":
        backup = target.with_suffix(target.suffix + f".bak-{int(time.time())}")
        backup.write_bytes(target.read_bytes())

    if mode == "append":
        with target.open("a", encoding="utf-8") as handle:
            handle.write(content)
    else:
        target.write_text(content, encoding="utf-8")

    return {
        "path": str(target),
        "bytes": target.stat().st_size,
        "mode": mode,
        "backup": str(backup) if backup else None,
    }
