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
"""

from __future__ import annotations

import json
import os
import shutil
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
    """Where most people will accept, so the dialog opens somewhere sensible."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base.replace("\\", "/")) / "Ultron"
    if sys.platform == "darwin":
        return Path.home() / "Applications" / "Ultron"
    return Path.home() / ".local" / "share" / "ultron"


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

            shortcut_result = shortcut.install_shortcuts(executable=target / running_executable().name)
            result["shortcuts"] = shortcut_result
            say("start menu entry created" if shortcut_result.get("ok") == "true" else "no start menu entry")
        except Exception as exc:  # a shortcut is a convenience, not the install
            result["shortcuts"] = {"ok": "false", "error": str(exc)[:200]}
            say(f"start menu entry failed: {exc}")

    _write_marker(target, result)  # again, now that the shortcut result is known
    return result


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
    from . import shortcut

    removed_shortcuts = shortcut.uninstall_shortcuts() if shortcut.shortcuts_installed() else 0
    target = installed_at()
    removed_files = False
    blocked = False
    if remove_files and target and target.exists():
        if already_running_from(target):
            # Windows holds a lock on a running .exe, so this is not a bug to
            # work around — it is a fact to explain, with the way out.
            blocked = True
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
        "kept_data": True,
    }
