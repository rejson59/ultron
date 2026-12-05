"""The built-in skills are real capabilities, so they get real tests.

Each one is executed through the registry — the same path the model uses —
against a temporary home and a temporary folder. Nothing here touches the
user's actual files.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ultron import permissions
from ultron.permissions import PermissionStore
from ultron.skills.registry import SkillRegistry

BUILTIN = Path(__file__).resolve().parent.parent / "src" / "ultron" / "skills" / "builtin"


@pytest.fixture()
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))
    store = PermissionStore(tmp_path / "home" / "permissions.json")
    permissions.use_store(store)
    store.grant_all()
    reg = SkillRegistry([BUILTIN])
    reg.discover()
    yield reg
    permissions.use_store(None)


@pytest.fixture()
def workspace(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    (folder / "notes.txt").write_text("Zażółć gęślą jaźń\nline two\n", encoding="utf-8")
    (folder / "budget.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (folder / "photo.jpg").write_bytes(b"\xff\xd8\xff")
    return folder


def test_every_builtin_has_a_valid_manifest():
    names = set()
    for folder in sorted(BUILTIN.iterdir()):
        if not folder.is_dir():
            continue
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["name"] == folder.name
        assert len(manifest["description"]) > 30
        assert manifest["permissions"]["files"] in ("none", "read", "write", "sandbox")
        assert (folder / "skill.py").is_file()
        names.add(manifest["name"])
    assert len(names) >= 12, f"expected a useful library, found {len(names)}"


def test_every_builtin_is_exposed_to_the_model(registry):
    declared = {d["function"]["name"] for d in registry.tool_declarations()}
    loaded = {s.manifest.name for s in registry.list()}
    assert loaded <= declared, f"not offered to the model: {loaded - declared}"


def test_file_write_then_read_roundtrip(registry, workspace):
    target = workspace / "out" / "deep.txt"
    written = registry.execute("file_write", {"path": str(target), "content": "héllo"})
    assert written["ok"], written
    assert target.read_text(encoding="utf-8") == "héllo"

    read = registry.execute("file_read", {"path": str(target)})
    assert read["ok"] and read["result"]["text"] == "héllo"


def test_file_write_keeps_a_backup_of_what_it_replaces(registry, workspace):
    target = workspace / "notes.txt"
    registry.execute("file_write", {"path": str(target), "content": "new"})
    backups = list(workspace.glob("notes.txt.bak-*"))
    assert backups, "an overwrite must leave the old bytes recoverable"
    assert "Zażółć" in backups[0].read_text(encoding="utf-8")


def test_file_read_refuses_an_enormous_file(registry, workspace):
    big = workspace / "big.log"
    big.write_bytes(b"x" * 3_000_000)
    result = registry.execute("file_read", {"path": str(big)})
    assert result["ok"]
    assert "error" in result["result"]


def test_file_search_by_name_extension_and_content(registry, workspace):
    by_name = registry.execute("file_search", {"root": str(workspace), "query": "notes"})
    assert [r["name"] for r in by_name["result"]["results"]] == ["notes.txt"]

    by_ext = registry.execute("file_search", {"root": str(workspace), "extension": "jpg"})
    assert [r["name"] for r in by_ext["result"]["results"]] == ["photo.jpg"]

    by_text = registry.execute("file_search", {"root": str(workspace), "contains": "jaźń"})
    assert [r["name"] for r in by_text["result"]["results"]] == ["notes.txt"]


def test_file_organize_is_a_dry_run_until_told_otherwise(registry, workspace):
    preview = registry.execute("file_organize", {"folder": str(workspace)})
    assert preview["ok"]
    assert preview["result"]["dry_run"] is True
    assert (workspace / "photo.jpg").exists(), "a dry run must not move anything"

    applied = registry.execute("file_organize", {"folder": str(workspace), "dry_run": False})
    assert applied["ok"] and applied["result"]["moved"] >= 3
    assert (workspace / "images" / "photo.jpg").exists()
    assert (workspace / "documents" / "notes.txt").exists()


def test_notebook_add_then_find(registry):
    before = registry.execute("notebook", {"action": "list"})["result"]["count"]
    added = registry.execute("notebook", {"action": "add", "text": "kupić kawę", "tag": "todo"})
    assert added["ok"], added
    assert added["result"]["entries"] == before + 1
    listed = registry.execute("notebook", {"action": "list"})
    assert listed["result"]["count"] == before + 1
    assert "kawę" in listed["result"]["entries"][0]["text"]

    found = registry.execute("notebook", {"action": "search", "text": "kawa"})
    assert found["result"]["count"] == 0   # accents matter: "kawa" != "kawę"
    found = registry.execute("notebook", {"action": "search", "text": "kaw"})
    assert found["result"]["count"] == 1


def test_system_snapshot_reports_this_machine(registry):
    result = registry.execute("system_control", {"action": "snapshot"})
    assert result["ok"], result
    assert "platform" in result["result"]


def test_free_memory_lists_candidates_without_killing_anything(registry):
    result = registry.execute("system_control", {"action": "free_memory"})
    assert result["ok"]
    assert result["result"]["note"], "the skill must state that it will not act unprompted"


def test_net_scan_returns_addresses(registry):
    result = registry.execute("net_scan", {})
    assert result["ok"]
    assert "local_ip" in result["result"]


def test_a_denied_permission_never_runs_the_skill(tmp_path, monkeypatch):
    """The check happens inside the skill, before any file is touched."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))
    store = PermissionStore(tmp_path / "home" / "permissions.json")
    permissions.use_store(store)
    store.apply([])          # onboarding answered "nothing"
    reg = SkillRegistry([BUILTIN])
    reg.discover()
    target = tmp_path / "must-not-exist.txt"
    result = reg.execute("file_write", {"path": str(target), "content": "x"})
    permissions.use_store(None)
    assert result["ok"] is False
    assert "PermissionDenied" in result["error"]
    assert not target.exists()


