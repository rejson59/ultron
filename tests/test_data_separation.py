"""Program and user data must never share a directory.

Until this change they did, on Windows: `%LOCALAPPDATA%\\Ultron` was both the
install folder and `ultron_home()`. `ultron reinstall` — the command the crash
dialog recommends when the app will not start — replaced that folder, and with
it went memory.db, .env and every skill the user had written.

The existing test `test_reinstall_keeps_memory_keys_and_permissions` passed the
whole time, because its fixture put the data in `tmp_path/"home"` and the
program in `tmp_path/"Ultron"` — two directories that the shipped configuration
would never produce.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ultron import installer, paths

# Captured at import, before `conftest` swaps it for a temp directory: the
# question here is what the shipped code resolves, not what the test session
# decided.
_ORIGINAL_ULTRON_HOME = paths.ultron_home


@pytest.fixture()
def windows_installed(tmp_path, monkeypatch):
    """A real frozen Windows build, with the paths the *code* computes.

    Nothing here is stubbed into a shape the test likes. `default_install_dir`
    and `ultron_home` are asked what they would do, exactly as the shipped .exe
    would — which is the only way a test can notice the two answering the same
    folder, the bug this file exists for.
    """
    local = tmp_path / "AppData" / "Local"
    profile = tmp_path / "profile"
    profile.mkdir(parents=True)

    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: profile))

    # `conftest`'s autouse fixture replaces `paths.ultron_home` before this one
    # runs, so calling it here would ask the stub rather than the code. The
    # module-level `_ORIGINAL_ULTRON_HOME` is the function itself.
    data = _ORIGINAL_ULTRON_HOME()
    program = installer.default_install_dir()
    # The fixture's own contract: these two must not be the same folder.
    assert data != program, f"data and program both resolve to {data}"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "ultron_home", lambda: data)
    return {"data": data, "program": program, "local": local}


def _a_build_to_install(tmp_path, bundle_name="meipass"):
    bundle = tmp_path / bundle_name
    web = bundle / "ultron" / "web"
    web.mkdir(parents=True)
    for name in installer.WEB_FILES:
        (web / name).write_text("<x>", encoding="utf-8")
    (bundle / "ultron" / "gui" / "assets").mkdir(parents=True)
    (bundle / "ultron" / "gui" / "assets" / "ultron.png").write_bytes(b"png")
    (bundle / "README.md").write_text("r", encoding="utf-8")
    exe = tmp_path / "download" / "ultron.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("bin", encoding="utf-8")
    return bundle, exe


def test_reinstall_does_not_delete_memory_keys_or_skills(windows_installed, monkeypatch, tmp_path):
    """The whole point, tested with the layout the code actually produces."""
    data = windows_installed["data"]
    program = windows_installed["program"]

    (data / "memory.db").write_text("12 000 wspomnień", encoding="utf-8")
    (data / ".env").write_text("OPENAI_API_KEY=sk-jego", encoding="utf-8")
    (data / "skills").mkdir()
    (data / "skills" / "moja_rutyna.py").write_text("# napisane ręcznie", encoding="utf-8")
    (data / "permissions.json").write_text('{"granted": ["files.read"]}', encoding="utf-8")

    bundle, exe = _a_build_to_install(tmp_path)
    monkeypatch.setattr(installer, "is_frozen", lambda: True)
    monkeypatch.setattr(installer, "bundle_root", lambda: bundle)
    monkeypatch.setattr(installer, "running_executable", lambda: exe)
    monkeypatch.setattr(installer, "_marker_path", lambda: data / "install.json")

    result = installer.reinstall(program, create_shortcuts=False)

    assert result["ok"] == "true"
    assert (program / "web" / "index.html").is_file(), "the program must be installed"
    # The three things a user cannot get back.
    assert (data / "memory.db").read_text(encoding="utf-8") == "12 000 wspomnień"
    assert (data / ".env").read_text(encoding="utf-8") == "OPENAI_API_KEY=sk-jego"
    assert (data / "skills" / "moja_rutyna.py").is_file()
    assert (data / "permissions.json").is_file()


def test_uninstall_keeps_the_data_folder(windows_installed, monkeypatch):
    """Uninstall removes the program. It must not reach into a sibling folder."""
    data = windows_installed["data"]
    program = windows_installed["program"]
    (data / "memory.db").write_text("wspomnienia", encoding="utf-8")
    program.mkdir(parents=True)
    (program / "ultron.exe").write_text("bin", encoding="utf-8")

    monkeypatch.setattr(installer, "installed_at", lambda: program)
    monkeypatch.setattr(installer, "_removable", lambda target: True)

    installed = installer.uninstall(remove_files=True)

    assert installed["files"] is True
    assert not program.exists()
    assert (data / "memory.db").is_file(), "uninstalling took the user's memory"


# ── migrating an existing install ────────────────────────────────────────
def _old_layout(tmp_path, monkeypatch):
    """An install made before the split: data and program in one folder.

    That folder was %LOCALAPPDATA%/Ultron, and it was both the install location
    and ultron_home(). The new data location is ~/.ultron, which is what the
    README has promised all along.
    """
    local = tmp_path / "AppData" / "Local"
    profile = tmp_path / "profile"
    profile.mkdir(parents=True)
    old = local / "Ultron"
    old.mkdir(parents=True)
    (old / "ultron.exe").write_text("bin", encoding="utf-8")
    (old / "memory.db").write_text("wspomnienia", encoding="utf-8")
    (old / ".env").write_text("KEY=sk-jego", encoding="utf-8")
    (old / "skills").mkdir()
    (old / "skills" / "moja.py").write_text("# skill", encoding="utf-8")
    (old / "web").mkdir()
    (old / "web" / "index.html").write_text("<program>", encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: profile))
    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(paths, "per_user_base", lambda: local)
    # The migration asks `ultron_home()` where data lives — one source of truth
    # for every module. `conftest` swapped it for a stub before this helper ran,
    # so pin it to the real function's answer under the patched `Path.home`.
    monkeypatch.setattr(paths, "ultron_home", _ORIGINAL_ULTRON_HOME)
    return old


def test_data_is_moved_out_of_an_old_install_folder(tmp_path, monkeypatch):
    """Upgrading must not look like the user's memory vanished.

    Their data is in the old install folder; the new code looks one level up.
    Without this move the first start after upgrading finds nothing, creates an
    empty memory, and asks for an API key the user already had.
    """
    _old_layout(tmp_path, monkeypatch)
    message = paths.migrate_data_out_of_the_install_folder()

    new_home = (tmp_path / "profile" / ".ultron").resolve()
    assert message is not None, "a silent migration is indistinguishable from data loss"
    assert str(new_home) in message
    # The data is where the new code expects it.
    assert (new_home / "memory.db").read_text(encoding="utf-8") == "wspomnienia"
    assert (new_home / ".env").is_file()
    assert (new_home / "skills" / "moja.py").is_file()
    # The program is not copied: it is about to be replaced anyway, and copying
    # a 130 MB binary into a data folder is not a user's idea of their data.
    assert not (new_home / "ultron.exe").exists()
    assert not (new_home / "web").exists()


def test_the_old_folder_survives_a_migration(tmp_path, monkeypatch):
    """Copy, never move away, and never delete.

    A migration that deletes its source has one chance to be right. The data is
    the only thing in this product that cannot be re-downloaded, so the old copy
    stays until the user is satisfied — and the message says where it is.
    """
    old = _old_layout(tmp_path, monkeypatch)
    message = paths.migrate_data_out_of_the_install_folder()

    assert (old / "memory.db").is_file(), "migration must not delete the source"
    assert "możesz ją usunąć" in message


def test_migration_runs_once(tmp_path, monkeypatch):
    """Otherwise every start copies again, and a later edit is silently undone."""
    _old_layout(tmp_path, monkeypatch)
    assert paths.migrate_data_out_of_the_install_folder() is not None
    assert paths.migrate_data_out_of_the_install_folder() is None


def test_migration_leaves_a_fresh_install_alone(tmp_path, monkeypatch):
    """Nobody to migrate: no message, no folder invented."""
    local = tmp_path / "AppData" / "Local"
    (local / "Ultron").mkdir(parents=True)
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: profile))
    monkeypatch.delenv("ULTRON_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(paths, "per_user_base", lambda: local)

    assert paths.migrate_data_out_of_the_install_folder() is None


def test_migration_never_touches_a_source_checkout(tmp_path, monkeypatch):
    """`ULTRON_HOME` or a repository means the data is somewhere deliberate."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert paths.migrate_data_out_of_the_install_folder() is None

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "explicit"))
    assert paths.migrate_data_out_of_the_install_folder() is None


def test_the_readme_and_the_code_agree_about_where_data_lives():
    """The README promised `%USERPROFILE%\\.ultron` for a year before the code did.

    That sentence was the only place the intended behaviour was written down,
    and nothing compared it to `paths.ultron_home`. Now something does: the
    documented path and the computed one are checked against each other, on the
    frozen build the README describes.
    """
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    # The markdown escapes the backslash; compare against the sentence as a
    # user reads it, not as Python would write it.
    assert "%USERPROFILE%" in readme and ".ultron" in readme
    assert "Your data stays in" in readme
    # And the code agrees with it, asked in a clean interpreter because this
    # session has already replaced `ultron_home` with a stub.
    import subprocess
    import sys

    src = str(Path(__file__).resolve().parents[1] / "src")
    probe = (
        "import sys; sys.path.insert(0, {src!r}); sys.frozen = True;"
        "from ultron.paths import ultron_home; print(ultron_home())"
    ).format(src=src)
    import os

    env = {k: v for k, v in os.environ.items() if k != "ULTRON_HOME"}
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    resolved = Path(out.stdout.strip())
    assert resolved.name == ".ultron"
    assert resolved.parent == Path.home(), resolved
