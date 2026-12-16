"""Make Ultron look like a real installed application, not a loose .exe.

Three separate problems, three separate pieces:

* **Windows** needs a shortcut in the Start-menu Programs folder, created with
  the Windows Script Host (``WScript.Shell``). That is what puts the app in the
  Start-menu app list with a proper icon. Explorer's ``shell:AppsFolder`` also
  lists it once pinned, which the shortcut makes possible.
* **Linux** needs a ``.desktop`` entry in ``~/.local/share/applications`` plus
  the icon in the hicolor theme so the shell can find it by name.
* **macOS** is handled by the .app bundle that PyInstaller can produce; here we
  only offer the shortcut equivalent (an alias in ``~/Applications``).

Everything is idempotent and reversible: ``uninstall_shortcuts()`` removes what
``install_shortcuts()`` created and nothing else.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

APP_NAME = "Ultron"
APP_ID = "ultron"
DESCRIPTION = "Self-evolving personal AI — forge, heal, and talk to your own agent."


def icon_path() -> Path:
    """Always ships inside the package, so a frozen build has it too.

    The multi-size .ico is what a Windows shortcut wants — 16 px for menus up
    to 256 px for the taskbar from one file. The png is the fallback where no
    .ico reader exists.
    """
    base = Path(__file__).resolve().parent / "gui" / "assets"
    ico = base / "ultron.ico"
    return ico if ico.is_file() else base / "ultron.png"


def _frozen_exe(executable: Optional[Path] = None) -> Path:
    return Path(executable).resolve() if executable else Path(sys.executable).resolve()


# ── Windows ───────────────────────────────────────────────────────────────
def _windows_start_menu_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def _install_windows(executable: Optional[Path] = None) -> Dict[str, str]:
    exe = _frozen_exe(executable) if getattr(sys, "frozen", False) else Path(sys.executable)
    target = _windows_start_menu_dir() / f"{APP_NAME}.lnk"
    target.parent.mkdir(parents=True, exist_ok=True)

    # Arguments differ for a frozen exe (open the GUI) and a source install
    # (python -m ultron.cli gui).
    frozen = bool(getattr(sys, "frozen", False))
    arguments = "" if frozen else '-c "from ultron.cli import main; main([\\"gui\\"])"'

    script = f"""
$ErrorActionPreference = "Stop"
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut("{target}")
$sc.TargetPath = "{exe}"
$sc.Arguments = '{arguments}'
$sc.WorkingDirectory = "{exe.parent if frozen else Path.home()}"
$sc.IconLocation = "{icon_path()},0"
$sc.Description = "{DESCRIPTION}"
$sc.Save()
Write-Output "created {target}"
"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        # A console window flashing over the installer every time a shortcut is
        # written looks like malware doing something. The work is invisible;
        # the window that shows it must be too.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        return {"ok": "false", "error": (result.stderr or result.stdout).strip()[:400]}

    # An ordinary shortcut still lives in a folder. Pinning it to the taskbar
    # is intentionally not automated: Windows blocks scripted taskbar pins.
    return {
        "ok": "true",
        "path": str(target),
        "note": "Ultron now appears in the Start menu. Right-click it to pin to the taskbar.",
    }


# ── Linux ─────────────────────────────────────────────────────────────────
def _install_linux() -> Dict[str, str]:
    applications = Path.home() / ".local" / "share" / "applications"
    icons = Path.home() / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps"
    applications.mkdir(parents=True, exist_ok=True)
    icons.mkdir(parents=True, exist_ok=True)

    icon_target = icons / f"{APP_ID}.png"
    shutil.copyfile(icon_path(), icon_target)

    if getattr(sys, "frozen", False):
        exec_line = f'"{_frozen_exe()}"'
    else:
        exec_line = f'"{_frozen_exe()}" -m ultron.cli gui'

    entry = applications / f"{APP_ID}.desktop"
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"Comment={DESCRIPTION}\n"
        f"Exec={exec_line}\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Development;Utility;\n"
        "StartupWMClass=Ultron\n",
        encoding="utf-8",
    )
    entry.chmod(0o755)
    refresh = shutil.which("update-desktop-database")
    if refresh:
        subprocess.run([refresh, str(applications)], capture_output=True)
    return {"ok": "true", "path": str(entry), "icon": str(icon_target)}


# ── macOS ─────────────────────────────────────────────────────────────────
def _install_macos() -> Dict[str, str]:
    apps = Path.home() / "Applications"
    apps.mkdir(parents=True, exist_ok=True)
    target = apps / f"{APP_NAME}.app"
    if getattr(sys, "frozen", False):
        return {"ok": "false", "error": "the .app bundle already exists; nothing to link"}
    # A minimal bundle that launches the CLI's GUI entry point.
    contents = target / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    for folder in (macos, resources):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(icon_path(), resources / "ultron.png")
    launcher = macos / APP_ID
    launcher.write_text(
        "#!/bin/sh\n"
        f'exec "{_frozen_exe()}" -m ultron.cli gui "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    (contents / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        "<plist version=\"1.0\"><dict>\n"
        f"  <key>CFBundleName</key><string>{APP_NAME}</string>\n"
        f"  <key>CFBundleIdentifier</key><string>dev.{APP_ID}</string>\n"
        "  <key>CFBundleExecutable</key><string>ultron</string>\n"
        "  <key>CFBundleIconFile</key><string>ultron</string>\n"
        "  <key>CFBundlePackageType</key><string>APPL</string>\n"
        "</dict></plist>\n",
        encoding="utf-8",
    )
    return {"ok": "true", "path": str(target)}


# ── public API ────────────────────────────────────────────────────────────
def install_shortcuts(executable: Optional[Path] = None) -> Dict[str, str]:
    """Create the launcher entries.

    ``executable`` matters after an install: the shortcut must point at the
    installed copy, not at the loose download the user started.
    """
    system = platform.system()
    if system == "Windows":
        return _install_windows(executable)
    if system == "Linux":
        return _install_linux()
    if system == "Darwin":
        return _install_macos()
    return {"ok": "false", "error": f"unsupported platform: {system}"}


def shortcut_paths() -> List[Path]:
    system = platform.system()
    if system == "Windows":
        return [_windows_start_menu_dir() / f"{APP_NAME}.lnk"]
    if system == "Linux":
        home = Path.home()
        return [
            home / ".local" / "share" / "applications" / f"{APP_ID}.desktop",
            home / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / f"{APP_ID}.png",
        ]
    if system == "Darwin":
        return [Path.home() / "Applications" / f"{APP_NAME}.app"]
    return []


def shortcuts_installed() -> bool:
    paths = shortcut_paths()
    return bool(paths) and all(p.exists() for p in paths)


def uninstall_shortcuts() -> int:
    removed = 0
    for path in shortcut_paths():
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
        elif path.exists():
            path.unlink(missing_ok=True)
            removed += 1
    return removed
