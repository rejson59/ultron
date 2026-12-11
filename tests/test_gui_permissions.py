"""Permissions in Settings: the screen the refusal message points at.

Every permission refusal in this app ends with "enable it in Settings → Permissions".
That screen did not exist, so the sentence sent people to a place that was not
there — and the only way to grant a permission was the terminal command the same
message mentions second. A message with a dead first instruction is worse than one
instruction.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ultron.permissions import CATALOG, PermissionStore

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src" / "ultron" / "gui"


def test_the_settings_dialog_builds_a_checkbox_for_every_permission():
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    assert "from ..permissions import CATALOG, store" in source, (
        "Settings does not read the catalogue, so it cannot list what it offers"
    )
    assert "for perm in perms:" in source, "no loop over the catalogue"
    assert "QCheckBox(label)" in source
    assert "self.permission_boxes.append((perm.id, box))" in source, (
        "the boxes are built but not kept, so they can never be saved"
    )


def test_saving_permissions_is_separate_from_saving_keys():
    """A permission file that cannot be written must not lose the API keys typed
    in the same dialog, and the reverse."""
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    assert "def _save_permissions(self)" in source
    match = re.search(r"def _save\(self\) -> None:(.*?)\n    def ", source, re.S)
    assert match, "_save is gone"
    body = match.group(1)
    assert body.index("save_env") < body.index("_save_permissions"), (
        "permissions are written before .env; a failure there would skip the keys"
    )


def test_the_refusal_message_names_a_screen_that_exists():
    """The sentence says "Settings → Permissions". This asserts the label the
    dialog uses and the sentence that sends people there agree."""
    from ultron import permissions

    source = Path(permissions.__file__).read_text(encoding="utf-8")
    assert "Ustawienia" in source or "Settings" in source, (
        "the refusal no longer points anywhere"
    )
    strings = (GUI / "i18n.py").read_text(encoding="utf-8")
    assert '"settings.permissions"' in strings, "the section heading is not translated"
    # Both languages must have the heading, or one of them sends people nowhere.
    heading = re.search(r'"settings\.permissions": \{"pl": "([^"]+)", "en": "([^"]+)"\}', strings)
    assert heading, "settings.permissions is not a two-language entry"
    assert heading.group(1) != heading.group(2)


def test_grant_and_revoke_round_trip_through_the_store(tmp_path):
    """The checkbox writes through the same store the agent reads.

    Checked against the real `PermissionStore`, not a mock: the point is that the
    screen and the refusal share one file.
    """
    store = PermissionStore(path=tmp_path / "permissions.json")
    assert not store.has("screen.capture")

    store.grant("screen.capture")
    assert store.has("screen.capture")
    assert "screen.capture" in store.granted()

    # A second store on the same path — the restart case.
    again = PermissionStore(path=tmp_path / "permissions.json")
    assert again.has("screen.capture"), "the grant did not survive being read back"

    again.revoke("screen.capture")
    assert not PermissionStore(path=tmp_path / "permissions.json").has("screen.capture")


def test_every_catalogue_entry_has_both_languages_and_a_reason():
    """A checkbox with an empty tooltip is a permission asked for without a why."""
    for perm in CATALOG:
        assert perm.title_pl and perm.title_en, f"{perm.id} has a missing title"
        assert perm.why_pl and perm.why_en, f"{perm.id} has no explanation"
        assert perm.title_pl != perm.title_en, f"{perm.id} is not translated"


@pytest.mark.parametrize("perm_id", ["screen.capture", "files.write", "shell.run"])
def test_the_dangerous_ones_are_not_granted_by_default(tmp_path, perm_id):
    """Settings shows them unchecked for a new install; a default-granted
    dangerous permission would make the screen a formality."""
    store = PermissionStore(path=tmp_path / "permissions.json")
    assert not store.has(perm_id)
