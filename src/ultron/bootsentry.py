"""What rescues you when the patch that passed the tests still bricked the app.

The healer already has the right instinct: apply a patch, run the verification,
roll back if it is red. That covers the case where the patch is wrong in a way
the tests can see.

It does not cover the case that actually bricks an installation. A patch can
pass every test available on the developer's machine — the helper it calls
exists, the function is syntactically valid, the suite is green — and still
fail on the user's machine the moment the process starts, because the import
graph reached a module the tests never import, or the platform branch it
touched is the one that only runs on Windows. The verification runs *inside* a
working process; the failure happens *before* one exists. Nothing after the
crash can rescue a program that cannot start.

So the rescue has to happen before the rest of the program loads. Brahma has
this and calls it a boot sentry: if the previous run died right after a patch,
undo the patch. The idea is right; the version here differs in where it puts
its trust.

Three decisions:

* **A crash on its own is not evidence.** Programs crash for a hundred
  reasons, and rolling back a good patch because the user's disk was full
  teaches them the tool undoes its own work at random. A patch is only suspect
  when the previous run crashed *and* that run had not yet reported that it
  started successfully *and* a patch was applied between those two facts.
* **The record has to survive the crash.** It is written and flushed to disk
  *before* the patch is applied, not after, because the window between those
  two moments is exactly when a bad patch kills the process.
* **Recovery is reported, not silent.** A program that quietly rewrites its own
  source at startup without saying so is indistinguishable from one that is
  being tampered with. The next start says what it undid and why.

The module is deliberately dependency-free so it can be imported at the very
top of ``main`` before anything else that might be broken.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: How long after a patch a crash still counts as "caused by the patch".
#: Too short and a slow machine never recovers; too long and a crash a week
#: later undoes work someone has been happily using since.
SUSPECT_WINDOW_S = 15 * 60

#: After this many consecutive rollbacks with no successful start in between,
#: stop rolling back. A loop that undoes a patch, restarts, undoes it again is
#: worse than the original problem: it never converges and the user cannot get
#: in to fix anything.
MAX_CONSECUTIVE_ROLLBACKS = 2


def _home() -> Path:
    """Where Ultron keeps its files, worked out without importing ``paths``.

    This is the one thing this module cannot delegate. ``from . import paths``
    at the top of a sentry means the sentry cannot load when the file being
    rescued is ``paths.py`` — which is exactly what happened when a patch was
    tested against a deliberately broken install: the crash handler printed
    "Ultron crashed while starting", the recovery never ran, and the file
    stayed broken. A rescue that depends on the thing it rescues is not one.

    The rules are copied from ``paths.ultron_home`` rather than imported, so
    they have to stay identical. ``test_bootsentry_home_matches_paths`` pins
    every branch: two copies of a rule are a bug waiting to happen, and the
    only defence is a test that fails when they drift.
    """
    override = os.environ.get("ULTRON_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        return (base / "Ultron").resolve()
    repo_root = Path(__file__).resolve().parent.parent.parent
    return (repo_root / ".ultron").resolve()


def _state_path() -> Path:
    return _home() / "boot_state.json"


def _history_path() -> Path:
    return _home() / "patch_history.json"


def _crash_log() -> Path:
    return _home() / "FATAL_CRASH.log"


@dataclass
class BootState:
    """What the previous run knew about itself, written before it could die."""

    last_started_at: float = 0.0
    last_start_id: str = ""
    started_ok: bool = False
    #: Either a patch id (written by older versions) or a dict with the
    #: target and backup, so recovery does not need the history file.
    patches_since_ok: List[Any] = field(default_factory=list)
    consecutive_rollbacks: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "last_started_at": self.last_started_at,
            "last_start_id": self.last_start_id,
            "started_ok": self.started_ok,
            "patches_since_ok": list(self.patches_since_ok),
            "consecutive_rollbacks": self.consecutive_rollbacks,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BootState":
        return cls(
            last_started_at=float(data.get("last_started_at", 0.0) or 0.0),
            last_start_id=str(data.get("last_start_id", "") or ""),
            started_ok=bool(data.get("started_ok", False)),
            patches_since_ok=[p if isinstance(p, dict) else str(p)
                              for p in (data.get("patches_since_ok") or [])],
            consecutive_rollbacks=int(data.get("consecutive_rollbacks", 0) or 0),
        )


@dataclass
class Recovery:
    """The outcome of a boot check, whether or not anything was undone."""

    rolled_back: List[str] = field(default_factory=list)
    reason: str = ""
    message: str = ""
    skipped_because_loop: bool = False

    @property
    def did_something(self) -> bool:
        return bool(self.rolled_back)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rolled_back": list(self.rolled_back),
            "reason": self.reason,
            "message": self.message,
            "skipped_because_loop": self.skipped_because_loop,
        }


# ── state, written cheaply and often ──────────────────────────────────────
def read_state() -> BootState:
    try:
        raw = _state_path().read_text(encoding="utf-8")
        data = json.loads(raw)
        return BootState.from_dict(data if isinstance(data, dict) else {})
    except (OSError, ValueError):
        return BootState()


def _write_state(state: BootState) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(state.to_dict(), handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError:
        # A state file that cannot be written is not a reason to refuse to
        # start. It means this run cannot be protected, which is worth a log
        # line and nothing more.
        logger.warning("boot sentry could not write %s", path, exc_info=True)


# ── the record a patch leaves behind ──────────────────────────────────────
def note_patch_applied(
    patch_id: str,
    target_file: Optional[str] = None,
    backup_path: Optional[str] = None,
) -> None:
    """Call *before* writing the patched file.

    This is the whole safety story: the note is on disk before the code that
    might be broken is on disk. Writing it afterwards would mean the process
    has to survive to record the thing that killed it.

    ``target_file`` and ``backup_path`` are not optional in spirit, only in
    signature. The patcher writes its history record *after* ``os.replace`` —
    so a crash between the rename and the record leaves a patch that the
    history does not know about, and a sentry that knows a patch happened but
    not what to do about it. The rescue then declines to rescue, which is the
    one failure mode a rescue must not have. Passing the paths here means the
    boot-time recovery has everything it needs without the history.
    """
    state = read_state()
    entry = {
        "patch_id": patch_id,
        "target_file": str(target_file or ""),
        "backup_path": str(backup_path or ""),
        "noted_at": time.time(),
    }
    state.patches_since_ok.append(entry)  # type: ignore[arg-type]
    _write_state(state)


def note_start(session_id: str = "") -> None:
    """Mark the beginning of a run, before anything that could fail is loaded."""
    state = read_state()
    state.last_started_at = time.time()
    state.last_start_id = session_id or str(int(state.last_started_at * 1000))
    state.started_ok = False
    _write_state(state)


def note_started_ok() -> None:
    """Mark that this run got far enough to be considered alive.

    "Alive" is a deliberately low bar: the process started, built its core
    objects and is able to answer. A run that reaches this point and then dies
    an hour later died of something a patch most likely did not cause.
    """
    state = read_state()
    state.started_ok = True
    state.patches_since_ok = []
    state.consecutive_rollbacks = 0
    _write_state(state)


# ── the check that runs first ─────────────────────────────────────────────
def _entry(entry: Any) -> Dict[str, str]:
    """Normalise one ``patches_since_ok`` item to a {patch_id, target, backup} dict."""
    if isinstance(entry, dict):
        return {
            "patch_id": str(entry.get("patch_id") or ""),
            "target_file": str(entry.get("target_file") or ""),
            "backup_path": str(entry.get("backup_path") or ""),
        }
    return {"patch_id": str(entry), "target_file": "", "backup_path": ""}


def _recent_patch_ids(now: float) -> List[str]:
    """Patch ids applied recently, newest last, from the history the healer keeps."""
    try:
        history = json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(history, list):
        return []
    recent: List[str] = []
    for record in history:
        if not isinstance(record, dict):
            continue
        if record.get("status") != "applied":
            continue
        applied_at = record.get("applied_at")
        if not isinstance(applied_at, (int, float)):
            continue
        if now - float(applied_at) > SUSPECT_WINDOW_S:
            continue
        patch_id = str(record.get("patch_id") or "")
        if patch_id:
            recent.append(patch_id)
    return recent


def _previous_run_crashed() -> bool:
    """Did the last run fail to report that it was alive?

    This reads the state written by ``note_start`` at the top of the previous
    run. A clean exit leaves ``started_ok`` true; a crash before that point
    leaves it false.
    """
    state = read_state()
    return bool(state.last_started_at) and not state.started_ok


def _restore(record: Dict[str, Any]) -> bool:
    backup = Path(str(record.get("backup_path", "")))
    target = Path(str(record.get("target_file", "")))
    if not backup.is_file() or not target.is_file():
        return False
    try:
        target.write_bytes(backup.read_bytes())
        return True
    except OSError:
        return False


def _mark_rolled_back(patch_id: str) -> None:
    """Keep the healer's history honest: a rolled-back patch is not applied."""
    try:
        history = json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(history, list):
        return
    changed = False
    for record in history:
        if isinstance(record, dict) and record.get("patch_id") == patch_id and record.get("status") == "applied":
            record["status"] = "rolled_back"
            record["rolled_back_at"] = time.time()
            record["rolled_back_by"] = "boot_sentry"
            changed = True
    if changed:
        try:
            _history_path().write_text(json.dumps(history, indent=2), encoding="utf-8")
        except OSError:
            logger.warning("boot sentry could not update the patch history", exc_info=True)


