"""A network watcher is judged by the alerts it does not send.

Most of these tests are about double-reporting and false alarms, because a
device monitor that says "3 things happened" when one did is a monitor people
stop reading — and then it misses the one that mattered.
"""

from __future__ import annotations

import pytest

from ultron import netsentinel as ns


def dev(ip, mac, vendor=""):
    return ns.Device(ip=ip, mac=mac, vendor=vendor)


@pytest.fixture(autouse=True)
def scratch_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))


HOME = [dev("192.168.1.1", "aa:00:00:00:00:01", "Router"),
        dev("192.168.1.10", "aa:00:00:00:00:10", "Apple")]


def test_the_first_scan_is_a_baseline_not_a_list_of_arrivals():
    """"12 new devices" on a fresh install is noise that makes the second run
    look broken."""
    result = ns.compare(HOME, None)
    assert result.first_scan is True
    assert result.changes == []
    assert "Pierwszy skan" in result.summary()


def test_a_device_that_joins_is_new():
    joined = HOME + [dev("192.168.1.20", "aa:00:00:00:00:20", "Samsung")]
    result = ns.compare(joined, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    assert [c.kind for c in result.changes] == ["new"]
    assert "Samsung" in result.changes[0].sentence()


def test_a_new_lease_on_known_hardware_moved_it_did_not_arrive():
    """DHCP renumbering is not a new device, and calling it one is how people
    end up changing their wifi password for no reason."""
    moved = [HOME[0], dev("192.168.1.11", "aa:00:00:00:00:10", "Apple")]
    result = ns.compare(moved, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    kinds = [c.kind for c in result.changes]
    assert "moved" in kinds
    assert "new" not in kinds


def test_new_hardware_on_a_known_address_is_renamed_and_is_serious():
    """The router under a stable IP growing a different MAC is the one change
    worth reacting to — and the tool says what it saw, not why."""
    swapped = [dev("192.168.1.1", "de:ad:be:ef:00:01"), HOME[1]]
    result = ns.compare(swapped, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    assert [c.kind for c in result.changes] == ["renamed"]
    assert "zamiast aa:00:00:00:00:01" in result.changes[0].sentence()
    assert result.serious and result.serious[0].kind == "renamed"


def test_a_swapped_router_is_reported_once_not_twice():
    """The first version said "different hardware at 192.168.1.1" *and* "the old
    router is gone" — one event told as two."""
    swapped = [dev("192.168.1.1", "de:ad:be:ef:00:01"), HOME[1]]
    result = ns.compare(swapped, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    assert len(result.changes) == 1, [c.sentence() for c in result.changes]
    assert "znikn" not in result.summary()


def test_a_departure_is_reported_as_weak_evidence_not_as_an_alarm():
    """ARP entries expire by themselves. A tool that shouts about them teaches
    people to ignore the tool."""
    result = ns.compare([HOME[0]], {"at": "x", "devices": [d.to_dict() for d in HOME]})
    gone = [c for c in result.changes if c.kind == "gone"]
    assert gone
    assert "słaby dowód" in gone[0].sentence()
    assert all(c.kind != "gone" for c in result.serious)


def test_nothing_changed_says_exactly_that():
    result = ns.compare(HOME, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    assert result.changes == []
    assert "Bez zmian" in result.summary()


def test_a_corrupt_baseline_takes_a_fresh_one_instead_of_failing():
    """A broken state file is the one moment the tool must still work."""
    from ultron import paths

    path = paths.ultron_home() / "network_baseline.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    assert ns.load_baseline() is None
    result = ns.scan_and_compare({"neighbours": [d.to_dict() for d in HOME]})
    assert result.first_scan is True
    assert ns.load_baseline() is not None, "the fresh baseline must be written"


def test_scan_and_compare_remembers_so_the_next_run_has_something_to_diff():
    first = ns.scan_and_compare({"neighbours": [d.to_dict() for d in HOME]})
    assert first.first_scan
    second = ns.scan_and_compare({"neighbours": [d.to_dict() for d in HOME + [dev("10.0.0.9", "bb:00:00:00:00:09")]]})
    assert second.first_scan is False
    assert [c.kind for c in second.changes] == ["new"]


def test_forgetting_the_baseline_is_allowed_and_named():
    ns.save_baseline(HOME)
    assert ns.forget_baseline() is True
    assert ns.load_baseline() is None
    assert ns.forget_baseline() is False


def test_advice_does_not_invent_a_reason():
    swapped = [dev("192.168.1.1", "de:ad:be:ef:00:01"), HOME[1]]
    result = ns.compare(swapped, {"at": "x", "devices": [d.to_dict() for d in HOME]})
    advice = " ".join(ns.advise(result))
    assert "nie zgaduje" in advice
    assert "podrobiony" in advice, "the possibility is named without being asserted"


def test_the_comparison_serialises_for_the_agent():
    result = ns.compare(HOME, {"at": "x", "devices": [d.to_dict() for d in HOME[:-1]]})
    payload = result.to_dict()
    assert payload["now"] == 2
    assert payload["before"] == 1
    assert payload["summary"]
    assert all("sentence" in c for c in payload["changes"])
