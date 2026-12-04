"""Consent is asked once and then remembered — that is the whole contract."""

from __future__ import annotations

import json

import pytest

from ultron import permissions
from ultron.permissions import PermissionDenied, PermissionStore


@pytest.fixture()
def store(tmp_path, monkeypatch):
    instance = PermissionStore(tmp_path / "permissions.json")
    permissions.use_store(instance)
    yield instance
    permissions.use_store(None)


def test_a_fresh_install_has_never_asked(store):
    assert store.asked is False
    assert store.granted() == []
    assert len(store.pending()) == len(permissions.CATALOG)


def test_onboarding_answers_everything_at_once(store):
    """The point of the screen: no permission is left undecided afterwards."""
    store.apply(["system.read", "files.write"])
    assert store.asked is True
    assert store.granted() == ["files.write", "system.read"]
    assert store.pending() == []                      # nothing left to ask
    # Everything not chosen is an explicit refusal, not silence.
    assert set(store.revoked()) == {p.id for p in permissions.CATALOG} - {"system.read", "files.write"}


def test_denial_is_a_sentence_not_a_traceback(store):
    with pytest.raises(PermissionDenied) as caught:
        store.require("files.delete")
    message = str(caught.value)
    assert len(message) > 40
    assert "Usuwanie plików" in message        # names the capability
    assert "Ultron" in message                 # says where to change it
    assert caught.value.needs_onboarding is True


def test_grant_then_revoke_is_remembered(store):
    store.apply(["files.read"])
    store.revoke("files.read")
    assert store.has("files.read") is False
    store.grant("files.read")
    assert store.has("files.read") is True
    assert "files.read" not in store.revoked()


def test_grant_all_is_explicit(store):
    granted = store.grant_all()
    assert len(granted) == len(permissions.CATALOG)
    assert store.asked is True
    assert store.pending() == []


def test_state_survives_a_new_store_instance(tmp_path):
    first = PermissionStore(tmp_path / "p.json")
    first.apply(["notify"])
    second = PermissionStore(tmp_path / "p.json")
    assert second.asked is True
    assert second.has("notify")
    assert second.revoked()       # the refusals came back too


def test_the_file_holds_no_surprises(store):
    store.apply(["notify"])
    data = json.loads(store.path.read_text())
    assert data["understood"]
    assert set(data["granted"]) == {"notify"}
    # Nothing executable, nothing that grants a capability by accident.
    assert all(isinstance(v, (int, float)) for v in data["granted"].values())


def test_unknown_permission_is_rejected(store):
    with pytest.raises(KeyError):
        store.grant("nonsense.everything")
    with pytest.raises(PermissionDenied):
        store.require("nonsense.everything")


def test_every_catalog_entry_is_explained_in_both_languages():
    for item in permissions.CATALOG:
        assert item.title_pl and item.title_en
        assert len(item.why_pl) > 40 and len(item.why_en) > 40
        assert item.risk in ("low", "medium", "high")
    ids = [p.id for p in permissions.CATALOG]
    assert len(ids) == len(set(ids)), "duplicate permission id"


def test_preselected_items_are_the_harmless_ones():
    for pid in permissions.PRESELECTED:
        assert permissions.BY_ID[pid].risk in ("low", "medium")
    # Anything destructive must require a deliberate click.
    assert permissions.BY_ID["files.delete"].risk == "high"
    assert "files.delete" not in permissions.PRESELECTED
    assert "shell.run" not in permissions.PRESELECTED


def test_reset_runs_onboarding_again(store):
    store.apply(["notify"])
    store.reset()
    assert store.asked is False
    assert store.pending()
