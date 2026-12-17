"""Error and info dialogs that work even when the app cannot draw its own UI.

A failure the user cannot see is indistinguishable from the program doing
nothing — and "nothing happens when I click setup" is the worst bug report to
earn, because the person has no way to tell a slow install from a dead one.
When Ultron breaks before its window exists, the message must still arrive.

The backend chain degrades on purpose: the app toolkit (tkinter) first, then
the operating system's own message box — always present on Windows — and only
then the console, which a windowed build does not have. Every step is allowed
to fail; ``show_error`` never raises, because it is called from failure paths
where another exception would simply erase the first one.
"""

from __future__ import annotations

import sys
from typing import Callable, List

# MB_OK | MB_ICONERROR / MB_ICONINFORMATION — the values are constants of the
# Win32 API and stable since Windows 2000; spelled out so no extra import of
# ctypes.wintypes is needed at failure time.
_MB_ICONERROR = 0x00000010
_MB_ICONINFORMATION = 0x00000040


def _try_tk(message: str, title: str, icon: int) -> bool:
    """Tkinter message box. False when tkinter or a display is unavailable."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            if icon == _MB_ICONERROR:
                messagebox.showerror(title, message)
            else:
                messagebox.showinfo(title, message)
        finally:
            root.destroy()
        return True
    except Exception:
        return False


def _try_native(message: str, title: str, icon: int) -> bool:
    """The operating system's own message box. Windows only; False elsewhere.

    This is the layer that must not depend on python packaging in any way: a
    frozen build missing tkinter, a Tcl broken by an antivirus, an import that
    exploded halfway — none of it may silence the last-resort dialog.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, title, icon)  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


def _try_console(message: str, title: str, icon: int) -> bool:
    """Last resort: the message at least lands in stderr or the log file."""
    del icon  # a terminal has no icons
    try:
        print(f"{title}: {message}", file=sys.stderr)
        return True
    except Exception:
        return False


def _backends() -> List[Callable[[str, str, int], bool]]:
    # On Windows the OS message box comes FIRST. Tcl can wedge (a frozen
    # build's Tk() has hung on a real machine with the process alive and no
    # window at all), and a failure reporter that hangs is silence in a
    # costume. MessageBoxW has no toolkit to wedge; tkinter is the fallback
    # for slim Windows builds and the primary on Unix, where there is no
    # MessageBoxW at all.
    if sys.platform == "win32":
        return [_try_native, _try_tk, _try_console]
    return [_try_tk, _try_console]


def show_error(message: str, title: str = "Ultron") -> bool:
    """Show an error dialog; True when some backend displayed it. Never raises."""
    return _show(message, title, _MB_ICONERROR)


def show_info(message: str, title: str = "Ultron") -> bool:
    """Show an informational dialog; True when some backend displayed it. Never raises."""
    return _show(message, title, _MB_ICONINFORMATION)


def announce(message: str, title: str = "Ultron") -> bool:
    """Show the outcome when no console is attached to have seen the prints.

    A windowed build has no stdout worth the name: a person who just clicked
    through Settings → Uninstall deserves a confirmation, not silence. A real
    terminal already reported, so this stays out of its way — and under pytest
    it stays away entirely, because a modal dialog nobody clicks is a hung CI
    job, not a test.
    """
    import os

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        out = sys.stdout
        if out is not None and getattr(out, "isatty", lambda: False)():
            return False
    except Exception:
        pass  # a stream that cannot even answer isatty counts as "no console"
    return show_info(message, title)


def _show(message: str, title: str, icon: int) -> bool:
    for backend in _backends():
        try:
            if backend(message, title, icon):
                return True
        except Exception:
            continue
    return False
