"""Pairing and peer tasks: the security-relevant part of the phone story."""

from __future__ import annotations

import json

import pytest

from ultron import companion
from ultron.companion import CompanionServer, Peer, TrustStore


@pytest.fixture()
def trust(tmp_path):
    return TrustStore(tmp_path / "peers.json")


def test_device_id_is_created_once_and_kept(trust):
    first = trust.device_id()
    assert first and trust.device_id() == first


def test_secret_is_never_written_in_the_clear(trust):
    peer = Peer(
        device_id="d1", name="Pixel", kind="phone", address="10.0.0.5", port=8770,
        secret_hash=companion._hash_secret("hunter2"), paired_at=0.0,
    )
    trust.add(peer)
    raw = trust.path.read_text()
    assert "hunter2" not in raw
    assert peer.secret_hash in raw


def test_peer_payload_omits_the_hash(trust):
    trust.add(Peer(device_id="d1", name="Pixel", kind="phone", address="", port=1,
                   secret_hash="hash", paired_at=0.0))
    assert "secret_hash" not in trust.peers()[0].to_dict()


def test_pairing_needs_the_right_code(trust):
    server = CompanionServer(lambda task, ctx: {"ok": True}, trust=trust)
    session = server.start_pairing()
    wrong = server.accept_pairing("000000" if session["code"] != "000000" else "111111", "s", {"id": "x"})
    assert wrong["ok"] is False
    right = server.accept_pairing(session["code"], "s", {"id": "d1", "name": "Pixel", "kind": "phone"})
    assert right["ok"] is True


def test_a_session_cannot_be_replayed(trust):
    server = CompanionServer(lambda task, ctx: {"ok": True}, trust=trust)
    session = server.start_pairing()
    server.accept_pairing(session["code"], "s", {"id": "d1"})
    again = server.accept_pairing(session["code"], "s", {"id": "d2"})
    assert again["ok"] is False, "the window must close after a successful pair"


def test_expired_session_is_refused(trust):
    server = CompanionServer(lambda task, ctx: {"ok": True}, trust=trust)
    session = server.start_pairing()
    server._pairing.expires_at = 0.0        # as if two minutes had passed
    assert server.accept_pairing(session["code"], "s", {"id": "d1"})["ok"] is False


def test_revoke_removes_trust(trust):
    trust.add(Peer(device_id="d1", name="Pixel", kind="phone", address="", port=1,
                   secret_hash=companion._hash_secret("s"), paired_at=0.0))
    assert trust.verify("d1", "s")
    assert trust.remove("d1") is True
    assert trust.verify("d1", "s") is False
    assert trust.remove("d1") is False


def test_server_executes_for_a_paired_device_only(trust, tmp_path):
    import httpx

    server = CompanionServer(lambda task, ctx: {"did": task}, port=0, trust=trust)
    server._server = companion.ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler())
    import threading

    thread = threading.Thread(target=server._server.serve_forever, daemon=True)
    thread.start()
    port = server._server.server_address[1]
    try:
        session = server.start_pairing()
        server.accept_pairing(session["code"], "sec", {"id": "d1", "name": "Pixel"})
        base = f"http://127.0.0.1:{port}"
        ok = httpx.post(f"{base}/api/task", json={"task": "open spotify"},
                        headers={"X-Ultron-Device": "d1", "X-Ultron-Signature": "sec"}, timeout=5)
        assert ok.status_code == 200 and ok.json()["result"]["did"] == "open spotify"

        bad = httpx.post(f"{base}/api/task", json={"task": "rm -rf /"},
                         headers={"X-Ultron-Device": "d1", "X-Ultron-Signature": "wrong"}, timeout=5)
        assert bad.status_code == 401

        stranger = httpx.post(f"{base}/api/task", json={"task": "x"},
                              headers={"X-Ultron-Device": "ghost", "X-Ultron-Signature": "x"}, timeout=5)
        assert stranger.status_code == 401

        health = httpx.get(f"{base}/healthz", timeout=5).json()
        assert health["service"] == "companion"
    finally:
        server.stop()


def test_device_endpoint_lists_peers_without_secrets(trust):
    import httpx
    import threading

    trust.add(Peer(device_id="d1", name="Pixel", kind="phone", address="", port=1,
                   secret_hash="hash", paired_at=0.0))
    server = CompanionServer(lambda task, ctx: {}, port=0, trust=trust)
    server._server = companion.ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler())
    threading.Thread(target=server._server.serve_forever, daemon=True).start()
    port = server._server.server_address[1]
    try:
        payload = httpx.get(f"http://127.0.0.1:{port}/api/device", timeout=5).json()
        assert payload["peers"][0]["name"] == "Pixel"
        assert "secret_hash" not in json.dumps(payload)
    finally:
        server.stop()
