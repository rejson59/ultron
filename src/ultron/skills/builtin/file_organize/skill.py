"""Sort a folder into kind-based subfolders, dry-run by default."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

from ultron.permissions import require

KINDS = {
    "images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tiff"},
    "documents": {".pdf", ".docx", ".doc", ".txt", ".md", ".odt", ".rtf", ".xlsx", ".xls", ".csv", ".pptx", ".epub"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"},
    "audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"},
    "archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
    "code": {".py", ".js", ".ts", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".sh", ".rs", ".go"},
    "installers": {".exe", ".msi", ".dmg", ".deb", ".rpm", ".apk"},
}


def _kind(suffix: str) -> str:
    suffix = suffix.lower()
    for kind, suffixes in KINDS.items():
        if suffix in suffixes:
            return kind
    return "other"


def execute(folder: str = "", dry_run: bool = True, keep_recent_days: int = 0, **_: Any) -> Dict[str, Any]:
    require("files.write")
    base = Path(folder).expanduser() if folder else Path.home() / "Downloads"
    if not base.is_dir():
        return {"error": f"not a folder: {base}"}

    cutoff = time.time() - max(0, int(keep_recent_days)) * 86400 if keep_recent_days else 0
    plan: List[Dict[str, str]] = []
    counts: Dict[str, int] = {}
    for entry in sorted(base.iterdir()):
        if entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            if cutoff and entry.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        kind = _kind(entry.suffix)
        counts[kind] = counts.get(kind, 0) + 1
        destination = base / kind / entry.name
        plan.append({"from": str(entry), "to": str(destination), "kind": kind})

    moved = 0
    if not dry_run:
        for item in plan:
            target = Path(item["to"])
            if target.exists():
                target = target.with_name(f"{target.stem}-1{target.suffix}")
            target.parent.mkdir(exist_ok=True)
            shutil.move(item["from"], str(target))
            item["to"] = str(target)
            moved += 1

    return {
        "folder": str(base),
        "dry_run": bool(dry_run),
        "would_move": len(plan) if dry_run else 0,
        "moved": moved,
        "by_kind": counts,
        "plan": plan[:60],
        "note": "Nothing was changed. Run again with dry_run=false to move the files." if dry_run else "",
    }
