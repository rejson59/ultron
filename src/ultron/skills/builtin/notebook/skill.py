"""A file-backed notebook, separate from the semantic memory database."""
from __future__ import annotations

import time
from typing import Any, Dict, List

from ultron.paths import ultron_home
from ultron.permissions import require

HEADER = "# Ultron notebook\n\n"


def _path():
    return ultron_home() / "notebook.md"


def _entries() -> List[Dict[str, str]]:
    path = _path()
    if not path.is_file():
        return []
    entries: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# ") and not line.startswith("## "):
            continue          # the file's own title, not a note
        if line.startswith("## "):
            if current:
                entries.append(current)
            stamp, _, tag = line[3:].partition(" · ")
            current = {"time": stamp.strip(), "tag": tag.strip(), "text": ""}
        elif current is not None and line.strip():
            current["text"] = (current.get("text", "") + " " + line.strip()).strip()
    if current:
        entries.append(current)
    return entries


def execute(action: str = "add", text: str = "", tag: str = "", limit: int = 20, **_: Any) -> Dict[str, Any]:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    action = (action or "add").lower()

    if action == "add":
        require("files.write")
        if not text.strip():
            return {"error": "nothing to note"}
        if not path.is_file():
            path.write_text(HEADER, encoding="utf-8")
        stamp = time.strftime("%Y-%m-%d %H:%M")
        suffix = f" · {tag}" if tag else ""
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"## {stamp}{suffix}\n{text.strip()}\n\n")
        return {"ok": True, "path": str(path), "entries": len(_entries())}

    require("files.read")
    entries = _entries()
    if action == "search":
        needle = (text or "").lower()
        entries = [e for e in entries if needle in e["text"].lower() or needle in e["tag"].lower()]
    return {"path": str(path), "count": len(entries), "entries": entries[-max(1, int(limit)):][::-1]}
