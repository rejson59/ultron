"""Workspace save/restore: a promise that has to be honourable.

The watcher has offered "zapisz stan pracy" since it was written and nothing
answered it. These tests are about the two ways such a feature goes wrong:
recording more than the user agreed to, and reporting a partial restore as a
success.
"""

from __future__ import annotations

import json

import pytest

from ultron import workspace as ws


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    return tmp_path


def a_workspace(**overrides):
    payload = {
        "name": "poranek",
        "entries": [
            ws.Entry("url", "https://example.com/board", label="tablica"),
            ws.Entry("command", "echo", args=["hi"]),
        ],
    }
    payload.update(overrides)
    return ws.Workspace(**payload)


# ── validation: refuse now, not tomorrow morning ───────────────────────────


def test_an_unknown_kind_is_refused():
    with pytest.raises(ws.WorkspaceError, match="nieznany rodzaj"):
        ws.validate([ws.Entry("hologram", "x")])


def test_a_url_must_be_a_url():
    with pytest.raises(ws.WorkspaceError, match=r"http"):
        ws.validate([ws.Entry("url", "example.com")])


def test_a_missing_path_is_refused_at_save_time():
    """A path that does not exist now will not exist tomorrow either."""
    with pytest.raises(ws.WorkspaceError, match="nie istnieje"):
        ws.validate([ws.Entry("path", "/nie/ma/takiego/pliku")])


def test_an_existing_path_is_accepted(tmp_path):
    target = tmp_path / "notatki"
    target.mkdir()
    assert ws.validate([ws.Entry("path", str(target))])


def test_an_empty_entry_is_refused():
    with pytest.raises(ws.WorkspaceError, match="pusty cel"):
        ws.validate([ws.Entry("url", "   ")])


def test_an_empty_workspace_is_not_a_workspace():
    with pytest.raises(ws.WorkspaceError, match="pusty"):
        ws.validate([])


def test_save_refuses_before_writing_anything(tmp_path):
    """A rejection must not leave a half-written file behind."""
    with pytest.raises(ws.WorkspaceError):
        ws.save(ws.Workspace(name="zepsuty", entries=[ws.Entry("url", "nieważne")]))
    assert not list((tmp_path / "workspaces").glob("*.json")) if (tmp_path / "workspaces").exists() else True


# ── storage ────────────────────────────────────────────────────────────────


def test_save_and_load_round_trip():
    original = a_workspace()
    path = ws.save(original)
    assert path.is_file()

    loaded = ws.load("poranek")
    assert loaded.name == original.name
    assert [e.target for e in loaded.entries] == [e.target for e in original.entries]
    assert loaded.entries[1].args == ["hi"]


def test_the_name_is_made_safe_for_a_filename():
    path = ws.save(a_workspace(name="Poranek / Biuro"))
    assert path.name == "poranek-biuro.json"


def test_a_name_with_no_letters_is_refused():
    with pytest.raises(ws.WorkspaceError, match="litery"):
        ws.save(a_workspace(name="///"))


def test_loading_an_unknown_name_says_so():
    with pytest.raises(ws.WorkspaceError, match="nie ma stanu"):
        ws.load("nieistniejący")


def test_a_corrupt_file_is_reported_not_crashed(isolated_home):
    folder = isolated_home / "workspaces"
    folder.mkdir()
    (folder / "zepsuty.json").write_text("{nie json", encoding="utf-8")
    with pytest.raises(ws.WorkspaceError, match="uszkodzony"):
        ws.load("zepsuty")


def test_listing_shows_counts_not_contents():
    ws.save(a_workspace())
    listed = ws.list_saved()
    assert listed[0]["name"] == "poranek"
    assert listed[0]["entries"] == 2


def test_delete_removes_only_the_named_workspace():
    ws.save(a_workspace())
    ws.save(a_workspace(name="wieczor"))
    assert ws.delete("poranek") is True
    assert [w["name"] for w in ws.list_saved()] == ["wieczor"]
    assert ws.delete("poranek") is False


def test_what_is_written_is_plain_readable_json():
    """The file must be reviewable by a person before it is restored."""
    path = ws.save(a_workspace())
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["entries"][0]["kind"] == "url"
    assert "https://example.com/board" in path.read_text(encoding="utf-8")


# ── restore: dry by default, honest about partial ──────────────────────────


def test_restore_is_a_dry_run_unless_asked_otherwise():
    """Reopening a dozen windows is disruptive; it must be an explicit request."""
    calls = []
    report = ws.restore(
        a_workspace(), opener={"url": lambda u: calls.append(u), "command": lambda e: calls.append(e)}
    )
    assert report["dry_run"] is True
    assert calls == []
    assert len(report["skipped"]) == 2


def test_a_real_restore_opens_each_entry_once():
    calls = []
    report = ws.restore(
        a_workspace(),
        dry_run=False,
        opener={"url": lambda u: calls.append(("url", u)), "command": lambda e: calls.append(("cmd", e.target))},
    )
    assert report["complete"] is True
    assert calls == [("url", "https://example.com/board"), ("cmd", "echo")]


def test_a_partial_failure_is_reported_as_partial_not_as_success():
    """The whole point: a restore that drops half of it must say so."""
    def broken(url):
        raise RuntimeError("przeglądarka nie odpowiada")

    report = ws.restore(
        a_workspace(), dry_run=False, opener={"url": broken, "command": lambda e: None}
    )
    assert report["ok"] is False
    assert report["complete"] is False
    assert len(report["opened"]) == 1
    assert "przeglądarka nie odpowiada" in report["failed"][0]["why"]
    assert "nie udało się 1" in report["summary"]


def test_a_command_not_in_path_fails_rather_than_vanishing():
    report = ws.restore(
        ws.Workspace(name="x", entries=[ws.Entry("command", "zdecydowanie-nie-ma-takiego")]),
        dry_run=False,
        opener={"command": ws._run_command},
    )
    assert report["failed"]
    assert "PATH" in report["failed"][0]["why"]


def test_the_summary_names_the_workspace():
    report = ws.restore(a_workspace(), dry_run=False, opener={"url": lambda u: None, "command": lambda e: None})
    assert "poranek" in report["summary"]


# ── the skill: what "zapisz stan pracy" answers ────────────────────────────


def test_saving_without_a_list_asks_for_one_instead_of_saving_nothing(isolated_home):
    """Nothing is captured automatically — reading window titles would mean
    recording documents nobody agreed to record."""

    from ultron.permissions import PermissionStore
    import ultron.permissions as permissions
    from ultron.skills.builtin.workspace.skill import execute

    store = PermissionStore(isolated_home / "permissions.json")
    permissions.use_store(store)
    store.grant_all()
    try:
        result = execute(action="save", name="cokolwiek", entries=[])
    finally:
        permissions.use_store(None)

    assert result["needs"] == "entries"
    assert "automatycznie" in result["detail"]
    assert not list((isolated_home / "workspaces").glob("*.json")) if (isolated_home / "workspaces").exists() else True


def test_the_workspace_skill_is_routed_from_the_sentence_the_watcher_offers():
    """The watcher says "zapisz stan pracy"; saying it back must do something."""
    from ultron.router import route

    hit = route("zapisz stan pracy")
    assert hit is not None
    assert hit.skill == "workspace"
    assert hit.args["action"] == "save"
