"""The first screen a downloaded Ultron shows: where should it live?

A downloaded ``.exe`` that quietly installs itself wherever it feels like is
rude; one that silently does nothing is worse. This asks once, in plain Polish,
shows what it is about to do, and reports the result — including the path of the
log file, so a failure is something you can send rather than describe.

Written with tkinter on purpose: it ships with CPython, so the wizard works even
when the GUI toolkit is missing or broken, which is exactly when you need it.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

import os

from . import installer

logger = logging.getLogger(__name__)

#: Set once the wizard window is actually on screen — or the headless path has
#: taken over with its own feedback. A Tk() that wedges shows nothing at all,
#: and "nothing at all" is what the user reported: the caller waits on this
#: and speaks up when nothing visible ever arrives.
WINDOW_UP = threading.Event()

#: How long the launcher waits for anything visible from the wizard before it
#: speaks up and carries on into the GUI. Generous: a cold Tk start on a slow
#: disk is seconds, not minutes.
WIZARD_WINDOW_TIMEOUT_S = 25.0


def wizard_title() -> str:
    """The window title names the exact version being installed.

    "Which build am I even running?" is the question every stale Setup.exe
    sitting in a Downloads folder makes urgent — the version belongs in the
    first thing the user's eyes land on.
    """
    from . import __version__

    return f"Ultron {__version__} — instalacja"


def _announce(summary: str) -> None:
    """Show the outcome where a person without a console can still see it.

    The headless wizard runs exactly when the windowed installer cannot open
    tkinter — without this the setup the user clicked would extract, install
    and exit in complete silence. The shared dialogs layer picks the medium:
    the OS message box when there is no console, nothing when a terminal (or a
    test) is already watching.
    """
    from . import dialogs

    dialogs.announce(summary)


def _ui_available() -> bool:
    """Is there a screen to draw on, not merely a tkinter to import?

    On a headless runner tkinter imports fine and then `Tk()` either fails or —
    worse — succeeds against a virtual display and `mainloop()` waits forever
    for a click. That is how the CI job sat on its Test step for forty minutes.
    Importability is necessary and not sufficient.
    """
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if not _has_display(os.name, os.environ):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def _has_display(os_name: str, environ) -> bool:
    """Whether this session has somewhere to put a window.

    Windows always does. Unix might: no DISPLAY and no WAYLAND_DISPLAY means a
    headless machine, where a window would be opened into nothing and waited on.
    """
    if os_name == "nt":
        return True
    return bool(environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY"))


def run_wizard() -> int:
    """Show the installer. Returns 0 when an install happened (or was accepted)."""
    if not _ui_available():
        logger.info("kreator: bez UI — ścieżka headless")
        return _run_headless()

    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    logger.info("kreator: tworzę okno tkinter")
    root = tk.Tk()
    logger.info("kreator: okno utworzone")
    root.title(wizard_title())
    root.geometry("640x460")
    root.minsize(560, 420)

    state: dict = {"target": installer.default_install_dir(), "done": False}

    header = tk.Label(
        root,
        text="ULTRON",
        font=("Segoe UI", 22, "bold"),
        fg="#c8a24a",
        bg="#111114",
        pady=14,
    )
    header.pack(fill="x")

    body = tk.Frame(root, padx=22, pady=16)
    body.pack(fill="both", expand=True)

    tk.Label(
        body,
        text="Ten plik jest jednocześnie instalatorem i programem.\n"
        "Wybierz folder, w którym Ultron ma zamieszkać — przeniesie się tam,\n"
        "założy wpis w menu Start i od tej pory będzie się stamtąd uruchamiał.",
        justify="left",
        anchor="w",
    ).pack(fill="x")

    path_row = tk.Frame(body, pady=14)
    path_row.pack(fill="x")
    path_var = tk.StringVar(value=str(state["target"]))
    entry = ttk.Entry(path_row, textvariable=path_var)
    entry.pack(side="left", fill="x", expand=True)

    def choose() -> None:
        picked = filedialog.askdirectory(initialdir=str(state["target"].parent), mustexist=False)
        if picked:
            path_var.set(picked)

    ttk.Button(path_row, text="Zmień…", command=choose).pack(side="left", padx=(8, 0))

    options = tk.Frame(body, pady=4)
    options.pack(fill="x")
    shortcut_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(options, text="Dodaj skrót do menu Start", variable=shortcut_var).pack(anchor="w")

    # Fresh install by default, because the person running a setup program
    # usually has an old one that stopped working. Left as an unchecked option
    # for the one case where keeping a previous folder is deliberate.
    clean_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        options,
        text="Usuń wszystkie stare wersje Ultrona i zainstaluj od nowa",
        variable=clean_var,
    ).pack(anchor="w")
    tk.Label(
        options,
        text="Twoje dane (pamięć, klucze, uprawnienia) zostają w %USERPROFILE%\\.ultron\n"
        "i nie są ruszane przez instalację ani odinstalowanie.",
        justify="left",
        anchor="w",
        fg="#666",
    ).pack(anchor="w", pady=(6, 0))

    log = tk.Text(body, height=9, wrap="word", state="disabled", bg="#f4f4f6")
    log.pack(fill="both", expand=True, pady=(12, 0))

    def append(text: str) -> None:
        log.configure(state="normal")
        log.insert("end", text + "\n")
        log.see("end")
        log.configure(state="disabled")
        root.update_idletasks()

    buttons = tk.Frame(body, pady=10)
    buttons.pack(fill="x")

    install_btn = ttk.Button(buttons, text="Zainstaluj", width=16)
    install_btn.pack(side="right")
    launch_var = tk.BooleanVar(value=True)
    launch_check = ttk.Checkbutton(buttons, text="Uruchom po instalacji", variable=launch_var)

    def fail(exc: Exception) -> None:
        append("")
        append(f"BŁĄD: {exc}")
        append("Pełny log: " + str(installer._marker_path().parent / "ultron.log"))
        install_btn.configure(state="normal")
        launch_check.pack(side="right", padx=10)
        messagebox.showerror("Ultron", f"Instalacja nie udała się:\n\n{exc}")

    def worker(target: Path, shortcuts: bool, clean: bool) -> None:
        try:
            if clean:
                result = installer.reinstall(target, create_shortcuts=shortcuts, report=append)
            else:
                result = installer.install(target, create_shortcuts=shortcuts, report=append)
        except Exception as exc:  # shown, never swallowed
            # Bind through the default argument: the closure outlives this frame.
            root.after(0, lambda error=exc: fail(error))
            return
        state["done"] = True

        def finish() -> None:
            shortcuts_result = result.get("shortcuts") or {}
            if isinstance(shortcuts_result, dict) and shortcuts_result.get("ok") != "true":
                append("Skrót w menu Start nie powstał: " + str(shortcuts_result.get("error", "?"))[:200])
            append("")
            append(f"Gotowe. Ultron jest w: {target}")
            append(f"Uruchom go z menu Start albo z: {target / installer.running_executable().name}")
            install_btn.configure(text="Zamknij", command=root.destroy)
            install_btn.configure(state="normal")
            if launch_var.get():
                _launch_installed(target)
                root.after(400, root.destroy)

        root.after(0, finish)

    def start() -> None:
        target = Path(path_var.get().strip() or str(installer.default_install_dir())).expanduser()
        if not target.is_absolute():
            messagebox.showerror("Ultron", "Podaj pełną ścieżkę, np. C:\\Programy\\Ultron")
            return
        if installer.already_running_from(target) and installer.is_installed():
            append("Ten program już działa z docelowego folderu — nic do zrobienia.")
            return
        install_btn.configure(state="disabled", text="Instaluję…")
        launch_check.pack_forget()
        if clean_var.get():
            append("Czyszczę stare instalacje, potem instaluję od nowa.")
        append(f"Instaluję do: {target}")
        threading.Thread(
            target=worker,
            args=(target, shortcut_var.get(), clean_var.get()),
            daemon=True,
        ).start()

    install_btn.configure(command=start)
    install_btn.pack(side="right")
    launch_check.pack(side="right", padx=10)

    append("Folder docelowy: " + str(state["target"]))
    append("Kliknij „Zainstaluj”, żeby zacząć.")

    root.lift()
    root.attributes("-topmost", True)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.update_idletasks()
    logger.info("kreator: okno widoczne")
    WINDOW_UP.set()
    root.mainloop()
    logger.info("kreator: zamknięty (done=%s)", state["done"])
    return 0 if state["done"] else 1


def _run_headless() -> int:
    """No screen: install to the default location and print what happened.

    Never under pytest, though. This copies files and writes shortcuts into the
    real user directories; a test run that reached here would install Ultron on
    whatever machine the suite happened to be running on.
    """
    if os.environ.get("PYTEST_CURRENT_TEST"):
        print("Instalacja pominięta: uruchomienie w teście.")
        return 1
    WINDOW_UP.set()  # no window will come, but the path owns the flow
    logger.info("kreator: instalacja headless do %s", installer.default_install_dir())
    target = installer.default_install_dir()

    def say(text: str) -> None:
        print(f"  {text}")

    print(f"Ultron installer — no GUI available, installing to {target}")
    try:
        result = installer.install(target, create_shortcuts=True, report=say)
    except Exception as exc:
        print(f"Installation failed: {exc}")
        _announce(
            f"Instalacja nie udała się: {exc}\n\n"
            f"Pełny log: {installer._marker_path().parent / 'ultron.log'}"
        )
        return 1
    print(f"Done: {result['path']}")
    # Start it now. Ending a clicked setup with "it is installed, go find it"
    # is how a user ends up believing nothing happened.
    launched = _launch_installed(target)
    if launched is not None:
        _announce(f"Gotowe. Ultron jest w: {result['path']}\n\nUruchamiam go teraz.")
    else:
        _announce(f"Gotowe. Ultron jest w: {result['path']}\n\nUruchom go z menu Start.")
    return 0


def _launch_installed(target: Path) -> Optional[subprocess.Popen]:
    """Start the freshly installed copy as its own process and let this one go."""
    exe = target / installer.running_executable().name
    if not exe.is_file():
        return None
    try:
        if sys.platform == "win32":
            return subprocess.Popen([str(exe)], cwd=str(target), close_fds=True)
        return subprocess.Popen([str(exe)], cwd=str(target))
    except Exception:
        return None


def needs_install() -> bool:
    """A frozen build that has not been installed yet should offer to install."""
    return installer.is_frozen() and not installer.is_installed()


# ── the other half of "it does nothing": which window to open ─────────
def gui_available() -> bool:
    """Whether this build carries the desktop shell *and* can display it.

    Two separate questions that a user experiences as one. PyQt6 missing means
    a build without the GUI; PyQt6 present but the platform library missing (a
    Linux box with no ``libxkbcommon``) means a GUI that no one can open. A
    start-up that only knows "the import failed" cannot tell the user which one
    they have, and the fix is different for each.
    """
    try:
        import PyQt6.QtWidgets  # noqa: F401
    except Exception:
        return False
    return True


def gui_import_error() -> Optional[str]:
    """Why the desktop shell is unavailable, in one line, for the dialog."""
    try:
        import PyQt6.QtWidgets  # noqa: F401
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def browser_ui_available() -> bool:
    """The phone PWA ships inside the package, so this is almost always true."""
    try:
        from .paths import ultron_home  # noqa: F401
        from pathlib import Path

        return (Path(__file__).resolve().parent / "web" / "index.html").is_file()
    except Exception:
        return False


def choose_start_mode() -> str:
    """Ask how Ultron should start, then return the answer.

    Returns one of ``"gui"``, ``"browser"``, ``"reinstall"`` or ``"quit"``.

    The dialog exists because a downloaded build without PyQt6 used to start,
    find no window to open, print the explanation to a log file nobody reads
    and exit — indistinguishable from a crash. Asking the question once is
    cheaper than every user reading a log.
    """
    if not _ui_available():
        return "gui" if gui_available() else "browser"

    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Ultron — uruchamianie")
    root.geometry("620x400")
    root.minsize(560, 360)

    choice = {"value": "quit"}

    tk.Label(
        root,
        text="ULTRON",
        font=("Segoe UI", 22, "bold"),
        fg="#c8a24a",
        bg="#111114",
        pady=14,
    ).pack(fill="x")

    body = tk.Frame(root, padx=22, pady=16)
    body.pack(fill="both", expand=True)

    tk.Label(
        body,
        text="Jak chcesz uruchomić Ultrona?",
        font=("Segoe UI", 12, "bold"),
        anchor="w",
    ).pack(fill="x", pady=(0, 10))

    if gui_available():
        ttk.Button(
            body,
            text="Otwórz okno aplikacji (zalecane)",
            command=lambda: (choice.update(value="gui"), root.destroy()),
        ).pack(fill="x", pady=4)
    else:
        problem = gui_import_error() or "nieznany powód"
        reason = tk.Label(
            body,
            text="Ten build nie zawiera części graficznej (PyQt6).\n"
            f"Szczegół: {problem[:160]}",
            justify="left",
            anchor="w",
            fg="#b3261e",
        )
        reason.pack(fill="x", pady=(0, 8))

    if browser_ui_available():
        ttk.Button(
            body,
            text="Otwórz w przeglądarce (działa bez PyQt6)",
            command=lambda: (choice.update(value="browser"), root.destroy()),
        ).pack(fill="x", pady=4)

    ttk.Button(
        body,
        text="Usuń stare wersje i zainstaluj od nowa",
        command=lambda: (choice.update(value="reinstall"), root.destroy()),
    ).pack(fill="x", pady=4)

    ttk.Button(body, text="Zamknij", command=root.destroy).pack(fill="x", pady=4)

    tk.Label(
        body,
        text="Adres przeglądarkowy wypisze się w konsoli po wyborze drugiej opcji.\n"
        "Reinstalacja nie rusza Twojej pamięci, kluczy ani uprawnień.",
        justify="left",
        anchor="w",
        fg="#666",
    ).pack(fill="x", pady=(14, 0))

    root.lift()
    root.attributes("-topmost", True)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return choice["value"]
