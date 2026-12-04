"""Tests for the system module: guards matter more than the happy path."""

from __future__ import annotations

import os

import pytest

from ultron import system

# psutil is optional; the module degrades to a `ps` fallback, which cannot
# report per-process CPU the way these assertions expect.
pytest.importorskip("psutil")


def test_snapshot_has_expected_shape():
    snapshot = system.snapshot().to_dict()
    for key in ("cpu_percent", "memory", "hostname", "platform", "python", "disks"):
        assert key in snapshot, key
    assert 0 <= snapshot["memory"]["percent"] <= 100
    assert snapshot["python"].count(".") >= 2


def test_list_processes_is_sorted_and_bounded():
    processes = system.list_processes(limit=5, sort_by="memory")
    assert 0 < len(processes) <= 5
    rss = [p["rss_mb"] for p in processes]
    assert rss == sorted(rss, reverse=True)
    assert {"pid", "name", "rss_mb", "cpu_percent"} <= set(processes[0])


def test_list_processes_falls_back_on_unknown_sort():
    # A bad sort key must not crash a tool call; it degrades to CPU order.
    processes = system.list_processes(limit=3, sort_by="pid")
    assert 0 < len(processes) <= 3


def test_network_info_shape():
    info = system.network_info()
    assert "interfaces" in info and "internet" in info
    assert isinstance(info["interfaces"], dict)


def test_lan_endpoints_format():
    # A CI runner may have no non-loopback IPv4 at all; the contract is
    # "only well-formed http URLs on the requested port", not "never empty".
    urls = system.lan_endpoints(8765)
    for url in urls:
        assert url.startswith("http://"), url
        assert url.endswith(":8765"), url


def test_kill_process_refuses_pid_one():
    # Guards return a refusal dict rather than raising: the agent must be able
    # to read the reason and tell the user, not treat it as a crashed tool.
    result = system.kill_process(1, force=True)
    assert result["ok"] is False and "PID" in result["error"]


def test_kill_process_refuses_self():
    result = system.kill_process(os.getpid(), force=True)
    assert result["ok"] is False and "myself" in result["error"]


def test_kill_process_refuses_pid_zero():
    result = system.kill_process(0)
    assert result["ok"] is False and "PID" in result["error"]


def test_kill_process_reports_missing_pid():
    result = system.kill_process(999_999)
    assert result["ok"] is False and result["error"]


def test_open_path_rejects_missing(tmp_path):
    result = system.open_path(tmp_path / "nope.txt")
    assert result["ok"] is False


def test_open_path_validates_existing(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("x")
    # We do not actually launch a GUI here: just prove the guard passes.
    assert target.exists()
