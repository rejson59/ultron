"""Copy a running build into a permanent home, then make it launchable.

The installer is not a separate program. ``ultron.exe`` on its own *is* the
installer: run it somewhere and it offers to move the whole application into a
folder you pick, add itself to the Start Menu, and then never be a loose
download again.

Two properties matter more than they look:

* **Nothing is deleted before it is replaced.** The payload is copied next to
  the target — into a sibling directory that does not collide with running
  files — and only then swapped in. Interrupt it halfway and you have either
  the old install or a stray ``.ultron-new`` folder, never a broken app.
* **The answer is always written down.** A silent first run that does nothing
  is indistinguishable from a crash. Every path through this module records
  what happened, and the caller is expected to show it.

A third property was added after a bug that made the installer useless: an
install over a **different** previous location used to leave the old folder and
its Start Menu entry pointing at it, so "the new version" could be an old
program started from an old shortcut. :func:`reinstall` removes every previous
Ultron it can find before installing, and :func:`install` now replaces the
shortcut instead of assuming the one on disk is already correct.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

WEB_FILES = ("index.html", "manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png")


class InstallError(RuntimeError):
    """Something went wrong that the user needs to read, not decode."""


# ── where things are ──────────────────────────────────────────────────
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def running_executable() -> Path:
    """The .exe the user actually launched (not PyInstaller's unpacked copy)."""
    return Path(sys.executable).resolve()


def bundle_root() -> Path:
    """The directory this build carries its payload in.

    A one-file PyInstaller build unpacks to ``sys._MEIPASS``; a one-dir build
    keeps files next to the executable. Both look the same from here.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass).resolve() if meipass else running_executable().parent


def payload_files() -> List[Path]:
    """Everything that has to travel for the install to be self-contained.

    Resolved from the running build rather than from a manifest, so a build
    that forgot to bundle the web UI fails loudly here instead of installing
    an app with a broken page.
    """
    root = bundle_root()
    required = [root / "ultron" / "web" / name for name in WEB_FILES]
    missing = [p.name for p in required if not p.is_file()]
    if missing:
        raise InstallError(
            "this build is incomplete — the web UI is missing ("
            + ", ".join(missing)
            + "). Rebuild with packaging/ultron.spec."
        )
    items = [root / "ultron" / "web", root / "ultron" / "gui" / "assets"]
    for optional in (root / "README.md", root / "LICENSE", root / "assets"):
        if optional.exists():
            items.append(optional)
    return [p for p in items if p.exists()]


def default_install_dir() -> Path:
    """Where most people will accept, so the dialog opens somewhere sensible.

    Deliberately *not* the data folder. On Windows both used to resolve to
    ``%LOCALAPPDATA%\\Ultron``, so the program and the user's memory, keys and
    skills shared one directory — and every upgrade, reinstall or uninstall that
    replaced or removed the program took the data with it.

    The program goes under ``Programs``; user data stays in
    ``paths.ultron_home()``, one level up and never touched by an install.
    """
    from .paths import per_user_base

    base = per_user_base()
    if sys.platform == "win32":
        return base / "Programs" / "Ultron"
    if sys.platform == "darwin":
        return base / "Ultron"
    return base / "ultron"


def old_default_install_dirs() -> List[Path]:
    """Where the default install lived before the program moved under ``Programs``.

    The rewrite sent Windows installs to ``%LOCALAPPDATA%\\Programs\\Ultron``, but
    a copy installed before it is still sitting in ``%LOCALAPPDATA%\\Ultron`` —
    a folder no marker and no current default names, so every upgrade left it
    behind with a Start Menu history pointing into it. Ownership is still
    proven by the executable, never by the name alone.
    """
    from .paths import per_user_base

    base = per_user_base()
    return [base / "Ultron", base / "ultron"]


def _marker_path() -> Path:
    from .paths import ultron_home

    return ultron_home() / "install.json"


def installed_at() -> Optional[Path]:
    """The recorded install location, or None if this copy is not installed.

    Deliberately trusts the marker only if the folder it names still holds an
    executable: an install that was dragged to the bin must offer to install
    again rather than reporting success forever.
    """
    marker = _marker_path()
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    target = Path(data.get("path", ""))
    if data.get("exe") and (target / data["exe"]).is_file():
        return target
    return None


def is_installed() -> bool:
    return installed_at() is not None


def already_running_from(target: Path) -> bool:
    """True when the current executable already lives in the target folder."""
    try:
        return running_executable().parent.resolve() == Path(target).resolve()
    except OSError:
        return False


# ── finding old copies ────────────────────────────────────────────────
def _previous_target(marker: Path) -> Optional[Path]:
    """The install path recorded in a marker file, whether or not it still works.

    :func:`installed_at` deliberately forgets a folder whose executable is gone,
    because the app should then offer to install again. A full reinstall needs
    the opposite: it has to know that a stale folder exists in order to remove
    it. Same file, different question.
    """
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    recorded = data.get("path")
    if not recorded:
        return None
    return Path(recorded)


def previous_installs() -> List[Path]:
    """Every installed copy this machine still records or clearly still has.

    Four sources, because an old Ultron can hide in four places:

    * ``install.json`` — what this or a previous install wrote down. Its folder
      may be gone, in which case there is nothing to remove.
    * the *default* folder — someone who installed once and then moved the
      folder by hand leaves no marker at all, but the app is still there.
    * the *old* default folder — installs from before the program moved under
      ``Programs``; their marker sits inside the folder itself, where nobody
      looks, so the copy outlives every upgrade. This was the gap that left
      "all old versions" not quite all.
    * any ``*.ultron-old`` / ``*.ultron-new`` sibling left by an interrupted
      swap, which no marker ever names.

    Returns real, existing directories only, de-duplicated, never the folder
    this process currently runs from.
    """
    candidates: List[Path] = []
    recorded = _previous_target(_marker_path())
    if recorded is not None:
        candidates.append(recorded)
    candidates.append(default_install_dir())
    candidates.extend(old_default_install_dirs())
    found: List[Path] = []
    seen: set = set()
    for candidate in candidates:
        try:
            resolved = Path(candidate).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        # A folder that is not ours must never be deleted. "Ultron" as a name
        # is not enough: require the executable the marker would name, so a
        # user folder that merely shares the name is left alone.
        names = {"ultron", "ultron.exe"}
        if not any((resolved / name).exists() for name in names):
            continue
        found.append(resolved)
        for junk in (".ultron-old", ".ultron-new"):
            sibling = resolved.parent / (resolved.name + junk)
            if sibling.is_dir() and sibling not in seen:
                seen.add(sibling)
                found.append(sibling)
    return found


def _removable(target: Path) -> bool:
    """Can this copy be deleted right now?

    A running executable is locked on Windows and deleting the folder of the
    process doing the asking is a bad idea everywhere. The answer is no rather
    than an exception, because the caller has to keep going and report it.
    """
    return not already_running_from(target)


def remove_previous_installs(
    keep: Optional[Path] = None,
    report: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    """Delete every old Ultron folder, keeping user data untouched.

    ``keep`` is the folder about to be installed into: replacing that one is
    the ordinary upgrade path and is handled by the atomic swap, not by a
    delete-then-install that would leave a gap where a crash fits.
    """
    messages: List[str] = []

    def say(text: str) -> None:
        messages.append(text)
        if report:
            report(text)

    keep_resolved: Optional[Path] = None
    if keep is not None:
        try:
            keep_resolved = Path(keep).expanduser().resolve()
        except (OSError, RuntimeError):
            keep_resolved = None

    # Data first, deletion after. The pre-rewrite Windows layout kept memory,
    # keys and skills *inside* the program folder, so a folder here can hold the
    # only copy of everything the user taught the agent. The migration copies
    # it out and marks it done; anything still holding the only copy is kept
    # below even when it is otherwise obsolete — a leftover program is
    # recoverable, a deleted memory is not.
    try:
        from . import paths

        moved = paths.migrate_data_out_of_the_install_folder()
        if moved:
            say(moved)
    except Exception as exc:  # a broken migration must not abort the install
        say(f"nie udało się przenieść danych ze starego folderu: {exc}")

    try:
        from . import shortcut

        shortcuts = shortcut.uninstall_shortcuts()
    except Exception as exc:  # a shortcut is never a reason to abandon a reinstall
        shortcuts = 0
        say(f"starych skrótów nie udało się usunąć: {exc}")

    removed: List[str] = []
    blocked: List[str] = []
    kept: List[str] = []
    for target in previous_installs():
        if keep_resolved is not None and target == keep_resolved:
            continue
        if not _removable(target):
            blocked.append(str(target))
            say(f"pominięto {target} — program właśnie z niego działa")
            continue
        if _holds_the_only_copy_of_data(target):
            kept.append(str(target))
            say(
                f"zostawiam {target} — to jedyne miejsce z Twoimi danymi "
                "(pamięć, klucze, skille). Nic w nim nie kasuję."
            )
            continue
        shutil.rmtree(target, ignore_errors=True)
        if target.exists():
            blocked.append(str(target))
            say(f"nie udało się usunąć {target} — pliki są w użyciu")
            continue
        removed.append(str(target))
        say(f"usunięto starą instalację: {target}")

    return {
        "shortcuts": shortcuts,
        "removed": removed,
        "blocked": blocked,
        "kept": kept,
        "messages": messages,
    }


def _holds_the_only_copy_of_data(folder: Path) -> bool:
    """True when deleting ``folder`` would delete the only copy of user data.

    The migration marker in the data folder is the proof that the data already
    lives somewhere safe. Without it, a folder that still holds a memory.db or
    an .env must survive the cleanup no matter how obsolete its program is.
    """
    from .paths import DATA_ENTRIES, _MIGRATION_MARKER, ultron_home

    if not any((folder / name).exists() for name in DATA_ENTRIES):
        return False
    return not (ultron_home() / _MIGRATION_MARKER).exists()


# ── doing it ──────────────────────────────────────────────────────────
def _copy_payload(target: Path, report: Callable[[str], None]) -> Path:
    """Copy the payload into a sibling staging folder. Returns the staging path."""
    staging = target.parent / (target.name + ".ultron-new")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    root = bundle_root()
    for item in payload_files():
        try:
            relative = item.relative_to(root)
        except ValueError:
            relative = Path(item.name)
        destination = staging / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if item.is_dir():
            shutil.copytree(item, destination, dirs_exist_ok=True)
        else:
            shutil.copy2(item, destination)
        report(f"copied {relative.as_posix()}")
    # The layout the app expects next to the executable: web/ and gui/ at the
    # top level. The bundle keeps them nested under ultron/, so unpack them.
    for name in ("web", "gui"):
        nested = staging / "ultron" / name
        if nested.is_dir():
            destination = staging / name
            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            shutil.copytree(nested, destination)

    # The executable itself. Copying only the payload would produce an install
    # folder with data in it and nothing to run — which is exactly what the
    # first version did, and what the tests caught.
    exe = running_executable()
    if not (staging / exe.name).exists():
        shutil.copy2(exe, staging / exe.name)
        report(f"copied {exe.name}")
    return staging


def _swap_in(staging: Path, target: Path, report: Callable[[str], None]) -> None:
    """Replace the target with the staged copy, keeping the old one until it works."""
    retired: Optional[Path] = None
    if target.exists():
        retired = target.parent / (target.name + ".ultron-old")
        if retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
        try:
            target.rename(retired)
        except OSError as exc:
            # On Windows a running executable cannot be replaced. Say so plainly
            # instead of leaving the user with a half-copied install.
            raise InstallError(
                f"nie mogę podmienić folderu {target} — wygląda na to, że program z niego działa. "
                f"Zamknij Ultrona i spróbuj ponownie ({exc})"
            ) from exc
    staging.rename(target)
    report(f"installed into {target}")
    if retired:
        shutil.rmtree(retired, ignore_errors=True)


def install(
    target: Path,
    *,
    create_shortcuts: bool = True,
    report: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    """Install this build into ``target`` and make it launchable.

    Returns a dict with ``ok`` plus what happened, which the caller writes down.
    An existing install in the same folder is replaced atomically; an install
    somewhere *else* is removed first, because leaving it behind means the old
    Start Menu entry can keep launching an old program.
    """
    messages: List[str] = []

    def say(text: str) -> None:
        messages.append(text)
        if report:
            report(text)

    target = Path(target).expanduser().resolve()
    if not is_frozen():
        raise InstallError("instalacja działa tylko z gotowej aplikacji (.exe), nie ze źródeł")
    if already_running_from(target) and installed_at() == target:
        return {"ok": "true", "path": str(target), "messages": messages, "note": "already installed"}

    target.parent.mkdir(parents=True, exist_ok=True)

    # Folders that would otherwise survive with a Start Menu entry pointing at
    # them. Done before the copy so a failure here leaves the old install in
    # place instead of two half-states.
    cleanup = remove_previous_installs(keep=target, report=say)

    staging = _copy_payload(target, say)
    try:
        _swap_in(staging, target, say)
    except Exception:
        # Never leave a half-copied ".ultron-new" folder behind: the user would
        # find it later, not know what it is, and reasonably blame the app.
        shutil.rmtree(staging, ignore_errors=True)
        raise

    result: Dict[str, object] = {"ok": "true", "path": str(target), "messages": messages}
    # Written before the shortcuts: a failed Start Menu entry must not make an
    # otherwise complete install look like it never happened.
    _write_marker(target, result)

    if create_shortcuts:
        try:
            from . import shortcut

            # remove_previous_installs took the old entries away above, so a
            # launch button that still points at a deleted folder would be the
            # one leftover this whole exercise exists to prevent.
            shortcut_result = shortcut.install_shortcuts(executable=target / running_executable().name)
            result["shortcuts"] = shortcut_result
            say("start menu entry created" if shortcut_result.get("ok") == "true" else "no start menu entry")
        except Exception as exc:  # a shortcut is a convenience, not the install
            result["shortcuts"] = {"ok": "false", "error": str(exc)[:200]}
            say(f"start menu entry failed: {exc}")

    # Settings → Installed apps is where everyone looks first when they want
    # an app gone. Missing from that list means "cannot uninstall it", which
    # is exactly the bug report this line exists to retire.
    try:
        from . import __version__, arp

        listed = arp.register(target, running_executable().name, __version__)
        result["app_list"] = {"ok": "true" if listed else "false"}
        say("added to Installed apps" if listed else "no Installed apps entry (shortcuts still work)")
    except Exception as exc:  # the listing is a convenience, not the install
        result["app_list"] = {"ok": "false", "error": str(exc)[:200]}
        say(f"Installed apps entry failed: {exc}")

    result["cleanup"] = cleanup
    _write_marker(target, result)  # again, now that the shortcut result is known
    return result


def reinstall(
    target: Optional[Path] = None,
    *,
    create_shortcuts: bool = True,
    report: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    """Delete every previous Ultron, then install this build from scratch.

    The difference from :func:`install` is intent, not implementation: this is
    the path for "it does not start and I want a clean one", so it says out loud
    what it removed and refuses to pretend when it could not remove something.

    User data — memory, keys, permissions, forged skills — is deliberately not
    touched. A reinstall that wiped them would turn fixing a broken start into
    losing everything you taught it.
    """
    messages: List[str] = []

    def say(text: str) -> None:
        messages.append(text)
        if report:
            report(text)

    if not is_frozen():
        raise InstallError("reinstalacja działa tylko z gotowej aplikacji (.exe), nie ze źródeł")

    destination = Path(target).expanduser() if target else default_install_dir()
    destination = destination.resolve()

    # `install` re-runs the lookup itself; calling it here first would remove
    # the folders twice. Instead let install own the cleanup and report a
    # single, ordered list of what happened.
    result = install(destination, create_shortcuts=create_shortcuts, report=say)
    cleanup = result.get("cleanup") or {}
    blocked = cleanup.get("blocked") or [] if isinstance(cleanup, dict) else []

    result["reinstalled"] = True
    if blocked:
        say("")
        say("Część starych plików została, bo system ich nie pozwolił usunąć:")
        for path in blocked:
            say(f"  {path}")
        say("Zamknij wszystkie kopie Ultrona i uruchom reinstalację jeszcze raz.")
    kept = cleanup.get("kept") or [] if isinstance(cleanup, dict) else []
    if kept:
        say("")
        say("Te foldery zostawiłem celowo — to jedyne miejsce z Twoimi danymi:")
        for path in kept:
            say(f"  {path}")
        say("Uruchom nową wersję raz: przeniesie dane do nowego miejsca, a potem")
    say("")
    say("Twoje dane (pamięć, klucze, uprawnienia) zostały nietknięte.")
    return result


def _schedule_self_clean(target: Path) -> List[str]:
    """Ask Windows to remove the install folder after this process exits.

    The uninstaller launched from the folder it is uninstalling cannot delete
    its own running .exe — Windows holds a lock on it. The old answer was to
    tell the user to run uninstall "from somewhere else", which is a riddle,
    not a fix. A hidden `rd` two seconds after this process exits just works.
    Returns the command it scheduled (empty when there is nothing to do or
    the spawn failed), so callers can report the truth either way.
    """
    if sys.platform != "win32":
        return []
    command = [
        "cmd.exe",
        "/c",
        f'ping -n 3 127.0.0.1 >nul & rd /s /q "{target}"',
    ]
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0),
            close_fds=True,
        )
        return command
    except Exception:
        return []  # the caller still reports what was removed and what remains


def _write_marker(target: Path, result: Dict[str, object]) -> None:
    marker = _marker_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "path": str(target),
        "exe": running_executable().name,
        "installed_at": time.time(),
        "shortcuts": result.get("shortcuts"),
    }
    marker.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def uninstall(remove_files: bool = True) -> Dict[str, object]:
    """Remove shortcuts and, optionally, the installed files. Keeps user data."""
    from . import arp, shortcut

    removed_shortcuts = shortcut.uninstall_shortcuts() if shortcut.shortcuts_installed() else 0
    arp.unregister()  # Settings → Installed apps must stop listing it
    target = installed_at()
    removed_files = False
    blocked = False
    self_clean: List[str] = []
    if remove_files and target and target.exists():
        if already_running_from(target):
            # Windows holds a lock on a running .exe, so this is not a bug to
            # work around — it is a fact to route around: the folder finishes
            # going away the moment this process does.
            blocked = True
            self_clean = _schedule_self_clean(target)
        else:
            shutil.rmtree(target, ignore_errors=True)
            removed_files = not target.exists()
    marker = _marker_path()
    if marker.exists():
        marker.unlink()
    return {
        "ok": "true",
        "shortcuts": removed_shortcuts,
        "files": removed_files,
        "blocked_by_running_copy": blocked,
        "self_clean": self_clean,
        "kept_data": True,
    }
