"""Read a text file with a hard size guard — read-only."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from ultron.permissions import require

MAX_BYTES = 2_000_000


def execute(path: str = "", lines: int = 400, offset: int = 1, **_: Any) -> Dict[str, Any]:
    require("files.read")
    target = Path(path).expanduser()
    if not target.is_file():
        return {"error": f"no such file: {target}"}
    size = target.stat().st_size
    if size > MAX_BYTES:
        return {"error": f"file is {size // 1024} KB; refusing to read more than {MAX_BYTES // 1024} KB at once"}

    # A document is not a text file. Decoding a .pdf or .docx as UTF-8 with
    # errors="replace" produces a page of replacement characters, which reads
    # like a successful read that happened to contain nonsense — the worst of
    # both. Documents go to the extractor, which says what it could not read.
    from ultron import doctext

    if target.suffix.lower() in doctext.READABLE and target.suffix.lower() not in (".txt", ".md", ".log", ".json", ".csv"):
        extracted = doctext.extract(str(target), max_chars=MAX_BYTES)
        if not extracted.ok:
            return {"error": extracted.error, "path": str(target), "kind": extracted.kind}
        rows = extracted.text.splitlines()
        start = max(0, int(offset) - 1)
        # `lines` is the caller's parameter and is the number of lines wanted;
        # naming the extracted rows `lines` too shadowed it, and the first run
        # of this code raised TypeError on `int(lines)`.
        selected = rows[start:start + max(1, int(lines))]
        return {
            "path": str(target),
            "kind": extracted.kind,
            "total_lines": len(rows),
            "shown": len(selected),
            "offset": start + 1,
            "truncated": start + len(selected) < len(rows),
            "notes": extracted.notes,
            "text": "\n".join(selected),
        }

    text = target.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    start = max(0, int(offset) - 1)
    selected = all_lines[start:start + max(1, int(lines))]
    return {
        "path": str(target),
        "total_lines": len(all_lines),
        "shown": len(selected),
        "offset": start + 1,
        "truncated": start + len(selected) < len(all_lines),
        "text": "\n".join(selected),
    }
