# PyInstaller spec for a one-file Ultron binary.
#
# Design notes:
#  * onefile: a single executable is what makes a "download and run" story work
#    for non-technical users. The cost is a slower first start; acceptable.
#  * The PWA lives inside the package because `ultron serve` resolves it with
#    Path(__file__).parent/"web" — it has to be bundled, not assumed on disk.
#  * Optional integrations (PyQt6, faster-whisper, MCP servers) are excluded:
#    they are large, and a missing optional import is already handled gracefully.

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent

hidden = collect_submodules("ultron")

# Collect Qt only when it is actually installed. The release workflow installs
# '.[all]', which includes the GUI extra; a slim build skips it and still runs.
try:
    import PyQt6  # noqa: F401

    hidden += collect_submodules("PyQt6")
    _have_qt = True
except Exception:
    _have_qt = False

datas = [
    (str(ROOT / "src" / "ultron" / "web"), "ultron/web"),
    # The application icon is looked up relative to the package, so it has to
    # travel with it — otherwise a frozen build shows a blank window icon.
    (str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png"), "ultron/gui/assets"),
    # The multi-size .ico: the icon embedded in the .exe itself and the one
    # the tray and the Start-menu shortcut load at runtime.
    (str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.ico"), "ultron/gui/assets"),
    # The 35 bundled skills are the sidebar's whole content. A build that
    # forgot them installs looking empty — every screenshot in docs/gui shows
    # a populated list that a real download did not have.
    (str(ROOT / "src" / "ultron" / "skills" / "builtin"), "ultron/skills/builtin"),
    (str(ROOT / "README.md"), "."),
]

excludes = [
    # PyQt6 is NOT excluded: a windowed build whose GUI is missing produced a
    # console that flashed and vanished. It is collected only if installed, so
    # a slim build still works — it just reports that, in the log, instead.
    "PySide6",
    "faster_whisper",
    "ctranslate2",
    "torch",
    "numpy.tests",
    "matplotlib",
    "notebook",
    "IPython",
]

a = Analysis(
    [str(ROOT / "packaging" / "entrypoint.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

# A one-file build spends its first 10-30 seconds unpacking itself, before a
# single line of our code runs. The blank screen that leaves is exactly what
# "klikam setup i nic się nie dzieje" sounds like. The splash is the missing
# "loading" — bundled only on Windows (PyInstaller has no splash on macOS),
# and only when the toolkit needed to draw it is available: a nicety must
# never be able to break a build.
splash = None
try:
    import sys

    if sys.platform == "win32":
        from PyInstaller.building.splash import Splash

        splash = Splash(
            str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png"),
            binaries=a.binaries,
            datas=a.datas,
            text_pos=(58, 238),
            text_size=12,
            text_color="#c8a24a",
            text_default="Ładowanie Ultrona…",
            minify_script=True,
            always_on_top=True,
            # The wizard is tkinter: give the splash the full toolkit so both
            # draw from one complete Tcl/Tk instead of a minimal one that the
            # wizard's own Tk() then trips over.
            full_tk=True,
        )
except Exception:
    splash = None

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    *( [splash, splash.binaries] if splash is not None else [] ),
    [],
    name="ultron",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # a desktop app, not a console window
    disable_windowed_traceback=True,   # errors go to our log, not a popup
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.ico") if (ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.ico").exists() else None,
)
