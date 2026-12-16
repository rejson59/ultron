"""Windows "Installed apps" (Add/Remove Programs) registration.

An app the operating system does not know about cannot be uninstalled from
the place everyone looks first — Settings → Installed apps. The user is left
hunting for the folder, which is exactly the report this module exists to
retire: "Ultron is not in the installed apps list, so I cannot uninstall the
old version".

The entry lives in ``HKCU`` (per-user) on purpose: writing to ``HKLM`` needs
an elevation prompt, and a per-user install that suddenly asks for admin
rights to register its own uninstaller has its priorities backwards.

The value list is a pure function so the shape of the entry can be pinned by
tests on every platform; only the thin ``register``/``unregister`` edges touch
the real registry, and only on Windows.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Optional

# Per-user, so no elevation prompt; the same key the Settings app reads.
KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Ultron"


def entry_values(install_dir: Path, exe_name: str, version: str) -> Dict[str, object]:
    """The Add/Remove Programs record for an install in ``install_dir``.

    Pure: this is the contract tests pin. ``UninstallString`` quotes the path
    (it will contain spaces on any sane machine) and runs the same CLI
    command a user could type — the installed app is its own uninstaller.
    """
    exe = Path(install_dir) / exe_name
    quoted = f'"{exe}"'
    size_kb = 0
    try:
        size_kb = sum(f.stat().st_size for f in Path(install_dir).rglob("*") if f.is_file()) // 1024
    except OSError:
        pass
    return {
        "DisplayName": "Ultron",
        "DisplayVersion": version,
        "DisplayIcon": str(exe),
        "Publisher": "Ultron",
        "InstallLocation": str(install_dir),
        "UninstallString": f"{quoted} uninstall",
        "QuietUninstallString": f"{quoted} uninstall --quiet",
        "EstimatedSize": size_kb,
        "NoModify": 1,
        "NoRepair": 1,
    }


def _winreg() -> Optional[object]:
    """The winreg module on Windows, None everywhere else. Never raises."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        return winreg
    except Exception:
        return None


def register(install_dir: Path, exe_name: str, version: str) -> bool:
    """Write the entry; True when it is in the registry afterwards."""
    winreg = _winreg()
    if winreg is None:
        return False
    try:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY_PATH)
        try:
            for name, value in entry_values(install_dir, exe_name, version).items():
                kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
                winreg.SetValueEx(key, name, 0, kind, value)
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


def unregister() -> bool:
    """Remove the entry; True when it is gone afterwards. Idempotent."""
    winreg = _winreg()
    if winreg is None:
        return False
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY_PATH)
        return True
    except FileNotFoundError:
        return True  # already gone counts as the goal state
    except Exception:
        return False
