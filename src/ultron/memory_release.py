"""Releasing memory, and proving it happened.

Brahma has ``mem_reduct.py``: Windows-only, calling ``NtSetSystemInformation``
through ctypes to purge the standby list. It is a faithful reimplementation of
Mem Reduct and it works — on one operating system, with no way to tell whether
it did anything except reading the number on a task manager afterwards.

This does the cross-platform half and adds the part that matters more than the
purging: a before/after measurement, so "I freed memory" is a claim with a
number behind it rather than a sentence.

What it actually does on each platform, in decreasing order of effect:

* **Windows** — ``EmptyWorkingSet`` on the processes a person can see. This
  trims the working set of each process (the pages it has touched recently)
  back to the OS, which reduces commit pressure. It is what the "RAM cleaner"
  buttons do, and its effect is real but temporary by design: the pages the
  program needs come back from disk.
* **Linux** — ``sync`` then drop the page cache through ``/proc/sys/vm/drop_caches``
  when permitted; otherwise report that it needs root rather than pretending.
* **macOS** — ``purge`` when it is on PATH.

The honest limitation, stated in the module and in the output: freeing memory
that a program is about to use again costs a disk read to get it back. That is
why this never runs on its own. The watcher suggests it; a person runs it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from . import system


@dataclass
class Release:
    """What was attempted, what it measured, and what it is worth."""

    before_mb: float = 0.0
    after_mb: float = 0.0
    trimmed: int = 0
    method: str = ""
    detail: str = ""

    @property
    def freed_mb(self) -> float:
        return round(self.after_mb - self.before_mb, 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "before_mb": round(self.before_mb, 1),
            "after_mb": round(self.after_mb, 1),
            "freed_mb": self.freed_mb,
            "trimmed_processes": self.trimmed,
            "method": self.method,
            "detail": self.detail,
        }

    def describe(self) -> str:
        if not self.method:
            return self.detail or "nothing was attempted on this platform"
        if not self.trimmed:
            # Nothing ran, so the before/after difference is noise. Reporting
            # it as a result would attach a number to an action that never
            # happened.
            head = f"nothing was released ({self.before_mb:.0f} MB free at the start)"
            return "; ".join(filter(None, [head, self.detail]))
        if self.freed_mb >= 1:
            head = f"{self.freed_mb:.0f} MB released ({self.before_mb:.0f} → {self.after_mb:.0f} MB)"
        elif self.freed_mb <= -1:
            head = (
                f"memory use went up by {abs(self.freed_mb):.0f} MB while this ran "
                f"({self.before_mb:.0f} → {self.after_mb:.0f} MB)"
            )
        else:
            # "No change" means two very different things: the release did
            # nothing, or the release could not run. Saying the first when it
            # was the second is exactly the kind of confident wrong answer this
            # project exists to avoid.
            if self.trimmed:
                head = (
                    f"no measurable change ({self.before_mb:.0f} → {self.after_mb:.0f} MB) — "
                    "there was nothing left to release"
                )
            else:
                head = f"no measurable change ({self.before_mb:.0f} → {self.after_mb:.0f} MB)"
        parts = [head]
        if self.trimmed:
            parts.append(f"{self.trimmed} process(es) trimmed via {self.method}")
        elif self.method:
            parts.append(f"method: {self.method}")
        if self.detail:
            parts.append(self.detail)
        return "; ".join(parts)


def _available_mb() -> float:
    try:
        return float(system.snapshot().memory.get("available_mb") or 0.0)
    except Exception:
        return 0.0


# ── the platform implementations ──────────────────────────────────────────
def _release_windows() -> tuple[int, str]:
    """Trim the working set of every process we can open. Returns (count, detail)."""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception as exc:  # pragma: no cover - Windows only
        return 0, f"ctypes unavailable: {exc}"

    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_SET_QUOTA = 0x0100
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
    kernel32.SetProcessWorkingSetSize.argtypes = [
        wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t
    ]

    try:
        import psutil
    except Exception:
        return 0, "psutil not installed, so there is no list of processes to trim"

    trimmed = 0
    denied = 0
    for proc in psutil.process_iter(["pid"]):
        pid = proc.info.get("pid") or 0
        if pid <= 4:  # the kernel and the idle process are not ours to touch
            continue
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid
        )
        if not handle:
            denied += 1
            continue
        try:
            # (-1, -1) is the documented spelling of "trim as far as you can".
            size = ctypes.c_size_t(-1).value
            if kernel32.SetProcessWorkingSetSize(handle, size, size):
                trimmed += 1
        finally:
            kernel32.CloseHandle(handle)

    detail = (
        f"{denied} process(es) could not be opened, which is normal without "
        "administrator rights; their memory is still reclaimable by Windows when it needs it"
        if denied else ""
    )
    return trimmed, detail


def _release_linux() -> tuple[int, str]:
    """Drop the page cache, if this process is allowed to."""
    try:
        with open("/proc/sys/vm/drop_caches", "r", encoding="utf-8") as handle:
            before = handle.read().strip()
    except OSError as exc:
        return 0, f"cannot read drop_caches: {exc}"

    if os.geteuid() != 0:  # type: ignore[attr-defined]
        return 0, (
            "dropping the page cache needs root on Linux; without it the kernel "
            "reclaims memory on its own when something asks for it"
            + (f" (current setting: {before})" if before else "")
        )

    try:
        subprocess.run(["sync"], check=False, timeout=20)
        with open("/proc/sys/vm/drop_caches", "w", encoding="utf-8") as handle:
            handle.write("3\n")  # pagecache + dentries + inodes
    except OSError as exc:
        return 0, f"writing drop_caches failed: {exc}"
    return 1, "page cache, dentries and inodes dropped"


def _release_macos() -> tuple[int, str]:
    import shutil

    purge = shutil.which("purge")
    if not purge:
        return 0, "`purge` is not on PATH (it ships with the Xcode command line tools)"
    try:
        result = subprocess.run([purge], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return 0, f"purge failed: {exc}"
    if result.returncode != 0:
        return 0, f"purge exited {result.returncode}: {(result.stderr or result.stdout).strip()[:200]}"
    return 1, "inactive memory purged"


def release() -> Release:
    """Measure, release, measure. The two measurements are the point."""
    before = _available_mb()
    if os.name == "nt":
        trimmed, detail = _release_windows()
        method = "EmptyWorkingSet"
    elif sys.platform == "darwin":
        trimmed, detail = _release_macos()
        method = "purge"
    else:
        trimmed, detail = _release_linux()
        method = "drop_caches"

    # Windows returns memory asynchronously; a measurement taken immediately
    # reports whatever the kernel had already done, which is usually nothing.
    if os.name == "nt" and trimmed:
        import time

        time.sleep(0.4)

    after = _available_mb()
    return Release(
        before_mb=before, after_mb=after, trimmed=trimmed, method=method, detail=detail,
    )


def summary(release_obj: Optional[Release] = None) -> str:
    """The line a terminal prints, including what it could not do."""
    result = release_obj or release()
    lines: List[str] = [result.describe()]
    if result.method:
        lines.append(
            "Freed memory is not free memory: the pages a program still needs "
            "come back from disk when it asks for them again."
        )
    return "\n".join(lines)