def _load_history() -> List[Dict[str, Any]]:
    try:
        data = json.loads(_history_path().read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def check_and_recover(now: Optional[float] = None) -> Recovery:
    """Undo the patch that most likely bricked the last run. Never raises.

    Called at the very top of ``main``, before the rest of the package is
    imported, because the thing being recovered from is usually an import that
    no longer works.
    """
    moment = time.time() if now is None else now
    state = read_state()
    if not _previous_run_crashed():
        return Recovery(reason="the previous run did not crash")

    if state.consecutive_rollbacks >= MAX_CONSECUTIVE_ROLLBACKS:
        return Recovery(
            reason="too many rollbacks in a row",
            skipped_because_loop=True,
            message=(
                "The last run crashed too, and rolling back has been tried "
                f"{state.consecutive_rollbacks} times without the program starting. "
                "Stopping, so someone can look at it."
            ),
        )

    noted = [_entry(e) for e in state.patches_since_ok]
    recent = _recent_patch_ids(moment)
    ids = [n["patch_id"] for n in noted if n["patch_id"]] or recent
    if not ids:
        return Recovery(reason="the previous run crashed, but no patch is recent enough to blame")

    history = _load_history()
    by_id = {str(r.get("patch_id")): r for r in history}
    # The patcher writes its history *after* the file is replaced, so a crash
    # in between leaves the notice without a history record. The notice now
    # carries the target and the backup, so the record is a convenience, not
    # a requirement. Falling back to "could not be restored" here was the
    # reason a real brick survived: the sentry declined to rescue because it
    # could not find the paperwork for a patch it knew it had made.
    own_by_id = {n["patch_id"]: n for n in noted if n["patch_id"]}

    undone: List[str] = []
    # Newest first: the last patch is the one most likely to be at fault.
    for patch_id in reversed(ids):
        record = by_id.get(patch_id)
        if record is not None and record.get("status") != "applied":
            continue
        if record is None:
            record = own_by_id.get(patch_id, {})
        if not record.get("target_file") or not record.get("backup_path"):
            continue
        if _restore(record):
            _mark_rolled_back(patch_id)
            undone.append(patch_id)

    state.consecutive_rollbacks = (state.consecutive_rollbacks + 1) if undone else state.consecutive_rollbacks
    state.patches_since_ok = [
        p for p in state.patches_since_ok
        if (p.get("patch_id") if isinstance(p, dict) else p) not in undone
    ]
    _write_state(state)

    if not undone:
        return Recovery(
            reason="a patch was suspected, but it had no usable backup to restore"
        )

    # Name the file, not the patch id. The id means something to the healer's
    # store and nothing to the person reading the terminal. The own-by-id map
    # is included because a patch recovered without a history record is
    # exactly the case where this line used to come out blank.
    files = sorted({
        Path(str(source.get(p, {}).get("target_file", ""))).name
        for source in (by_id, own_by_id)
        for p in undone
        if source.get(p, {}).get("target_file")
    })
    described = ", ".join(files) or "the most recent patch"
    return Recovery(
        rolled_back=undone,
        reason="the previous run crashed before it finished starting, after a patch",
        message=(
            f"The last run did not start, and {'a patch was' if len(undone) == 1 else 'patches were'} "
            f"applied just before it: {described}. "
            f"Rolled {'it' if len(undone) == 1 else 'them'} back so the program can run. "
            "The change is still in the patch history if you want to look at it."
        ),
    )


# ── the fatal log, for the crash the state cannot see ─────────────────────
def write_fatal_log(text: str) -> Path:
    """Record a crash that happened after the program was alive.

    Separate from the boot state on purpose: this is a human-readable record
    for the next person, while the state file is what the next *process* reads.
    """
    path = _crash_log()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
            handle.write(text.rstrip() + "\n")
    except OSError:
        pass
    return path


def fatal_log_text(limit_lines: int = 40) -> str:
    """The tail of the fatal log, for a dialog that has to fit on a screen."""
    try:
        lines = _crash_log().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-limit_lines:])
