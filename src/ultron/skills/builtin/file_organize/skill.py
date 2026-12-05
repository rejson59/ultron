"""Sort a folder into kind-based subfolders, dry-run by default."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

from ultron import undo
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
    moves: List[Dict[str, str]] = []
    if not dry_run:
        for item in plan:
            target = Path(item["to"])
            if target.exists():
                target = target.with_name(f"{target.stem}-1{target.suffix}")
            target.parent.mkdir(exist_ok=True)
            shutil.move(item["from"], str(target))
            item["to"] = str(target)
            moves.append({"from": str(target), "back": item["from"]})
            moved += 1

    # Sorting a folder is exactly the operation a person regrets: fifty files
    # are suddenly somewhere else and the original layout exists only in their
    # memory. `file_write` has had an undo entry since it was written; this one
    # moved files and offered no way back. Registering a single restore for the
    # whole batch keeps "undo" meaning "the last thing that happened", not "the
    # last single file".
    if moves:
        def restore() -> str:
            restored, failed = 0, 0
            for move in reversed(moves):
                try:
                    destination = Path(move["from"])
                    if not destination.exists():
                        failed += 1
                        continue
                    Path(move["back"]).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(move["from"], move["back"])
                    restored += 1
                except OSError:
                    failed += 1
            note = f"przywrócono {restored} plik(ów) do {base}"
            if failed:
                note += f", {failed} nie udało się"
            return note

        undo.push(f"uporządkowano {base.name} ({moved} plików)", restore, permission="files.write")

    result: Dict[str, Any] = {
        "folder": str(base),
        "dry_run": bool(dry_run),
        "would_move": len(plan) if dry_run else 0,
        "moved": moved,
        "by_kind": counts,
        "plan": plan[:60],
        "note": "Nothing was changed. Run again with dry_run=false to move the files." if dry_run else "",
    }
    # A dry run has nothing to check — it claimed nothing. A real run said it
    # moved files into kind folders, and that is a claim about the disk: check
    # the first destination exists, so a permission error halfway through is
    # reported rather than believed.
    if not dry_run and moves:
        result["verify"] = {"path": moves[0]["from"]}
    return result
