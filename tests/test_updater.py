"""Updater tests: the parts that can destroy an installation.

Every network call is stubbed, but the checksum, path-traversal and version
logic are the real ones — those are the pieces that matter.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import zipfile

import pytest

from ultron import updater


# ── version maths ─────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "a,b,newer",
    [
        ("v0.2.0", "0.1.9", True),
        ("0.10.0", "0.9.9", True),
        ("v0.2.0", "0.2.0", False),
        ("1.0.0", "0.99.0", True),
        ("release-2.3.4", "2.3.3", True),
    ],
)
def test_version_ordering(a, b, newer):
    assert (updater.parse_version(a) > updater.parse_version(b)) is newer


def test_version_parses_messy_tags():
    assert updater.parse_version("v0.10.0-beta.1")[:3] == (0, 10, 0)
    assert updater.parse_version("nonsense") == (0, 0, 0, 0)


def test_prerelease_sorts_below_release():
    assert updater.parse_version("1.2.3-rc1") < updater.parse_version("1.2.3")


# ── release object ────────────────────────────────────────────────────────
def test_checksum_lookup_handles_binary_marker():
    release = updater.Release(
        tag="v1.0.0",
        version=(1, 0, 0, 0),
        notes="",
        checksums="abc123  *ultron-windows-x64.zip\ndef456  ultron-linux-x64.tar.gz\n",
    )
    assert release.checksum_for("ultron-windows-x64.zip") == "abc123"
    assert release.checksum_for("ultron-linux-x64.tar.gz") == "def456"
    assert release.checksum_for("missing.zip") is None


def test_platform_asset_is_known_for_common_platforms(monkeypatch):
    monkeypatch.setattr(updater.platform, "system", lambda: "Windows")
    monkeypatch.setattr(updater.platform, "machine", lambda: "AMD64")
    assert updater.asset_for_platform() == "ultron-windows-x64.zip"

    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    assert updater.asset_for_platform() == "ultron-linux-x64.tar.gz"


def test_unknown_platform_has_no_asset(monkeypatch):
    monkeypatch.setattr(updater.platform, "system", lambda: "Plan9")
    monkeypatch.setattr(updater.platform, "machine", lambda: "weird")
    assert updater.asset_for_platform() == ""


# ── install detection ─────────────────────────────────────────────────────
def test_source_checkout_is_not_self_updating():
    # Tests run from a git checkout, so the updater must refuse to swap files.
    assert updater.update_mode() == "git"
    assert updater.check_for_update()["can_self_update"] is False


def test_check_never_downloads_when_not_frozen(monkeypatch):
    called = {"http": 0}

    def boom(*args, **kwargs):
        called["http"] += 1
        raise AssertionError("must not contact the network for a git install")

    monkeypatch.setattr(updater, "_http_get", boom)
    info = updater.check_for_update()
    assert called["http"] == 0
    assert "hint" in info


# ── verification ──────────────────────────────────────────────────────────
def test_download_rejects_a_checksum_mismatch(tmp_path, monkeypatch):
    payload = b"malicious"
    release = updater.Release(
        tag="v9.9.9",
        version=(9, 9, 9, 0),
        notes="",
        assets={"ultron-linux-x64.tar.gz": "https://example.invalid/a.tgz"},
        checksums="0" * 64 + "  ultron-linux-x64.tar.gz\n",
    )
    monkeypatch.setattr(updater, "_http_get", lambda *a, **k: payload)
    with pytest.raises(updater.UpdateError, match="checksum mismatch"):
        updater.download_and_verify(release, "ultron-linux-x64.tar.gz", tmp_path)
    # The bad file must not survive a failed verification.
    assert not (tmp_path / "ultron-linux-x64.tar.gz").exists()


def test_download_refuses_an_unverifiable_asset(tmp_path, monkeypatch):
    release = updater.Release(
        tag="v9.9.9",
        version=(9, 9, 9, 0),
        notes="",
        assets={"ultron-linux-x64.tar.gz": "https://example.invalid/a.tgz"},
        checksums="",  # no SHA256SUMS.txt published
    )
    monkeypatch.setattr(updater, "_http_get", lambda *a, **k: b"payload")
    with pytest.raises(updater.UpdateError, match="no SHA256SUMS"):
        updater.download_and_verify(release, "ultron-linux-x64.tar.gz", tmp_path)


def test_download_accepts_a_matching_checksum(tmp_path, monkeypatch):
    payload = b"real release bytes"
    digest = hashlib.sha256(payload).hexdigest()
    release = updater.Release(
        tag="v9.9.9",
        version=(9, 9, 9, 0),
        notes="",
        assets={"ultron-linux-x64.tar.gz": "https://example.invalid/a.tgz"},
        checksums=f"{digest}  ultron-linux-x64.tar.gz\n",
    )
    monkeypatch.setattr(updater, "_http_get", lambda *a, **k: payload)
    archive = updater.download_and_verify(release, "ultron-linux-x64.tar.gz", tmp_path)
    assert archive.read_bytes() == payload


# ── extraction safety ─────────────────────────────────────────────────────
def test_zip_extraction_blocks_path_traversal(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../../escaped.txt", "nope")
    with pytest.raises(updater.UpdateError, match="unsafe path"):
        updater._extract(archive, tmp_path / "out")


def test_tar_extraction_blocks_path_traversal(tmp_path):
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        info = tarfile.TarInfo("../escaped.txt")
        data = b"nope"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    with pytest.raises(updater.UpdateError, match="unsafe path"):
        updater._extract(archive, tmp_path / "out")


def test_zip_extraction_works_for_a_normal_archive(tmp_path):
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("ultron.exe", "binary")
        zf.writestr("web/index.html", "<html>")
    updater._extract(archive, tmp_path / "out")
    assert (tmp_path / "out" / "ultron.exe").read_text(encoding="utf-8") == "binary"
    assert (tmp_path / "out" / "web" / "index.html").exists()


# ── apply refuses to run outside a frozen build ───────────────────────────
def test_apply_refuses_on_a_source_install(monkeypatch, tmp_path):
    release = updater.Release(tag="v9.9.9", version=(9, 9, 9, 0), notes="")
    monkeypatch.setattr(updater, "install_root", lambda: None)
    with pytest.raises(updater.UpdateError, match="packaged build"):
        updater.apply_update(release, "anything.zip")


# ── the swap scripts are syntactically what we think they are ─────────────
def test_swap_script_references_every_argument():
    for placeholder in ("$ROOT", "$NEW", "$OLD", "$PID"):
        assert placeholder in updater.SWAP_SCRIPT_POSIX
    for placeholder in ("%1", "%2", "%3", "%5"):
        assert placeholder in updater.SWAP_SCRIPT_WIN


class TestProgressAndErrors:
    def test_a_download_reports_progress_and_lands_the_file(self, tmp_path, monkeypatch):
        """The progress bar needs honest numbers; the file needs to arrive."""
        import httpx

        class FakeStream:
            status_code = 200

            def __init__(self):
                self.headers = {"Content-Length": "10"}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_bytes(self, chunk_size):
                yield b"01234"
                yield b"56789"

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url, headers=None):
                return FakeStream()

        monkeypatch.setattr(httpx, "Client", FakeClient)
        from ultron.updater import _download_streaming

        seen = []
        target = tmp_path / "asset.zip"
        _download_streaming("https://example.invalid/asset.zip", target, lambda done, total: seen.append((done, total)), 30.0)
        assert target.read_bytes() == b"0123456789"
        assert seen == [(5, 10), (10, 10)], "progress must report what the bar shows"

    def test_the_rate_limit_says_so_instead_of_quoting_http(self, monkeypatch):
        import httpx

        class FakeResponse:
            status_code = 403
            headers = {"X-RateLimit-Remaining": "0"}
            content = b""

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get(self, url, headers=None):
                return FakeResponse()

        monkeypatch.setattr(httpx, "Client", FakeClient)
        from ultron.updater import UpdateError, _http_get

        try:
            _http_get("https://api.github.com/repos/x/y/releases/latest")
            raise AssertionError("must raise")
        except UpdateError as exc:
            assert "rate limit" in str(exc)
