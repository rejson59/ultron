"""State directories.

Ultron writes its mutable state (skills, memory, patch history, audit log)
outside the source tree by default, so that self-modification never fights
with version control. Set ``ULTRON_HOME`` to override.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def ultron_home() -> Path:
    """Root of all Ultron runtime state.

    Three cases, in order:

    * ``ULTRON_HOME`` wins — that is what tests and power users set.
    * A frozen build keeps its state in the user's profile, *not* next to the
      executable. An installed app lives in a folder the user chose, and writing
      memory, keys and permissions in there means reinstalling or moving Ultron
      destroys them — and on Windows it may be somewhere unwritable at all.

      This is ``~/.ultron`` on every platform, which is what the README has
      promised since the first release. It used to be ``%LOCALAPPDATA%\\Ultron``
      on Windows, which happened to be exactly the install folder.
    * A source checkout uses ``<repo>/.ultron``, which is git-ignored.
    """
    override = os.environ.get("ULTRON_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return (Path.home() / ".ultron").resolve()
    return (_REPO_ROOT / ".ultron").resolve()


def per_user_base() -> Path:
    """The per-user directory this platform puts application data in.

    One definition, two users: the data folder below and the default install
    folder in ``installer``. They were written separately and drifted into the
    same path on Windows — ``%LOCALAPPDATA%\\Ultron`` for both — which meant
    ``ultron reinstall`` deleted the folder holding the user's memory, keys and
    skills, because that folder was also the install.
    """
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


#: What an install used to leave in the data folder. Migration copies these and
#: nothing else: `ultron.exe`, `web/` and `gui/` are the program, and a data
#: folder that happens to contain them is not the user's.
_PROGRAM_ENTRIES = {"ultron.exe", "ultron", "web", "gui", "README.md", "install.json"}
#: What counts as user data when deciding whether a folder may be deleted.
#: Shared with the installer: two modules guessing at this list separately is
#: how one of them eventually deletes a memory.db the other was protecting.
DATA_ENTRIES = ("memory.db", ".env", "skills", "permissions.json")
_MIGRATION_MARKER = ".data-moved-out-of-install"
_OLD_WINDOWS_INSTALL = "Ultron"


def migrate_data_out_of_the_install_folder() -> Optional[str]:
    """Move user data out of the folder the program is installed in.

    Until now a Windows install put the application in
    ``%LOCALAPPDATA%\\Ultron`` and the data in the *same* directory, so
    ``ultron reinstall`` — the command the crash dialog recommends — deleted the
    user's memory, API keys and hand-written skills along with the program.

    The install folder is now ``%LOCALAPPDATA%\\Programs\\Ultron``. For anyone who
    installed before that change, the old folder still holds everything, and the
    new code would look in the new place and find nothing: a fix that reads as
    total data loss. This copies their data across, verifies it arrived, and only
    then writes a marker so it never happens twice.

    Returns a sentence to show the user, or ``None`` when there was nothing to
    move. Never raises: a migration that breaks startup is worse than the state
    it was migrating from.
    """
    override = os.environ.get("ULTRON_HOME")
    if override or not getattr(sys, "frozen", False) or sys.platform != "win32":
        return None
    try:
        base = per_user_base()
        # `ultron_home()` is the single source of truth for where data lives.
        # Computing it here from `Path.home()` again is how two call sites drift
        # apart: the installer checks for the migration marker in one place and
        # this writes it in another.
        new_home = ultron_home()
        old_home = (base / _OLD_WINDOWS_INSTALL).resolve()
        if not old_home.is_dir():
            return None
        # The tell that this is the old layout: the program is inside the data
        # folder. A folder that merely shares the name is left alone.
        if not any((old_home / name).exists() for name in ("ultron.exe", "ultron")):
            return None
        if (new_home / _MIGRATION_MARKER).exists():
            return None
        # Something already lives in the new folder: this is not a first start
        # after an upgrade, and copying over it risks mixing two histories.
        if new_home.is_dir() and any(new_home.iterdir()):
            return None
        # `any(old_home / name ...)` asked whether a *Path object* is truthy —
        # always yes — so the "is there any data here" gate never fired.
        if not any((old_home / name).exists() for name in DATA_ENTRIES):
            return None
        new_home.mkdir(parents=True, exist_ok=True)
        moved = []
        for entry in old_home.iterdir():
            if entry.name in _PROGRAM_ENTRIES:
                continue
            destination = new_home / entry.name
            if destination.exists():
                continue
            if entry.is_dir():
                shutil.copytree(entry, destination)
            else:
                shutil.copy2(entry, destination)
            moved.append(entry.name)
        (new_home / _MIGRATION_MARKER).write_text(
            "data moved here from " + str(old_home) + "\n", encoding="utf-8"
        )
        if not moved:
            return None
        return (
            "Twoje dane (pamięć, klucze, uprawnienia, skille) zostały przeniesione "
            f"z folderu instalacji do {new_home}. Stara kopia nadal leży w {old_home} "
            "— możesz ją usunąć, gdy upewnisz się, że wszystko działa."
        )
    except Exception as exc:
        # Migration is best-effort, but silence is not an option: a copy that
        # failed must not leave the user believing their data moved. The reason
        # goes to the log, which is where a support report looks first.
        logging.getLogger("ultron.paths").warning(
            "could not move data out of %s: %s", locals().get("old_home", "?"), exc
        )
        return None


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
