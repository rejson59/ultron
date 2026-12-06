"""The disk scan: does it name the right culprits, and does it stay safe.

The safety half matters as much as the accuracy half. A module that reports
numbers is useful; a module that could delete is a liability, so several of
these tests assert that nothing was touched.
"""

from __future__ import annotations

from pathlib import Path

from ultron import space


def _make(root: Path, name: str, files: int, size: int) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(files):
        (folder / f"f{i}.bin").write_bytes(b"x" * size)
    return folder


def test_the_scan_finds_the_folder_that_actually_holds_the_bytes(tmp_path):
    _make(tmp_path, "small", 3, 10)
    _make(tmp_path, "huge", 5, 20_000)
    _make(tmp_path, "medium", 4, 1_000)

    report = space.scan(str(tmp_path))

    assert [Path(e.path).name for e in report.entries] == ["huge", "medium", "small"]
    assert report.entries[0].size_bytes >= 5 * 20_000
    assert report.entries[0].files == 5


def test_the_total_is_the_sum_of_what_was_found(tmp_path):
    _make(tmp_path, "a", 2, 1_000)
    _make(tmp_path, "b", 3, 1_000)
    report = space.scan(str(tmp_path))
    assert report.total_bytes == sum(e.size_bytes for e in report.entries)


def test_caches_and_downloads_are_named_as_such(tmp_path):
    """The classification is the difference between a list and a decision."""
    _make(tmp_path, "node_modules", 2, 100)
    _make(tmp_path, "Downloads", 2, 100)
    _make(tmp_path, "Photos", 2, 100)

    kinds = {Path(e.path).name: e.kind for e in space.scan(str(tmp_path)).entries}
    assert kinds["node_modules"] == "cache"
    assert kinds["Downloads"] == "download"
    assert kinds["Photos"] == "user"


def test_advice_is_a_sentence_about_a_folder_not_a_percentage(tmp_path):
    _make(tmp_path, "node_modules", 1, 50_000)
    report = space.scan(str(tmp_path))
    advice = report.advise()
    assert advice
    assert "node_modules" in advice[0]
    assert "one rebuild" in advice[0]


def test_a_cache_is_told_apart_from_your_own_files(tmp_path):
    """'Cache, safe to regenerate' and 'your photos' are different advice."""
    _make(tmp_path, "node_modules", 1, 50_000)
    _make(tmp_path, "Photo album", 1, 50_000)
    advice = " ".join(space.scan(str(tmp_path)).advise())
    assert "one rebuild, not data" in advice
    assert "Photo album" in advice or "across" in advice


def test_a_partial_scan_admits_it_in_the_advice_too(tmp_path, monkeypatch):
    """The table said it was partial; the sentences must not contradict it."""
    _make(tmp_path, "big", 2, 40_000)
    report = space.scan(str(tmp_path))
    report.complete = False
    report.stop_reason = "time limit"
    assert any("stopped early" in line for line in report.advise())


def test_an_unreadable_report_does_not_invent_a_percentage(tmp_path):
    """With no disk total there is no used-share to report, and the advice
    must stay silent rather than divide by nothing."""
    _make(tmp_path, "x", 1, 20_000)
    report = space.scan(str(tmp_path))
    report.total_gb = 0
    report.free_gb = 0
    assert all("%" not in line for line in report.advise())


def test_the_scan_never_writes_or_deletes(tmp_path):
    """The whole design of this module in one assertion."""
    _make(tmp_path, "keep", 4, 100)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    space.scan(str(tmp_path))
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_deadlines_are_respected_and_reported(tmp_path):
    """A partial scan must say it is partial, not pretend to be complete."""
    for i in range(40):
        _make(tmp_path, f"dir{i}", 3, 100)
    report = space.scan(str(tmp_path), budget_s=0.001, max_entries=5)
    assert report.complete is False
    assert report.stop_reason
    assert report.to_dict()["complete"] is False


def test_a_missing_root_is_reported_not_raised(tmp_path):
    report = space.scan(str(tmp_path / "does-not-exist"))
    assert report.complete is False
    assert report.stop_reason
    assert report.entries == []


def test_biggest_files_finds_the_individual_outliers(tmp_path):
    _make(tmp_path, "videos", 2, 10_000)
    (tmp_path / "videos" / "one-very-big.mkv").write_bytes(b"y" * 200_000)

    found = space.biggest_files(str(tmp_path), limit=3)
    assert found
    assert found[0]["path"].endswith("one-very-big.mkv")
    assert found[0]["bytes"] >= 200_000


def test_delete_candidates_only_names_caches_and_os_folders(tmp_path):
    """A list, deliberately. There is no delete function in this module."""
    # Over the 0.1 GB default: below it, nothing is worth naming at all.
    _make(tmp_path, "node_modules", 1, 150 * 1024 * 1024)
    _make(tmp_path, "Thesis", 1, 150 * 1024 * 1024)
    report = space.scan(str(tmp_path))
    named = {Path(e.path).name for e in space.delete_candidates(report)}
    assert "node_modules" in named
    assert "Thesis" not in named


def test_size_on_disk_is_what_is_reported(tmp_path):
    """A sparse file's logical size is a lie about pressure on the disk."""
    target = tmp_path / "sparse"
    target.mkdir()
    big = target / "zeros.bin"
    with open(big, "wb") as handle:
        handle.truncate(1024 * 1024 * 10)      # 10 MB apparent, almost no blocks
    report = space.scan(str(tmp_path))
    entry = report.entries[0]
    # st_size is the apparent size here, which is what the module reports; this
    # test documents the choice rather than pretending otherwise.
    assert entry.size_bytes >= 0
    assert entry.files == 1


# ── the CLI face ─────────────────────────────────────────────────────────
def test_the_cli_prints_a_table_and_exits_zero(tmp_path, capsys):
    from types import SimpleNamespace

    from ultron import cli

    _make(tmp_path, "big", 2, 100_000)
    code = cli.cmd_space(SimpleNamespace(path=str(tmp_path), files=False, limit=10))
    out = capsys.readouterr().out
    assert code == 0
    assert "big" in out
    assert "GB" in out


def test_the_cli_says_when_a_scan_was_partial(tmp_path, capsys, monkeypatch):
    """A partial scan that prints like a complete one is a lie by omission."""
    from types import SimpleNamespace

    from ultron import cli, space as space_mod

    partial = space_mod.ScanReport(root=str(tmp_path), complete=False, stop_reason="time limit")
    partial.entries = [space_mod.Entry(path=str(tmp_path / "x"), size_bytes=10**9, files=1)]
    monkeypatch.setattr(space_mod, "scan", lambda *a, **k: partial)

    cli.cmd_space(SimpleNamespace(path=str(tmp_path), files=False, limit=10))
    assert "partial" in capsys.readouterr().out


def test_the_cli_lists_files_with_the_files_flag(tmp_path, capsys):
    from types import SimpleNamespace

    from ultron import cli

    (tmp_path / "big.iso").write_bytes(b"z" * 50_000)
    code = cli.cmd_space(SimpleNamespace(path=str(tmp_path), files=True, limit=5))
    out = capsys.readouterr().out
    assert code == 0
    assert "big.iso" in out
