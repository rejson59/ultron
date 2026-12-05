"""The installer must move a real tree and never leave a broken folder behind.

These tests fake "frozen": they point the installer at a build directory laid
out like PyInstaller's output, so the copy/swap logic is exercised for real
rather than mocked. Shortcuts are skipped — they touch the host's Start Menu.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from ultron import installer


@pytest.fixture()
def frozen_build(tmp_path, monkeypatch):
    """A directory that looks like an unpacked one-file build."""
    bundle = tmp_path / "meipass"
    web = bundle / "ultron" / "web"
    web.mkdir(parents=True)
    for name in installer.WEB_FILES:
        (web / name).write_text(f"<{name}>", encoding="utf-8")
    assets = bundle / "ultron" / "gui" / "assets"
    assets.mkdir(parents=True)
    (assets / "ultron.png").write_bytes(b"png")
    (bundle / "README.md").write_text("readme", encoding="utf-8")

    exe = tmp_path / "download" / "ultron.exe"
    exe.parent.mkdir()
    exe.write_text("binary", encoding="utf-8")

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(installer, "is_frozen", lambda: True)
    monkeypatch.setattr(installer, "bundle_root", lambda: bundle)
    monkeypatch.setattr(installer, "running_executable", lambda: exe)
    monkeypatch.setattr(installer, "_marker_path", lambda: tmp_path / "home" / "install.json")
    return {"bundle": bundle, "exe": exe, "home": tmp_path / "home"}


def test_install_copies_the_web_ui_and_records_where_it_went(frozen_build, tmp_path):
    target = tmp_path / "Programs" / "Ultron"
    result = installer.install(target, create_shortcuts=False)

    assert result["ok"] == "true"
    assert (target / "web" / "index.html").is_file()
    assert (target / "gui" / "assets" / "ultron.png").is_file()
    assert installer.installed_at() == target.resolve()

    marker = json.loads((tmp_path / "home" / "install.json").read_text(encoding="utf-8"))
    assert marker["path"] == str(target.resolve())
    assert marker["exe"] == "ultron.exe"


def test_installing_twice_replaces_the_old_copy(frozen_build, tmp_path):
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)
    (target / "web" / "index.html").write_text("stale", encoding="utf-8")

    installer.install(target, create_shortcuts=False)
    assert (target / "web" / "index.html").read_text(encoding="utf-8") == "<index.html>"
    # The staging and retired folders must not be left lying around.
    leftovers = [p.name for p in target.parent.iterdir() if ".ultron-" in p.name]
    assert leftovers == []


def test_a_missing_web_ui_fails_before_touching_anything(frozen_build, tmp_path):
    (frozen_build["bundle"] / "ultron" / "web" / "index.html").unlink()
    target = tmp_path / "Ultron"

    with pytest.raises(installer.InstallError) as info:
        installer.install(target, create_shortcuts=False)

    assert "incomplete" in str(info.value)
    assert not target.exists(), "the target must not be created when the payload is bad"


def test_installed_at_forgets_a_folder_that_was_deleted(frozen_build, tmp_path):
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)
    assert installer.is_installed()

    import shutil

    shutil.rmtree(target)
    assert installer.installed_at() is None, "a deleted install must offer to install again"
    assert installer.is_installed() is False


def test_a_damaged_marker_does_not_crash(tmp_path, monkeypatch):
    marker = tmp_path / "install.json"
    marker.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(installer, "_marker_path", lambda: marker)
    assert installer.installed_at() is None


def test_default_install_dir_is_per_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    assert str(installer.default_install_dir()).replace("/", "\\").endswith("Local\\Ultron")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert "ultron" in str(installer.default_install_dir()).lower()


def test_already_running_from_is_compared_resolved(frozen_build, tmp_path):
    exe = frozen_build["exe"]
    assert installer.already_running_from(exe.parent) is True
    assert installer.already_running_from(tmp_path / "elsewhere") is False


def test_uninstall_explains_that_a_running_copy_blocks_it(frozen_build, tmp_path):
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)

    # Pretend the user launched the installed copy and asked it to uninstall.
    exe = target / "ultron.exe"
    import ultron.installer as module

    original = module.running_executable
    try:
        module.running_executable = lambda: exe
        result = module.uninstall(remove_files=True)
    finally:
        module.running_executable = original

    assert result["files"] is False
    assert result["blocked_by_running_copy"] is True, "the reason must be reported, not guessed at"
    assert target.exists(), "files must not be half-deleted"


def test_uninstall_from_elsewhere_removes_files_but_keeps_data(frozen_build, tmp_path):
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)
    data = tmp_path / "home" / "permissions.json"
    data.write_text("{}", encoding="utf-8")

    result = installer.uninstall(remove_files=True)

    assert result["files"] is True
    assert not target.exists()
    assert data.exists(), "uninstalling must never delete the user's memory or keys"


def test_a_failed_swap_leaves_no_half_copied_folder(frozen_build, tmp_path, monkeypatch):
    """If the swap fails, the staging folder must not be left behind."""
    target = tmp_path / "Ultron"
    target.mkdir()
    (target / "old-file.txt").write_text("previous install", encoding="utf-8")

    def refuse(*_args, **_kwargs):
        raise OSError("file is in use")

    monkeypatch.setattr(installer.Path, "rename", refuse, raising=False)

    with pytest.raises(installer.InstallError):
        installer.install(target, create_shortcuts=False)

    leftover = list(tmp_path.glob("*.ultron-new"))
    assert leftover == [], f"staging left behind: {leftover}"
    assert (target / "old-file.txt").read_text(encoding="utf-8") == "previous install"


def test_a_frozen_build_keeps_data_in_the_profile_not_the_install_dir(tmp_path):
    """Reinstalling must not destroy memory, keys and permissions.

    Run in a subprocess: this session replaces ``paths.ultron_home`` with a
    stub, so the real function has to be exercised in a clean interpreter.
    """
    import subprocess
    import sys

    src = str(Path(__file__).resolve().parents[1] / "src")
    probe = (
        "import sys; sys.path.insert(0, {src!r}); sys.frozen = True;"
        "from ultron.paths import ultron_home; print(ultron_home())"
    ).format(src=src)
    # The probe must speak the platform's language: a Windows profile lives
    # under APPDATA, not XDG_DATA_HOME, and PATH="/usr/bin:/bin" is not a path
    # Windows can execute. Passing a POSIX env to a Windows interpreter tested
    # the host's assumptions rather than the code.
    import os

    # Exactly the variable paths.ultron_home() reads on each platform: Windows
    # uses LOCALAPPDATA (per-user, not roaming), macOS ignores XDG entirely and
    # uses ~/Library, Linux uses XDG_DATA_HOME.
    if sys.platform == "win32":
        home_var = "LOCALAPPDATA"
    elif sys.platform == "darwin":
        home_var = None
    else:
        home_var = "XDG_DATA_HOME"
    env = dict(os.environ)
    if home_var is not None:
        env[home_var] = str(tmp_path / "data")
    # The test session sets ULTRON_HOME for its own isolation; the probe must
    # decide for itself, so it cannot leak into the clean interpreter.
    for leaking in ("ULTRON_HOME", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
        env.pop(leaking, None)
    if home_var is not None:
        env[home_var] = str(tmp_path / "data")

    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    if home_var is not None:
        assert str(tmp_path / "data") in out.stdout
    assert "Ultron" in out.stdout

    # A source checkout keeps its old behaviour and stays inside the repo.
    probe_source = (
        "import sys; sys.path.insert(0, {src!r});"
        "from ultron.paths import ultron_home; print(ultron_home())"
    ).format(src=src)
    env2 = {"PATH": "/usr/bin:/bin"}
    out2 = subprocess.run([sys.executable, "-c", probe_source], capture_output=True, text=True, env=env2, timeout=60)
    assert out2.returncode == 0, out2.stderr
    assert out2.stdout.strip().endswith(".ultron")


def test_the_wizard_needs_a_screen_not_just_an_importable_tkinter():
    """tkinter imports fine on a headless runner; that is not the question.

    The old check asked only whether the import worked, so the wizard opened a
    window and waited in mainloop() for a click nobody could give.
    """
    from ultron.install_wizard import _has_display

    assert _has_display("posix", {}) is False
    assert _has_display("posix", {"DISPLAY": ":0"}) is True
    assert _has_display("posix", {"WAYLAND_DISPLAY": "wayland-0"}) is True
    assert _has_display("nt", {}) is True, "Windows always has a desktop"


def test_the_headless_installer_refuses_to_run_under_pytest(monkeypatch, capsys):
    """It writes to the real install directory; a test must never do that."""
    from ultron import install_wizard

    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_y")
    called = {"install": False}
    monkeypatch.setattr(
        install_wizard.installer, "install", lambda *a, **k: called.update(install=True)
    )

    assert install_wizard._run_headless() == 1
    assert called["install"] is False
    assert "pominięta" in capsys.readouterr().out
