"""Write or append a text file, keeping a backup of what it replaces."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict

from ultron import undo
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

    previous: str | None = None
    if mode != "append" and target.exists():
        try:
            previous = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            previous = None  # binary: the .bak beside it is the real undo

    if mode == "append":
        prefix = target.read_text(encoding="utf-8") if target.exists() else ""
        with target.open("a", encoding="utf-8") as handle:
            handle.write(content)

        def restore() -> str:
            target.write_text(prefix, encoding="utf-8")
            return f"usunięto dopisek z {target.name}"

    else:
        target.write_text(content, encoding="utf-8")

        def restore() -> str:
            if previous is None:
                target.unlink(missing_ok=True)
                return f"usunięto {target.name} (wcześniej nie istniał)"
            target.write_text(previous, encoding="utf-8")
            return f"przywrócono poprzednią treść {target.name}"

    # Telling the user "sorry" after the fact is useless; letting them say
    # "undo" is not. Registration is best-effort and never fails the write.
    undo.push(f"zapisano {target.name}", restore, permission="files.write")

    return {
        "path": str(target),
        "bytes": target.stat().st_size,
        "mode": mode,
        "backup": str(backup) if backup else None,
        "undoable": True,
    }
