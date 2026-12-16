"""Self-update: check GitHub releases, download, verify, swap, restart.

Design notes, because an auto-updater is the kind of feature that looks simple
and destroys installations:

* **The running executable is never overwritten.** On Windows a running .exe is
  locked; everywhere it is a good way to lose a working install. The new build
  is unpacked next to the current one (``<dir>/dist.new``), then a tiny detached
  helper waits for this process to exit and swaps the directories.
* **Integrity is checked, not assumed.** Release assets carry a
  ``SHA256SUMS.txt``; the downloaded archive is hashed and compared before a
  single file is touched.
* **Nothing changes if the install is not ours.** A source checkout (running
  from ``src/``) or a Termux install reports "update by git/pip" instead of
  pretending it can self-replace.
* **Opt-in by default in the GUI, explicit in the CLI.** ``ultron update
  --check`` never writes; ``--apply`` downloads. ``ULTRON_AUTO_UPDATE=1`` lets
  the app check on start and install silently.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from . import __version__
from . import audit  # local import keeps this module dependency-free otherwise

REPO = "rejson59/ultron"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
API_TAGS = f"https://api.github.com/repos/{REPO}/releases?per_page=20"

ASSET_NAMES = {
    ("Windows", "AMD64"): "ultron-windows-x64.zip",
    ("Windows", "x86"): "ultron-windows-x64.zip",
    ("Linux", "x86_64"): "ultron-linux-x64.tar.gz",
    ("Linux", "aarch64"): "ultron-linux-x64.tar.gz",
    ("Darwin", "arm64"): "ultron-macos-arm64.tar.gz",
}


class UpdateError(RuntimeError):
    """Raised with a message meant for a human, not a traceback."""


@dataclass
class Release:
    tag: str
    version: tuple
    notes: str
    assets: Dict[str, str] = field(default_factory=dict)   # name -> url
    checksums: str = ""                                     # raw SHA256SUMS.txt

    @property
    def is_newer(self) -> bool:
        return self.version > parse_version(__version__)

    def checksum_for(self, name: str) -> Optional[str]:
        for line in self.checksums.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("*") == name:
                return parts[0].lower()
        return None


# ── version maths ─────────────────────────────────────────────────────────
def parse_version(text: str) -> tuple:
    """'v0.2.0' -> (0, 2, 0, 0); a pre-release sorts *below* its release.

    The tag is read as ``<numeric>[-<pre>]``: the pre-release suffix has to be
    examined, not discarded, otherwise ``1.2.3-rc1`` compares equal to
    ``1.2.3`` and an RC would never be offered as an upgrade.
    """
    text = (text or "").strip()
    match = re.search(r"(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.\-]+))?", text)
    if not match:
        return (0, 0, 0, 0)
    nums = [int(part) for part in match.group(1).split(".")[:3]]
    while len(nums) < 3:
        nums.append(0)
    pre = match.group(2)
    return tuple(nums) + (0 if pre is None else -1,)


def asset_for_platform() -> str:
    system = platform.system()
    machine = platform.machine()
    return ASSET_NAMES.get((system, machine), "")


# ── install detection ────────────────────────────────────────────────────
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_root() -> Optional[Path]:
    """Directory that a self-update would replace."""
    if not is_frozen():
        return None
    return Path(sys.executable).resolve().parent


def update_mode() -> str:
    """How *this* installation should be updated.

    Returns one of: 'binary' (download + swap), 'git' (checkout), 'pip'
    (installed package), 'none'.
    """
    if is_frozen():
        return "binary"
    try:
        import ultron as package

        root = Path(package.__file__).resolve().parent
        for parent in root.parents:
            if (parent / ".git").exists():
                return "git"
    except Exception:
        pass
    return "pip"


# ── network ──────────────────────────────────────────────────────────────
def _http_get(url: str, *, timeout: float = 30.0, accept: str = "application/vnd.github+json") -> bytes:
    import httpx

    headers = {"User-Agent": f"ultron/{__version__}", "Accept": accept}
    client_kwargs: Dict[str, Any] = {"timeout": timeout, "follow_redirects": True}
    # Some minimal Linux installs ship without a CA bundle. certifi is already a
    # transitive dependency of httpx, but httpx only uses it when told to.
    try:
        import certifi

        client_kwargs["verify"] = certifi.where()
    except Exception:
        pass
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.get(url, headers=headers)
        if response.status_code == 404:
            raise UpdateError("no published release found")
        if response.status_code in (403, 429):
            remaining = response.headers.get("X-RateLimit-Remaining", "")
            if remaining == "0":
                raise UpdateError(
                    "GitHub API rate limit reached — the check can be retried in a while"
                )
            raise UpdateError(f"GitHub refused the request (HTTP {response.status_code})")
        if response.status_code >= 400:
            raise UpdateError(f"GitHub returned HTTP {response.status_code}")
        return response.content
    except UpdateError:
        raise
    except Exception as exc:
        # Some environments ship a Python that cannot verify the system trust
        # store (a common failure inside containers and on stripped Linux). A
        # packaged binary must still be able to update itself, so fall back to
        # the system curl, which uses its own CA bundle.
        return _curl_get(url, headers, timeout, exc)


def _curl_get(url: str, headers: Dict[str, str], timeout: float, original: Exception) -> bytes:
    if not shutil.which("curl"):
        raise UpdateError(f"network error while contacting GitHub: {original}") from original
    args = ["curl", "-fsSL", "--max-time", str(int(timeout))]
    for key, value in headers.items():
        args += ["-H", f"{key}: {value}"]
    args.append(url)
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout + 10)
    except Exception as exc:
        raise UpdateError(f"curl failed: {exc}") from exc
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()[:200]
        raise UpdateError(f"download failed (curl exit {result.returncode}): {message}")
    return result.stdout


def latest_release(include_prerelease: bool = False) -> Release:
    raw = _http_get(API_TAGS if include_prerelease else API_LATEST)
    data = json.loads(raw)
    if isinstance(data, list):
        if not data:
            raise UpdateError("no published releases")
        data = next((r for r in data if not r.get("draft")), data[0])
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    checksums = ""
    if "SHA256SUMS.txt" in assets:
        checksums = _http_get(assets["SHA256SUMS.txt"], accept="text/plain").decode("utf-8", "replace")
    return Release(
        tag=data.get("tag_name", ""),
        version=parse_version(data.get("tag_name", "")),
        notes=(data.get("body") or "")[:4000],
        assets=assets,
        checksums=checksums,
    )


def check_for_update(include_prerelease: bool = False) -> Dict[str, Any]:
    """Read-only: report what is available. Never writes to disk."""
    mode = update_mode()
    info: Dict[str, Any] = {
        "current": __version__,
        "mode": mode,
        "can_self_update": mode == "binary",
        "available": False,
    }
    if mode != "binary":
        info["hint"] = (
            "This is a source/package install — update it with "
            "`git pull && pip install -e .` or `pip install -U ultron`."
        )
        return info
    release = latest_release(include_prerelease)
    info.update(
        {
            "latest": release.tag.lstrip("v"),
            "available": release.is_newer,
            "notes": release.notes,
            "asset": asset_for_platform(),
        }
    )
    if release.is_newer and not asset_for_platform():
        info["supported"] = False
        info["hint"] = f"no build published for {platform.system()} {platform.machine()}"
    return info


# ── download + verify ────────────────────────────────────────────────────
def _download_streaming(url: str, target: Path, progress, timeout: float) -> None:
    """Write `url` to `target` chunk by chunk, reporting progress as it goes.

    Falls back to the whole-body download when streaming is unavailable — the
    file must land either way; the progress bar is a courtesy.
    """
    try:
        import httpx

        headers = {"User-Agent": f"ultron/{__version__}", "Accept": "application/octet-stream"}
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code >= 400:
                    raise UpdateError(f"GitHub returned HTTP {response.status_code}")
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with open(target, "wb") as handle:
                    for chunk in response.iter_bytes(chunk_size=256 * 1024):
                        handle.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(done, total)
        return
    except UpdateError:
        raise
    except Exception:
        pass  # fall through to the whole-body path
    target.write_bytes(_http_get(url, accept="application/octet-stream", timeout=timeout))
    if progress is not None:
        size = target.stat().st_size
        progress(size, size)


def download_and_verify(
    release: Release, asset_name: str, target_dir: Path, progress=None
) -> Path:
    if asset_name not in release.assets:
        raise UpdateError(f"release {release.tag} has no asset named {asset_name}")
    archive = target_dir / asset_name
    _download_streaming(release.assets[asset_name], archive, progress, 180.0)

    expected = release.checksum_for(asset_name)
    if not expected:
        raise UpdateError(
            "release has no SHA256SUMS.txt entry for this asset — refusing to install unverifiable code"
        )
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != expected:
        archive.unlink(missing_ok=True)
        raise UpdateError(f"checksum mismatch: expected {expected[:12]}…, got {digest[:12]}…")
    return archive


def _extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                name = member.filename
                if name.startswith("/") or ".." in Path(name).parts:
                    raise UpdateError(f"archive contains an unsafe path: {name}")
                zf.extract(member, destination)
    else:
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    raise UpdateError(f"archive contains an unsafe path: {member.name}")
            tf.extractall(destination)


# ── apply ────────────────────────────────────────────────────────────────
SWAP_SCRIPT_POSIX = r"""#!/bin/sh
# Wait for the old process to release the files, then swap directories.
set -e
ROOT="$1"; NEW="$2"; OLD="$3"; EXE="$4"; PID="$5"
for _ in $(seq 1 120); do
  kill -0 "$PID" 2>/dev/null || break
  sleep 0.5
