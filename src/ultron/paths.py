"""State directories.

Ultron writes its mutable state (skills, memory, patch history, audit log)
outside the source tree by default, so that self-modification never fights
with version control. Set ``ULTRON_HOME`` to override.
"""

from __future__ import annotations

import os
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def ultron_home() -> Path:
    """Root of all Ultron runtime state."""
    override = os.environ.get("ULTRON_HOME")
    if override:
        return Path(override).expanduser().resolve()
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
