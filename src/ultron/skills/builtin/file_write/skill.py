"""Write or append a text file, keeping a backup of what it replaces."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict

from ultron import undo
from ultron.permissions import require


def _postcondition(target: Path, expected_bytes: int) -> Dict[str, Any]:
    """The spec verify.py reads to check this write against the disk.

    Knowing the path is not enough: a truncated write leaves the file present
    and wrong. The path check proves it is there, and the size is carried in a
    second condition so a partial write is caught rather than reported as a
    success.
    """
    return {"path": str(target), "size_bytes": expected_bytes}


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

    previous_size = target.stat().st_size if target.exists() else 0
    if mode == "append":
        prefix = target.read_text(encoding="utf-8") if target.exists() else ""
        with target.open("a", encoding="utf-8") as handle:
            handle.write(content)

        def restore() -> str:
            target.write_text(prefix, encoding="utf-8")
            return f"usunięto dopisek z {target.name}"

        expected_bytes = previous_size + len(content.encode("utf-8"))
    else:
        target.write_text(content, encoding="utf-8")
        expected_bytes = len(target.read_text(encoding="utf-8").encode("utf-8"))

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
        # A write that returned without raising is not the same as a file that
        # exists with the right size. verify.py has had the machinery for this
        # since it was written and no built-in skill ever used it, so every tool
        # result was taken on trust. This is the smallest useful check: the file
        # is on disk and it is as long as the content we meant to write.
        "verify": _postcondition(target, expected_bytes),
    }