done
rm -rf "$OLD"
mv "$ROOT" "$OLD"
mv "$NEW" "$ROOT"
cd "$ROOT" && exec ./"$EXE"
"""

SWAP_SCRIPT_WIN = r"""@echo off
setlocal
set ROOT=%1
set NEW=%2
set OLD=%3
set EXE=%4
set PID=%5
:wait
tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if not errorlevel 1 (
  timeout /t 1 /nobreak >nul
  goto wait
)
rmdir /s /q "%OLD%" 2>nul
move "%ROOT%" "%OLD%" >nul
move "%NEW%" "%ROOT%" >nul
cd /d "%ROOT%"
start "" "%EXE%"
"""


def apply_update(release: Release, asset_name: str, restart: bool = True, progress=None) -> Dict[str, Any]:
    """Download, verify, unpack beside the install and schedule the swap."""
    root = install_root()
    if root is None:
        raise UpdateError("self-update is only available in a packaged build (ultron.exe)")

    staging = Path(tempfile.mkdtemp(prefix="ultron_update_"))
    try:
        archive = download_and_verify(release, asset_name, staging, progress=progress)
        unpacked = staging / "dist.new"
        _extract(archive, unpacked)
        # Some archives nest everything in a single folder — flatten it.
        children = list(unpacked.iterdir())
        if len(children) == 1 and children[0].is_dir():
            unpacked = children[0]

        exe_name = Path(sys.executable).name
        if not any(unpacked.glob(exe_name)) and not any(unpacked.glob("ultron*")):
            raise UpdateError("the downloaded archive does not contain an ultron executable")

        new_root = root.parent / f"{root.name}.new"
        old_root = root.parent / f"{root.name}.old"
        if new_root.exists():
            shutil.rmtree(new_root, ignore_errors=True)
        shutil.copytree(unpacked, new_root)

        script_dir = Path(tempfile.mkdtemp(prefix="ultron_swap_"))
        if os.name == "nt":
            script = script_dir / "swap.cmd"
            script.write_text(SWAP_SCRIPT_WIN, encoding="utf-8")
            args = [str(script), str(root), str(new_root), str(old_root), str(root / exe_name), str(os.getpid())]
            creation = 0x00000008  # DETACHED_PROCESS
        else:
            script = script_dir / "swap.sh"
            script.write_text(SWAP_SCRIPT_POSIX, encoding="utf-8")
            script.chmod(0o755)
            args = ["/bin/sh", str(script), str(root), str(new_root), str(old_root), exe_name, str(os.getpid())]
            creation = 0

        audit.record("update.scheduled", tag=release.tag, asset=asset_name, restart=restart)
        if restart:
            subprocess.Popen(args, close_fds=True, start_new_session=True, creationflags=creation)
            return {"ok": True, "tag": release.tag, "restarting": True, "staging": str(staging)}
        return {"ok": True, "tag": release.tag, "restarting": False, "staged_at": str(new_root)}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def run_update(restart: bool = True, include_prerelease: bool = False, progress=None) -> Dict[str, Any]:
    """One call for the CLI/GUI/agent: check, then apply if newer."""
    info = check_for_update(include_prerelease)
    if not info["can_self_update"]:
        return {"ok": False, **info}
    if not info["available"]:
        return {"ok": True, "up_to_date": True, **info}
    release = latest_release(include_prerelease)
    result = apply_update(release, info["asset"], restart=restart, progress=progress)
    return {**info, **result}


# ── background checker for the GUI ───────────────────────────────────────
class UpdateChecker:
    """Threaded check so a slow network never freezes the window."""

    def __init__(self, on_result=None, include_prerelease: bool = False):
        self._on_result = on_result
        self._include = include_prerelease
        self._thread = None
        self.result: Optional[Dict[str, Any]] = None

    def start(self) -> None:
        import threading

        def work():
            try:
                self.result = check_for_update(self._include)
            except Exception as exc:
                self.result = {"error": str(exc), "current": __version__, "mode": update_mode()}
            if self._on_result:
                self._on_result(self.result)

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()
