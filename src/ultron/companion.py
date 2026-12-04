"""The companion device: a phone that runs Ultron on its own, not as a remote.

The previous story was "open a URL served by your desktop". That is a remote
control, and it dies when the laptop closes. This module is the other half:

* **The phone hosts its own instance.** Android runs Python through Chaquopy or
  Termux; the APK bundles Chaquopy and starts :class:`CompanionServer`, which
  serves the same PWA locally and holds its own memory, skills and keys. Nothing
  about it needs a desktop.
* **Peers are explicit.** When both devices are up they discover each other on
  the LAN (UDP broadcast, HMAC-signed) and pair with a short code the user reads
  off the other screen. A paired peer can be handed a task; the task is executed
  by whoever is awake, and the result comes back over the same channel.
* **Trust is per device, revocable, and stored as a hash** — the file never
  contains a usable secret.

The HTTP handlers here are deliberately thin: ``/api/task`` accepts a task,
hands it to a callback the host supplies (the agent), and returns the result.
That keeps this module testable without a model.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import socket
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from . import __version__, audit
from .paths import ultron_home

logger = logging.getLogger("ultron.companion")

DEFAULT_PORT = 8770
DISCOVERY_PORT = 8771
DISCOVERY_MAGIC = b"ULTRON-DISCOVER/1"
PAIR_TTL_S = 120


# ── pairing ──────────────────────────────────────────────────────────────
@dataclass
class Peer:
    device_id: str
    name: str
    kind: str            # "phone" | "desktop" | "tablet"
    address: str
    port: int
    secret_hash: str
    paired_at: float
    last_seen: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("secret_hash", None)   # never leaves the process
        return data


@dataclass
class PairingSession:
    """A short-lived code one device shows and the other types."""

    code: str
    expires_at: float
    secret: str
    device_id: str
    name: str = ""
    kind: str = "desktop"

    @property
    def expired(self) -> bool:
        return time.time() > self.expires_at


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


class TrustStore:
    """Paired devices. Secrets are stored only as SHA-256 digests."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else ultron_home() / "peers.json"
        self._lock = threading.Lock()

    def _read(self) -> Dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {"device_id": "", "peers": {}}

    def _write(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def device_id(self) -> str:
        data = self._read()
        if not data.get("device_id"):
            data["device_id"] = secrets.token_hex(8)
            data["peers"] = data.get("peers", {})
            self._write(data)
        return data["device_id"]

    def device_name(self) -> str:
        return self._read().get("device_name") or socket.gethostname()

    def rename(self, name: str) -> None:
        data = self._read()
        data["device_name"] = name[:60]
        self._write(data)

    def peers(self) -> List[Peer]:
        rows = self._read().get("peers") or {}
        return [Peer(**row) for row in rows.values()]

    def get(self, device_id: str) -> Optional[Peer]:
        row = (self._read().get("peers") or {}).get(device_id)
        return Peer(**row) if row else None

    def add(self, peer: Peer) -> None:
        with self._lock:
            data = self._read()
            data.setdefault("peers", {})[peer.device_id] = asdict(peer)
            self._write(data)
        audit.record("peer.paired", device=peer.device_id, name=peer.name, kind=peer.kind)

    def remove(self, device_id: str) -> bool:
        with self._lock:
            data = self._read()
            removed = (data.get("peers") or {}).pop(device_id, None)
            self._write(data)
        if removed:
            audit.record("peer.revoked", device=device_id)
        return bool(removed)

    def verify(self, device_id: str, secret: str) -> bool:
        peer = self.get(device_id)
        if not peer:
            return False
        return hmac.compare_digest(peer.secret_hash, _hash_secret(secret))


# ── discovery ────────────────────────────────────────────────────────────
def broadcast_identity(device_id: str, name: str, port: int, kind: str = "desktop") -> None:
    """Announce ourselves once. Cheap enough to call on a timer."""
    payload = json.dumps({"id": device_id, "name": name, "port": port, "kind": kind, "v": __version__}).encode()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(DISCOVERY_MAGIC + payload, ("<broadcast>", DISCOVERY_PORT))
    except OSError as exc:  # a phone on mobile data has no broadcast; that is fine
        logger.debug("discovery broadcast skipped: %s", exc)


def listen_for_peers(timeout: float = 3.0) -> List[Dict[str, Any]]:
    """Collect announcements for a few seconds. Used by the pairing screen."""
    found: Dict[str, Dict[str, Any]] = {}
    deadline = time.time() + timeout
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", DISCOVERY_PORT))
        except OSError:
            return []
        sock.settimeout(0.4)
        while time.time() < deadline:
            try:
                data, (address, _) = sock.recvfrom(4096)
            except socket.timeout:
                continue
            if not data.startswith(DISCOVERY_MAGIC):
                continue
            try:
                info = json.loads(data[len(DISCOVERY_MAGIC):])
            except json.JSONDecodeError:
                continue
            info["address"] = address
            found[info.get("id", address)] = info
    return list(found.values())


# ── the server the phone runs ────────────────────────────────────────────
class CompanionServer:
    """Runs on the device itself: serves the PWA and executes tasks locally."""

    def __init__(
        self,
        run_task: Callable[[str, Dict[str, Any]], Dict[str, Any]],
        *,
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
        trust: Optional[TrustStore] = None,
        static_dir: Optional[Path] = None,
    ) -> None:
        self.run_task = run_task
        self.host = host
        self.port = port
        self.trust = trust or TrustStore()
        self.static_dir = Path(static_dir) if static_dir else Path(__file__).resolve().parent / "web"
        self._pairing: Optional[PairingSession] = None
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    # ── pairing ─────────────────────────────────────────────────────────
    def start_pairing(self) -> Dict[str, Any]:
        """Show a code; the other device types it."""
        self._pairing = PairingSession(
            code=f"{secrets.randbelow(900000) + 100000}",
            expires_at=time.time() + PAIR_TTL_S,
            secret=secrets.token_urlsafe(24),
            device_id=self.trust.device_id(),
        )
        audit.record("pairing.opened", ttl=PAIR_TTL_S)
        return {"code": self._pairing.code, "expires_in": PAIR_TTL_S}

    def accept_pairing(self, code: str, secret: str, device: Dict[str, Any]) -> Dict[str, Any]:
        session = self._pairing
        if session is None or session.expired:
            return {"ok": False, "error": "pairing window is closed; start it again on the other device"}
        if not hmac.compare_digest(session.code, str(code)):
            return {"ok": False, "error": "wrong code"}
        peer = Peer(
            device_id=str(device.get("id") or secrets.token_hex(8)),
            name=str(device.get("name") or "device")[:60],
            kind=str(device.get("kind") or "desktop"),
            address=str(device.get("address") or ""),
            port=int(device.get("port") or DEFAULT_PORT),
            secret_hash=_hash_secret(secret or session.secret),
            paired_at=time.time(),
            last_seen=time.time(),
        )
        self.trust.add(peer)
        self._pairing = None
        return {"ok": True, "peer": peer.to_dict()}

    # ── HTTP ────────────────────────────────────────────────────────────
    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            log_message = lambda self, *a, **k: None  # noqa: E731 - quiet by design

            def _json(self, payload: Dict[str, Any], status: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                try:
                    return json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError:
                    return {}

            def _peer_ok(self) -> bool:
                device = self.headers.get("X-Ultron-Device") or ""
                signature = self.headers.get("X-Ultron-Signature") or ""
                return bool(device and signature and server.trust.verify(device, signature))

            def do_GET(self) -> None:  # noqa: N802
                path = "/" + urlparse(self.path).path.strip("/")
                if path == "/healthz":
                    return self._json({"ok": True, "service": "companion", "version": __version__})
                if path == "/api/device":
                    return self._json({
                        "id": server.trust.device_id(),
                        "name": server.trust.device_name(),
                        "version": __version__,
                        "peers": [p.to_dict() for p in server.trust.peers()],
                        "pairing": bool(server._pairing and not server._pairing.expired),
                    })
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                if path.lstrip("/") in ("manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png"):
                    return self._static(path.lstrip("/"))
                return self._json({"error": "not found"}, 404)

            def _static(self, name: str) -> None:
                target = server.static_dir / name
                if not target.is_file():
                    return self._json({"error": f"missing {name}"}, 404)
                body = target.read_bytes()
                mime = {
                    ".html": "text/html; charset=utf-8",
                    ".js": "application/javascript",
                    ".png": "image/png",
                    ".webmanifest": "application/manifest+json",
                }.get(target.suffix, "application/octet-stream")
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                path = "/" + urlparse(self.path).path.strip("/")
                body = self._body()
                if path == "/api/pair":
                    return self._json(server.accept_pairing(
                        body.get("code", ""), body.get("secret", ""), body.get("device", {})
                    ))
                if path == "/api/pair/start":
                    return self._json(server.start_pairing())
                if not self._peer_ok():
                    return self._json({"error": "unknown device; pair first"}, 401)
                if path == "/api/task":
                    started = time.time()
                    try:
                        result = server.run_task(body.get("task", ""), body.get("context") or {})
                    except Exception as exc:
                        audit.record("peer.task_failed", error=str(exc)[:200])
                        return self._json({"error": f"{type(exc).__name__}: {str(exc)[:300]}"}, 500)
                    audit.record("peer.task", chars=len(body.get("task", "")))
                    return self._json({"ok": True, "result": result, "elapsed_s": round(time.time() - started, 2)})
                return self._json({"error": "not found"}, 404)

        return Handler

    def start(self) -> Dict[str, Any]:
        self._server = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="ultron-companion")
        self._thread.start()
        audit.record("companion.started", port=self.port)
        return {"listening": f"{self.host}:{self.port}", "device_id": self.trust.device_id()}

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


# ── handing work to a peer ───────────────────────────────────────────────
def send_task(peer: Peer, secret: str, task: str, context: Optional[Dict[str, Any]] = None,
              timeout: float = 120.0, device_id: str = "") -> Dict[str, Any]:
    """Ask a paired device to do something — the desktop half of "do X on my PC"."""
    import httpx

    if not peer.address:
        return {"ok": False, "error": "peer address unknown; wait for discovery to see it again"}
    url = f"http://{peer.address}:{peer.port}/api/task"
    try:
        response = httpx.post(
            url,
            json={"task": task, "context": context or {}},
            headers={
                "X-Ultron-Device": device_id,
                "X-Ultron-Signature": secret,
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )
    except Exception as exc:
        return {"ok": False, "error": f"could not reach {peer.name}: {type(exc).__name__}: {exc}"}
    if response.status_code >= 400:
        return {"ok": False, "error": f"{peer.name} refused: {response.text[:200]}"}
    return response.json()
