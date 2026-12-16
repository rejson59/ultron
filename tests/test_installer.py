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
    # The Windows registry is the host's, not the test's: an install() run by
    # a test on a Windows CI runner must not leave a real Settings entry behind.
    from ultron import arp

    monkeypatch.setattr(arp, "register", lambda *a, **k: False)
    monkeypatch.setattr(arp, "unregister", lambda *a, **k: True)
    # Cleanup now *searches* for old copies, which means it must never search a
    # real home directory: a test that finds the machine's actual install and
    # deletes it has failed before it asserts anything.
    from ultron import paths

    monkeypatch.setattr(paths, "per_user_base", lambda: tmp_path / "base")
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
    assert str(installer.default_install_dir()).replace("/", "\\").endswith("Local\\Programs\\Ultron")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert "ultron" in str(installer.default_install_dir()).lower()


def test_the_program_is_never_installed_into_the_data_folder(monkeypatch):
    """The bug this replaces: both were `%LOCALAPPDATA%\\Ultron`.

    Sharing one directory meant `ultron reinstall` — exactly the command the
    crash dialog recommends — removed memory.db, .env and the user's skills,
    because they lived inside the folder being replaced.
    """
    from ultron import paths

    for platform, local in (
        ("win32", r"C:\Users\x\AppData\Local"),
        ("linux", "/home/x/.local/share"),
        ("darwin", ""),
    ):
        monkeypatch.setattr(sys, "platform", platform)
        if local:
            monkeypatch.setenv("LOCALAPPDATA", local)
        else:
            monkeypatch.delenv("LOCALAPPDATA", raising=False)

        monkeypatch.setenv("ULTRON_HOME", f"{local or '/home/x/Library/Application Support'}/Ultron")
        data = paths.ultron_home()
        program = installer.default_install_dir()
        assert data != program, f"{platform}: data and program share {data}"
        # And the data folder must not be inside the program folder, or an
        # uninstall that removes the program takes the data with it.
        assert program not in data.parents, f"{platform}: {data} lives inside {program}"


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

    The answer used to depend on the platform's data variable, and on Windows
    that variable pointed at the folder the program was installed into — which
    is the bug. The data folder is now `~/.ultron` everywhere, which is what the
    README has promised since the first release and what makes the location
    independent of where the program happens to live.
    """
    import subprocess
    import sys

    src = str(Path(__file__).resolve().parents[1] / "src")
    probe = (
        "import sys; sys.path.insert(0, {src!r}); sys.frozen = True;"
        "from ultron.paths import ultron_home; print(ultron_home())"
    ).format(src=src)
    import os

    env = dict(os.environ)
    # The test session sets ULTRON_HOME for its own isolation; the probe must
    # decide for itself, so it cannot leak into the clean interpreter.
    for leaking in ("ULTRON_HOME", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
        env.pop(leaking, None)

    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    home = Path(out.stdout.strip())
    assert home.name == ".ultron"
    assert home.parent == Path.home(), "data belongs in the profile, not next to the program"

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


# ── wiping out a previous install ─────────────────────────────────────
def test_previous_installs_finds_a_folder_the_marker_would_ignore(frozen_build, tmp_path):
    """A folder that exists but has no working executable is still a folder.

    `installed_at` forgets it on purpose, so the app offers to install again.
    The uninstaller has to know it is there anyway, or a broken copy stays on
    disk forever with a Start Menu entry pointing into it.
    """
    stale = tmp_path / "OldUltron"
    stale.mkdir()
    (stale / "ultron.exe").write_text("old", encoding="utf-8")
    marker = tmp_path / "home" / "install.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"path": str(stale), "exe": "missing.exe"}), encoding="utf-8")

    assert installer.installed_at() is None, "the working copy is gone"
    assert stale in installer.previous_installs()


def test_previous_installs_never_names_someone_elses_folder(frozen_build, tmp_path, monkeypatch):
    """A user folder that merely shares the name must not be deleted."""
    impostor = tmp_path / "Ultron"
    impostor.mkdir()
    (impostor / "holiday-photos").mkdir()
    monkeypatch.setattr(installer, "default_install_dir", lambda: impostor)

    assert impostor not in installer.previous_installs()


def test_previous_installs_finds_leftovers_from_an_interrupted_swap(frozen_build, tmp_path):
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)
    leftover = tmp_path / "Ultron.ultron-old"
    leftover.mkdir()
    (leftover / "ultron.exe").write_text("old", encoding="utf-8")

    assert leftover in installer.previous_installs()


def test_reinstall_removes_an_old_install_somewhere_else(frozen_build, tmp_path):
    """The bug this exists for: upgrading left the old folder runnable.

    Its Start Menu entry kept launching the old program, which from outside
    looks exactly like 'the new version does not work'.
    """
    old = tmp_path / "OldPlace" / "Ultron"
    old.parent.mkdir()
    installer.install(old, create_shortcuts=False)
    assert old.is_dir()

    new = tmp_path / "NewPlace" / "Ultron"
    result = installer.reinstall(new, create_shortcuts=False)

    assert result["ok"] == "true"
    assert not old.exists(), "the previous install must not survive a clean reinstall"
    assert (new / "web" / "index.html").is_file()
    assert str(old.resolve()) in result["cleanup"]["removed"]


def test_reinstall_keeps_memory_keys_and_permissions(frozen_build, tmp_path):
    """Fixing a broken start must not cost the user everything they taught it."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)  # the fixture only creates it on install
    (home / "memory.db").write_text("memories", encoding="utf-8")
    (home / ".env").write_text("OPENAI_API_KEY=secret", encoding="utf-8")
    (home / "permissions.json").write_text("{}", encoding="utf-8")

    installer.reinstall(tmp_path / "Ultron", create_shortcuts=False)

    assert (home / "memory.db").read_text(encoding="utf-8") == "memories"
    assert (home / ".env").read_text(encoding="utf-8") == "OPENAI_API_KEY=secret"
    assert (home / "permissions.json").exists()