def test_android_skill_explains_itself_on_a_desktop(registry):
    result = registry.execute("android_control", {"action": "tap", "label": "Play"})
    assert result["ok"]
    body = result["result"]
    assert "error" in body and "desktop" in body["error"]
    assert "ultron pair" in body["hint"]


def test_sound_and_screen_reports_capabilities_without_changing_anything(registry, monkeypatch):
    called = {"set": False}
    monkeypatch.setattr(
        "ultron.hardware.set_volume", lambda *a, **k: called.update(set=True) or {"ok": True}
    )
    result = registry.execute("sound_and_screen", {"capabilities": True})["result"]
    assert "volume" in result and "brightness" in result
    assert called["set"] is False


def test_sound_and_screen_refuses_an_unknown_target(registry):
    result = registry.execute("sound_and_screen", {"target": "grawitacja"})
    assert "nieznany cel" in result["result"]["error"], result


def test_sound_and_screen_routes_get_and_set(registry, monkeypatch):
    monkeypatch.setattr("ultron.hardware.get_volume", lambda: {"ok": True, "percent": 33})
    monkeypatch.setattr(
        "ultron.hardware.set_volume", lambda pct: {"ok": True, "percent": int(pct)}
    )

    assert registry.execute("sound_and_screen", {"target": "volume"})["result"]["percent"] == 33
    assert (
        registry.execute("sound_and_screen", {"target": "volume", "action": "set", "percent": 66})[
            "result"
        ]["percent"]
        == 66
    )


def test_sound_and_screen_needs_a_permission_it_can_name(registry, tmp_path):
    """The refusal must tell the user which switch, not just say no."""
    import ultron.permissions as permissions

    store = PermissionStore(tmp_path / "home" / "revoked.json")
    permissions.use_store(store)
    try:
        result = registry.execute("sound_and_screen", {"target": "volume", "action": "set", "percent": 10})
    finally:
        store.grant_all()
    assert "PermissionDenied" in result["error"]
    assert "input.control" in result["error"]


