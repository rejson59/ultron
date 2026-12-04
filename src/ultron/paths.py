"""State directories.

Ultron writes its mutable state (skills, memory, patch history, audit log)
outside the source tree by default, so that self-modification never fights
with version control. Set ``ULTRON_HOME`` to override.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def ultron_home() -> Path:
    """Root of all Ultron runtime state.

    Three cases, in order:

    * ``ULTRON_HOME`` wins — that is what tests and power users set.
    * A frozen build keeps its state in the user's profile, *not* next to the
      executable. An installed app lives in a folder the user chose, and writing
      memory, keys and permissions in there means reinstalling or moving Ultron
      destroys them — and on Windows it may be somewhere unwritable at all.
    * A source checkout uses ``<repo>/.ultron``, which is git-ignored.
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
    return (_REPO_ROOT / ".ultron").resolve()


def builtin_skills_dir() -> Path:
    """Skills that ship with the package. Read-only; user skills shadow them."""
    return Path(__file__).resolve().parent / "skills" / "builtin"


def user_skills_dir() -> Path:
    return ultron_home() / "skills"


def memory_db_path() -> Path:
    return ultron_home() / "memory.db"


def audit_log_path() -> Path:
    return ultron_home() / "audit.jsonl"


def patch_backups_dir() -> Path:
    return ultron_home() / "patch_backups"


def patch_history_path() -> Path:
    return ultron_home() / "patch_history.json"


def artifacts_dir() -> Path:
    return ultron_home() / "artifacts"


def ensure_state_dirs() -> None:
    """Create every state directory. Safe to call repeatedly."""
    for p in (ultron_home(), user_skills_dir(), patch_backups_dir(), artifacts_dir()):
        p.mkdir(parents=True, exist_ok=True)


def project_root() -> Path:
    """The repository root — the codebase Ultron is allowed to examine.

    Self-healing refuses to touch files outside this root.
    """
    return _REPO_ROOT