def test_reinstall_refuses_to_run_from_a_source_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "is_frozen", lambda: False)
    with pytest.raises(installer.InstallError) as info:
        installer.reinstall(tmp_path / "Ultron")
    assert "źródeł" in str(info.value)


def test_installing_over_the_same_folder_does_not_delete_it_first(frozen_build, tmp_path):
    """The upgrade path stays an atomic swap, not delete-then-copy.

    A delete-then-copy leaves a window where a crash produces no working app at
    all; the swap keeps the old folder until the new one is complete.
    """
    target = tmp_path / "Ultron"
    installer.install(target, create_shortcuts=False)
    (target / "marker-from-swap.txt").write_text("old install", encoding="utf-8")

    result = installer.install(target, create_shortcuts=False)

    # Replaced, not merged: the staging copy becomes the new folder.
    assert not (target / "marker-from-swap.txt").exists()
    assert (target / "web" / "index.html").is_file()
    assert result["cleanup"]["removed"] == [], "the target itself is swapped, not removed"


# ── the old default folder ───────────────────────────────────────────────
# Before the rewrite the Windows program lived in `%LOCALAPPDATA%\Ultron`,
# with the user's data in the same folder. The rewrite moved the program under
# `Programs`, but nothing searched the old place — its install marker sat
# inside the folder itself — so the copy outlived every upgrade while the data
# inside it made deleting it by hand a dangerous suggestion. These three are
# the whole story: find it, never delete the data, delete it once the data is
# safe.


def test_install_removes_a_copy_left_in_the_old_default_folder(frozen_build, tmp_path):
    """An install from before the rewrite must not outlive every upgrade.

    From the outside the leftover looks like "the new version does not work":
    an old Start Menu history points at an old program that still runs.
    """
    old = tmp_path / "base" / "Ultron"
    old.mkdir(parents=True)
    (old / "ultron.exe").write_text("old", encoding="utf-8")

    result = installer.install(tmp_path / "NewPlace" / "Ultron", create_shortcuts=False)

    assert result["ok"] == "true"
    assert not old.exists(), "the pre-rewrite install must be cleaned up too"
    assert str(old.resolve()) in result["cleanup"]["removed"]


def test_an_old_folder_holding_the_only_copy_of_data_survives_the_cleanup(frozen_build, tmp_path):
    """Deleting a program is recoverable; deleting the memory inside it is not.

    The pre-rewrite folder held data *and* program. Until the migration has
    copied the data out, no cleanup may touch it — an upgrade is not a reason
    to lose what the user taught the agent.
    """
    old = tmp_path / "base" / "Ultron"
    old.mkdir(parents=True)
    (old / "ultron.exe").write_text("old", encoding="utf-8")
    (old / "memory.db").write_text("wspomnienia", encoding="utf-8")

    result = installer.install(tmp_path / "NewPlace" / "Ultron", create_shortcuts=False)

    assert old.exists(), "the only copy of the data must never be deleted"
    assert (old / "memory.db").read_text(encoding="utf-8") == "wspomnienia"
    assert str(old.resolve()) in result["cleanup"]["kept"]
    assert result["cleanup"]["removed"] == []