def test_organizing_a_folder_can_be_undone(registry, tmp_path):
    """The operation a person regrets most had no way back.

    `file_organize` moves dozens of files into new subfolders. `file_write` has
    registered an undo entry since it was written; this skill moved files and
    offered nothing. Restoring one file at a time would be useless — "undo"
    means the last action, and the last action was the whole batch.
    """
    from ultron import undo

    undo.clear()
    workspace = tmp_path / "tidy"
    workspace.mkdir()

    (workspace / "photo.jpg").write_bytes(b"jpeg")
    (workspace / "notes.txt").write_text("hello", encoding="utf-8")
    (workspace / "song.mp3").write_bytes(b"mp3")
    originals = {p.name for p in workspace.iterdir() if p.is_file()}

    applied = registry.execute("file_organize", {"folder": str(workspace), "dry_run": False})
    assert applied["ok"], applied
    assert applied["result"]["moved"] == 3
    assert (workspace / "images" / "photo.jpg").exists()

    outcome = undo.undo()
    assert outcome["ok"], outcome
    entry = outcome["undone"][0]
    assert "uporz" in entry["label"]      # what was undone is named
    assert "przywrócono 3" in entry["result"]

    # Every file is back where it started, and the kind folders are empty.
    assert {p.name for p in workspace.iterdir() if p.is_file()} == originals
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "hello"


def test_a_dry_run_registers_no_undo(registry, tmp_path):
    """Nothing happened, so there must be nothing to take back."""
    from ultron import undo

    undo.clear()
    dry = tmp_path / "dry"
    dry.mkdir()
    (dry / "a.png").write_bytes(b"png")
    registry.execute("file_organize", {"folder": str(dry)})
    assert not undo.can_undo()


def test_a_dry_run_claims_nothing_to_verify(registry, tmp_path):
    """A preview must not report a postcondition: it made no claim about disk."""
    dry = tmp_path / "preview"
    dry.mkdir()
    (dry / "a.png").write_bytes(b"png")
    out = registry.execute("file_organize", {"folder": str(dry)})
    assert out["ok"]
    assert "verify" not in out["result"]


def test_a_real_organize_reports_where_the_files_went(registry, tmp_path):
    """The claim is checkable: the first destination is on disk afterwards."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.png").write_bytes(b"png")
    (real / "b.txt").write_text("t", encoding="utf-8")
    out = registry.execute("file_organize", {"folder": str(real), "dry_run": False})
    assert out["ok"]
    spec = out["result"]["verify"]
    from pathlib import Path

    assert Path(spec["path"]).exists()


def test_a_launched_process_reports_a_pid_that_can_be_checked(registry):
    """"Opened" is a claim about the machine; the machine can confirm it.

    `app_launch` used to return only `{"opened": ...}` — nothing to check, so
    the verification layer had nothing to verify. A live pid is checkable.
    """
    import subprocess
    import time as _time

    out = registry.execute("app_launch", {"target": "sleep", "args": "2"})
    if not out["ok"] or "pid" not in out.get("result", {}):
        pytest.skip("this launcher path is not available on this system")

    pid = out["result"]["pid"]
    spec = out["result"].get("verify")
    if not spec:
        pytest.skip("the launcher exited immediately; nothing to watch")
    assert spec["pid"] == pid

    from ultron.verify import probe

    verdict = probe(spec)
    assert verdict.verified is True, verdict.detail
    subprocess.run(["kill", str(pid)], capture_output=True)
    _time.sleep(0.05)


def test_closing_a_window_reports_that_the_process_should_be_gone():
    """The claim "closed" is checkable with the pid the window listing gives.

    This asserts the contract, not the platform: whether wmctrl/osascript is
    installed is not the point. What must hold is that a close carries a
    condition, and that `verify.py` answers it honestly for a dead pid.
    """
    import inspect

    from ultron.skills.builtin.window_control import skill as window_skill
    from ultron.verify import probe

    source = inspect.getsource(window_skill.execute)
    assert '"gone_pid"' in source

    # A pid that certainly does not exist: the verdict must be "gone", and a
    # failure to check must not be rounded up to success.
    verdict = probe({"gone_pid": 999_999})
    assert verdict.verified is True, verdict.detail
