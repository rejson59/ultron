"""Search files by name, extension or content — read-only."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from ultron.permissions import require

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "AppData", "Library", ".cache", "site-packages"}
TEXT_SUFFIXES = {".txt", ".md", ".py", ".json", ".csv", ".toml", ".yml", ".yaml", ".ini", ".cfg", ".log", ".html", ".js", ".ts"}


def _matches(path: Path, query: str, extension: str, contains: str) -> bool:
    if extension and path.suffix.lower().lstrip(".") != extension.lower().lstrip("."):
        return False
    if query and query.lower() not in path.name.lower():
        return False
    if contains:
        if path.suffix.lower() not in TEXT_SUFFIXES:
            return False
        try:
            if path.stat().st_size > 2_000_000:
                return False
            return contains.lower() in path.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            return False
    return True


def execute(query: str = "", root: str = "", extension: str = "", contains: str = "",
            limit: int = 40, **_: Any) -> Dict[str, Any]:
    require("files.read")
    base = Path(root).expanduser() if root else Path.home()
    if not base.is_dir():
        return {"error": f"not a folder: {base}", "results": []}

    results: List[Dict[str, Any]] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP and not d.startswith(".")]
        for name in filenames:
            scanned += 1
            path = Path(dirpath) / name
            try:
                if not _matches(path, query, extension, contains):
                    continue
                stat = path.stat()
            except OSError:
                continue
            results.append({
                "path": str(path),
                "name": name,
                "size_kb": round(stat.st_size / 1024, 1),
                "modified": int(stat.st_mtime),
            })
            if len(results) >= max(1, int(limit)):
                return {"root": str(base), "scanned": scanned, "count": len(results), "results": results, "truncated": True}

    results.sort(key=lambda r: r["modified"], reverse=True)
    return {"root": str(base), "scanned": scanned, "count": len(results), "results": results, "truncated": False}