def test_install_moves_the_data_out_before_it_deletes_the_old_folder(frozen_build, tmp_path, monkeypatch):
    """The full upgrade story: data lands in the new home, then the old folder goes.

    Order is the whole point. A cleanup that runs before the migration turns
    the upgrade into exactly the data loss the rewrite was supposed to end.
    """
    from ultron import paths

    old = tmp_path / "base" / "Ultron"
    old.mkdir(parents=True)
    (old / "ultron.exe").write_text("old", encoding="utf-8")
    (old / "memory.db").write_text("wspomnienia", encoding="utf-8")
    (old / ".env").write_text("KEY=sk-jego", encoding="utf-8")

    # Let the real migration run: by design it only acts on a frozen Windows
    # build, which is the only shape this upgrade ever happens in.
    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")

    result = installer.install(tmp_path / "NewPlace" / "Ultron", create_shortcuts=False)

    home = paths.ultron_home()
    assert (home / "memory.db").read_text(encoding="utf-8") == "wspomnienia", "data first"
    assert (home / ".env").is_file()
    assert not old.exists(), "the folder may go once its data is safe"
    assert str(old.resolve()) in result["cleanup"]["removed"]


# ── the Installed apps entry and the self-removing uninstall ────────────────


def test_install_registers_the_installed_apps_entry(frozen_build, tmp_path, monkeypatch):
    # Settings → Installed apps is where everyone looks to remove a program.
    # Missing from that list means "cannot uninstall it" — the bug this pins.
    from ultron import arp

    calls = []
    monkeypatch.setattr(arp, "register", lambda d, name, ver: calls.append((d, name, ver)) or True)
    result = installer.install(tmp_path / "target", create_shortcuts=False)
    assert result["ok"] == "true"
    assert result["app_list"] == {"ok": "true"}
    assert calls and calls[0][1] == "ultron.exe"


def test_install_survives_a_registry_that_cannot_be_written(frozen_build, tmp_path, monkeypatch):
    # The entry is a convenience: a failed registry must not fail the install.
    from ultron import arp

    def boom(*a, **k):
        raise OSError("registry unavailable")

    monkeypatch.setattr(arp, "register", boom)
    result = installer.install(tmp_path / "target", create_shortcuts=False)
    assert result["ok"] == "true"
    assert result["app_list"]["ok"] == "false"


def test_uninstall_removes_the_installed_apps_entry(frozen_build, tmp_path, monkeypatch):
    from ultron import arp

    removed = []
    monkeypatch.setattr(arp, "unregister", lambda: removed.append(True) or True)
    target = tmp_path / "target"
    target.mkdir()
    (target / "ultron.exe").write_text("x", encoding="utf-8")
    monkeypatch.setattr(installer, "installed_at", lambda: target)
    monkeypatch.setattr(installer, "already_running_from", lambda t: False)
    installer.uninstall()
    assert removed, "an app Settings still lists is an app nobody can get rid of"


def test_uninstalling_from_inside_schedules_the_folder_for_removal(frozen_build, tmp_path, monkeypatch):
    # Settings → Uninstall runs the very exe being removed, and Windows locks
    # a running exe. The folder must finish going away after the process exits,
    # not leave the user with "run uninstall again from somewhere".
    from ultron import arp

    monkeypatch.setattr(arp, "unregister", lambda: True)
    target = tmp_path / "target"
    target.mkdir()
    (target / "ultron.exe").write_text("x", encoding="utf-8")
    monkeypatch.setattr(installer, "installed_at", lambda: target)
    monkeypatch.setattr(installer, "already_running_from", lambda t: True)
    scheduled = []
    monkeypatch.setattr(installer, "_schedule_self_clean", lambda t: scheduled.append(t) or ["cmd"])
    result = installer.uninstall()
    assert result["blocked_by_running_copy"] is True
    assert result["self_clean"] == ["cmd"]
    assert scheduled == [target]


def test_self_clean_command_is_hidden_and_targets_the_install_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(installer.sys, "platform", "win32")
    spawned = {}

    class FakeProc:
        pass

    def fake_popen(cmd, **kwargs):
        spawned["cmd"] = cmd
        spawned["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    target = tmp_path / "Programy" / "Ultron"
    command = installer._schedule_self_clean(target)
    assert command == spawned["cmd"]
    joined = " ".join(command)
    assert "rd /s /q" in joined and str(target) in joined
    # The console window flashing over the desktop is what makes a clean
    # uninstall look like malware. It must never be visible.
    flags = spawned["kwargs"]["creationflags"]
    import subprocess as sp

    assert flags & getattr(sp, "CREATE_NO_WINDOW", 0) == getattr(sp, "CREATE_NO_WINDOW", 0) if hasattr(sp, "CREATE_NO_WINDOW") else True
    assert flags != 0 or not hasattr(sp, "CREATE_NO_WINDOW")


def test_self_clean_returns_empty_when_the_spawn_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(installer.sys, "platform", "win32")

    def broken(cmd, **kwargs):
        raise OSError("cannot spawn")

    monkeypatch.setattr(installer.subprocess, "Popen", broken)
    assert installer._schedule_self_clean(tmp_path / "x") == []
