"""The Installed apps (Add/Remove Programs) entry: shape and registry edges.

An app the Settings app does not know about cannot be uninstalled from the
place everyone looks first. The record's shape is pure and pinned here; the
registry calls are faked so these tests own neither HKCU nor the platform.
"""

from __future__ import annotations

import sys

from ultron import arp


def test_entry_values_name_the_program_the_version_and_a_quoted_uninstaller(tmp_path):
    values = arp.entry_values(tmp_path / "Programy" / "Ultron", "ultron.exe", "0.6.3")
    assert values["DisplayName"] == "Ultron"
    assert values["DisplayVersion"] == "0.6.3"
    exe = tmp_path / "Programy" / "Ultron" / "ultron.exe"
    assert values["DisplayIcon"] == str(exe)
    # The path will contain spaces on any sane machine; unquoted it would be
    # two commands to Windows, the first of which does not exist.
    assert values["UninstallString"] == f'"{exe}" uninstall'
    assert values["QuietUninstallString"] == f'"{exe}" uninstall --quiet'
    assert values["NoModify"] == 1 and values["NoRepair"] == 1
    assert isinstance(values["EstimatedSize"], int) and values["EstimatedSize"] >= 0


class _FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self):
        self.written = {}
        self.deleted = []
        self.fail_delete = False

    def CreateKey(self, root, path):
        assert root == "HKCU" and path == arp.KEY_PATH
        return "key"

    def SetValueEx(self, key, name, _reserved, kind, value):
        self.written[name] = (kind, value)

    def CloseKey(self, key):
        assert key == "key"

    def DeleteKey(self, root, path):
        if self.fail_delete:
            raise FileNotFoundError(path)
        self.deleted.append((root, path))


def test_register_writes_every_value_with_the_right_kind(monkeypatch, tmp_path):
    fake = _FakeWinreg()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert arp.register(tmp_path / "d", "ultron.exe", "0.6.3") is True
    assert fake.written["DisplayName"] == (fake.REG_SZ, "Ultron")
    assert fake.written["NoModify"] == (fake.REG_DWORD, 1)
    assert set(fake.written) == set(arp.entry_values(tmp_path / "d", "ultron.exe", "0.6.3"))


def test_unregister_removes_the_key_and_counts_gone_as_done(monkeypatch):
    fake = _FakeWinreg()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert arp.unregister() is True
    assert fake.deleted == [("HKCU", arp.KEY_PATH)]
    # Deleting what is not there is the goal state, not a failure.
    fake.fail_delete = True
    assert arp.unregister() is True


def test_off_windows_the_registry_is_never_touched(monkeypatch, tmp_path):
    fake = _FakeWinreg()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert arp.register(tmp_path, "u.exe", "1") is False
    assert arp.unregister() is False
    assert fake.written == {} and fake.deleted == []
