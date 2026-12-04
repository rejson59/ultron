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

datas = [
    (str(ROOT / "src" / "ultron" / "web"), "ultron/web"),
    # The application icon is looked up relative to the package, so it has to
    # travel with it — otherwise a frozen build shows a blank window icon.
    (str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png"), "ultron/gui/assets"),
    (str(ROOT / "README.md"), "."),
]

excludes = [
    "PyQt6",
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

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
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
    icon=str(ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png") if (ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png").exists() else None,
)
