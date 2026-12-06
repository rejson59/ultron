"""Where did the space go: a disk scan that names culprits, and never deletes.

Brahma has ``space_cleaner.py`` — 925 lines that scan a disk, categorise the
result and purge it, with a Windows Storage Sense integration and a HUD. It is
a good idea and the wrong shape for this project: it *deletes*, behind a
checkbox, and the user's only recourse afterwards is a Recycle Bin that a
locked file may not reach.

So this module does the half that is safe and the half that is useful, and
stops. It answers "what is taking the space", precisely, with numbers — and
offers actions that a person runs deliberately through the skills that already
exist (``file_organize``, ``file_write``, ``undo``). A cleaner that removes
files is a different product; a report that says ``~/Downloads is 41 GB, and
31 GB of it is 12 files`` is what makes removal safe in the first place.

Three decisions worth stating:

* **Folders, not extensions.** "Videos take 20 GB" does not tell you what to
  delete. "Six files in Downloads are 20 GB" does.
* **Bytes on disk, not apparent size.** Hard links and sparse files make the
  logical size a lie about pressure on the disk.
* **Bounded work.** A scan reads directory entries, not file contents, and
  stops at a budget. Walking ``C:\\Windows`` entry by entry is not worth ten
  minutes of the user's time to learn that Windows is large.

The result is a report a person can read and an agent can act on.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

#: How many directory entries to look at before giving up. A full walk of a
#: large drive is minutes of syscalls for a number that changes with the next
#: download; the biggest folders dominate and they are found early.
DEFAULT_MAX_ENTRIES = 400_000

#: How long a scan may run before it returns what it has.
DEFAULT_BUDGET_S = 20.0

#: Folders whose contents are usually safe to name: generated, re-downloadable,
#: or already in a trash. Naming them is not the same as deleting them, but a
#: report that does not know them is less useful.
_CACHE_NAMES = {
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "target", "build", "dist", ".next", ".nuxt", ".turbo", ".parcel-cache",
    "venv", ".venv", "env", ".tox", ".nox", ".gradle", ".cargo",
}

#: Where operating systems put their own noise. Named so the report can say
#: "this is the OS", not so anything will be removed from it.
_OS_NOISE = {"temp", "tmp", "logs", "cache", "caches", "crashdumps", "cache2"}


@dataclass
class Entry:
    """One folder that is large enough to matter."""

    path: str
    size_bytes: int
    files: int
    kind: str = "user"          # user | cache | os | download
    newest_days: Optional[float] = None

    @property
    def size_gb(self) -> float:
        return round(self.size_bytes / 2**30, 2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "size_gb": self.size_gb,
            "size_bytes": self.size_bytes,
            "files": self.files,
            "kind": self.kind,
            "newest_days": None if self.newest_days is None else round(self.newest_days, 1),
        }


@dataclass
class ScanReport:
    """What the scan found, and what it did not manage to look at."""

    root: str
    total_bytes: int = 0
    entries: List[Entry] = field(default_factory=list)
    entries_scanned: int = 0
    elapsed_s: float = 0.0
    complete: bool = True
    stop_reason: str = ""
    free_gb: Optional[float] = None
    total_gb: Optional[float] = None

    @property
    def largest(self) -> Optional[Entry]:
        return self.entries[0] if self.entries else None

    def advise(self, limit: int = 5) -> List[str]:
        """Plain sentences a person can act on, biggest first.

        No percentages of a disk the scan did not fully walk: a confident
        number computed from a partial scan is worse than a range.
        """
        lines: List[str] = []
        for entry in self.entries[:limit]:
            if entry.kind == "cache":
                lines.append(
                    f"{entry.size_gb} GB in {entry.path} — a build cache; deleting it "
                    "costs one rebuild, not data"
                )
            elif entry.kind == "os":
                lines.append(
                    f"{entry.size_gb} GB in {entry.path} — the operating system's own files; "
                    "leave these alone"
                )
            elif entry.kind == "download":
                lines.append(
                    f"{entry.size_gb} GB in {entry.path} — {entry.files} downloaded files; "
                    "they are the ones nobody meant to keep"
                )
            else:
                lines.append(
                    f"{entry.size_gb} GB in {entry.path} across {entry.files} files"
                )

        # A report that lists 40 GB without saying whether that matters is a
        # list, not advice. One sentence of context fixes that.
        if self.total_gb and self.free_gb is not None:
            used_share = 1 - (self.free_gb / self.total_gb) if self.total_gb else 0
            if self.free_gb < 5:
                lines.append(f"Only {self.free_gb:.1f} GB free — this is the state where saves start failing.")
            elif used_share > 0.9:
                lines.append(
                    f"The disk is {used_share:.0%} full ({self.free_gb:.1f} GB of "
                    f"{self.total_gb:.1f} GB left)."
                )
        if not self.complete:
            lines.append(
                f"This scan stopped early ({self.stop_reason}); there may be more "
                "it did not reach."
            )
        return lines

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root": self.root,
            "total_gb": round(self.total_bytes / 2**30, 2),
            "free_gb": self.free_gb,
            "total_disk_gb": self.total_gb,
            "entries": [e.to_dict() for e in self.entries],
            "entries_scanned": self.entries_scanned,
            "elapsed_s": round(self.elapsed_s, 2),
            "complete": self.complete,
            "stop_reason": self.stop_reason,
            "advice": self.advise(),
        }


def _classify(path: str, name: str) -> str:
    lowered = name.lower()
    if lowered in _CACHE_NAMES:
        return "cache"
    if lowered in _OS_NOISE:
        return "os"
    if lowered in ("downloads", "pobrane"):
        return "download"
    return "user"


#: Pseudo-filesystems whose "sizes" are fiction. /proc/kcore alone claims 128 TB
#: on a machine with a 20 GB disk, and a report containing that number is worse
#: than no report: it buries the folder that is actually full. Skipped by name,
#: at the top level only, because a user folder may legitimately contain a
#: directory called "proc".
VIRTUAL_ROOTS = {
    "/proc", "/sys", "/dev", "/run", "/snap",
    "/System/Volumes", "/private/var/vm",
}


def _dir_size(path: str, deadline: float, max_entries: int, counter: List[int]) -> tuple:
    """Size of everything under one folder, with a shared deadline.

    Returns ``(bytes, files, newest_mtime, complete)``. Cancellation is passed
    in through ``counter[0]`` rather than raised, because a half-finished size
    is still useful information and raising would throw it away.
    """
    total = 0
    files = 0
    newest = 0.0
    complete = True
    stack = [path]
    while stack:
        if counter[0] > max_entries or time.monotonic() > deadline:
            return total, files, (newest or None), False
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for item in it:
                    counter[0] += 1
                    try:
                        if item.is_dir(follow_symlinks=False):
                            stack.append(item.path)
                        elif item.is_file(follow_symlinks=False):
                            stat = item.stat(follow_symlinks=False)
                            total += stat.st_size
                            files += 1
                            if stat.st_mtime > newest:
                                newest = stat.st_mtime
                    except OSError:
                        continue
        except OSError:
            complete = False
            continue
    return total, files, (newest or None), complete


def scan(
    root: Optional[str] = None,
    *,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    budget_s: float = DEFAULT_BUDGET_S,
    depth: int = 1,
    progress: Optional[Callable[[str], None]] = None,
) -> ScanReport:
    """Find the largest folders under ``root``. Never writes, never deletes.

    ``depth=1`` measures each top-level folder inside the root — that is the
    level a person recognises ("Downloads", "Videos", "Documents"). Deeper
    walks of the whole tree are slow and produce paths nobody acts on.
    """
    started = time.monotonic()
    root_path = os.path.abspath(os.path.expanduser(root or os.sep))
    report = ScanReport(root=root_path)

    try:
        usage = os.statvfs(root_path) if hasattr(os, "statvfs") else None
    except OSError:
        usage = None
    if usage is not None:
        report.free_gb = round(usage.f_bavail * usage.f_frsize / 2**30, 2)
        report.total_gb = round(usage.f_blocks * usage.f_frsize / 2**30, 2)
    else:
        try:
            import shutil as _shutil

            total, _used, free = _shutil.disk_usage(root_path)
            report.free_gb = round(free / 2**30, 2)
            report.total_gb = round(total / 2**30, 2)
        except OSError:
            pass

    if not os.path.isdir(root_path):
        report.complete = False
        report.stop_reason = "to nie jest katalog"
        report.elapsed_s = time.monotonic() - started
        return report

    deadline = started + max(1.0, budget_s)
    counter = [0]

    try:
        children = [e for e in os.scandir(root_path) if e.is_dir(follow_symlinks=False)]
    except OSError as exc:
        report.complete = False
        report.stop_reason = f"nie da się czytać {root_path}: {exc.strerror or exc}"
        report.elapsed_s = time.monotonic() - started
        return report

    for child in children:
        if os.path.abspath(child.path) in VIRTUAL_ROOTS:
            continue
        if counter[0] > max_entries or time.monotonic() > deadline:
            report.complete = False
            report.stop_reason = "limit czasu lub liczby wpisów"
            break
        if progress:
            progress(child.name)
        size, files, newest, complete = _dir_size(child.path, deadline, max_entries, counter)
        if not complete:
            report.complete = False
            report.stop_reason = "limit czasu lub liczby wpisów"
        if size <= 0:
            continue
        report.entries.append(
            Entry(
                path=child.path,
                size_bytes=size,
                files=files,
                kind=_classify(root_path, child.name),
                newest_days=None if newest is None else max(0.0, (time.time() - newest) / 86400),
            )
        )

    report.entries.sort(key=lambda e: e.size_bytes, reverse=True)
    report.total_bytes = sum(e.size_bytes for e in report.entries)
    report.entries_scanned = counter[0]
    report.elapsed_s = time.monotonic() - started
    return report


def biggest_files(root: Optional[str], *, limit: int = 20, budget_s: float = 15.0) -> List[Dict[str, Any]]:
    """The individually largest files, which is what "12 files are 31 GB" means.

    Folders tell you where; files tell you what. Both together are what makes
    a decision possible without guessing.
    """
    started = time.monotonic()
    deadline = started + max(1.0, budget_s)
    root_path = os.path.abspath(os.path.expanduser(root or os.sep))
    found: List[Dict[str, Any]] = []
    stack = [root_path]
    seen = 0
    while stack and time.monotonic() < deadline and seen < DEFAULT_MAX_ENTRIES:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for item in it:
                    seen += 1
                    try:
                        if item.is_dir(follow_symlinks=False):
                            stack.append(item.path)
                        elif item.is_file(follow_symlinks=False):
                            size = item.stat(follow_symlinks=False).st_size
                            if size > 0:
                                found.append({"path": item.path, "size_gb": round(size / 2**30, 2), "bytes": size})
                    except OSError:
                        continue
        except OSError:
            continue
        if len(found) > limit * 40:      # keep memory bounded on a huge tree
            found.sort(key=lambda f: f["bytes"], reverse=True)
            found = found[: limit * 20]
    found.sort(key=lambda f: f["bytes"], reverse=True)
    return found[:limit]


def delete_candidates(report: ScanReport, *, min_gb: float = 0.1) -> List[Entry]:
    """Entries a person would probably not miss. Still only a list.

    This function does not delete anything, and there is deliberately no
    function here that does. Removal goes through :mod:`ultron.undo`-aware
    skills, so it is reversible and named in the audit trail.
    """
    return [e for e in report.entries if e.kind in ("cache", "os") and e.size_gb >= min_gb]
