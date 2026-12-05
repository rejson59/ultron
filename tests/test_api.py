"""API tests: authentication is the security boundary, so it gets real tests.

A stub service replaces the LLM-backed one so nothing here needs a model.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from ultron import api


class StubService:
    token = "secret-token"

    def __init__(self):
        self.calls = []

    def status(self):
        return {"version": "test", "skills": [], "providers": [], "patches": 0, "memory": {}, "mcp": []}

    def chat(self, message):
        self.calls.append(message)
        return {"text": f"echo:{message}", "events": [], "elapsed_s": 0.0}

    def stream(self, message, send):
        send(json.dumps({"type": "start"}))
        send(json.dumps({"type": "done", "text": message}))

    def close(self):
        pass


@pytest.fixture()
def server(tmp_path):
    service = StubService()
    httpd = api.make_server("127.0.0.1", 0, service, static_dir=None)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield service, port
    httpd.shutdown()
    httpd.server_close()


def _request(port: int, path: str, *, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_health_is_public(server):
    _, port = server
    status, payload = _request(port, "/healthz")
    assert status == 200 and payload["ok"] is True


def test_local_peer_needs_no_token(server):
    _, port = server
    status, _ = _request(port, "/api/status")
    assert status == 200


def test_status_shape(server):
    _, port = server
    _, payload = _request(port, "/api/status")
    assert payload["version"] == "test"


def test_chat_roundtrip(server):
    service, port = server
    status, payload = _request(port, "/api/chat", method="POST", body={"message": "hej"})
    assert status == 200 and payload["text"] == "echo:hej"
    assert service.calls == ["hej"]


def test_chat_requires_message(server):
    _, port = server
    status, payload = _request(port, "/api/chat", method="POST", body={})
    assert status == 400 and "message" in payload["error"]


def test_bad_json_is_a_client_error(server):
    _, port = server
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", data=b"{not json", method="POST")
    req.add_header("Content-Type", "application/json")
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(req, timeout=5)
    assert info.value.code == 400


def test_unknown_route_is_404(server):
    _, port = server
    status, _ = _request(port, "/api/does-not-exist")
    assert status == 404


def test_non_local_peer_is_rejected_without_token():
    """The auth predicate itself, independent of the socket address."""

    class FakeHandler(api._Handler):
        service = StubService()

        def __init__(self, token: str):
            self.headers = {"Authorization": f"Bearer {token}"} if token else {}
            self.path = "/api/status"
            self.client_address = ("192.168.1.50", 5555)  # a phone on the LAN

    assert FakeHandler("secret-token")._authorised() is True
    assert FakeHandler("wrong")._authorised() is False
    assert FakeHandler("")._authorised() is False


def test_token_can_arrive_as_query_param_for_websockets():
    class FakeHandler(api._Handler):
        service = StubService()

        def __init__(self):
            self.headers = {}
            self.path = "/ws?token=secret-token"
            self.client_address = ("192.168.1.50", 5555)

    assert FakeHandler()._authorised() is True


def test_token_file_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    first = api.load_or_create_token()
    second = api.load_or_create_token()
    assert first == second and len(first) > 20
    assert (tmp_path / "api_token").read_text().strip() == first
    # POSIX mode bits do not exist on Windows, where chmod only toggles the
    # read-only flag — asserting 0600 there would fail for the wrong reason.
    if os.name == "posix":
        mode = oct((tmp_path / "api_token").stat().st_mode)[-3:]
        assert mode == "600"


def test_a_stored_routine_reaches_the_status_endpoint_with_its_scheduler(monkeypatch, tmp_path):
    """The status endpoint used to report `due` routines that nothing ran.

    A promise listed is not a promise kept; this checks the object that keeps it
    is actually attached to the service.
    """
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    from ultron.api import UltronService

    service = UltronService()
    status = service.status()
    assert "routines" in status
    assert status["routines"]["running"] is False
    assert "recent" in status["routines"]


def test_the_scheduler_refuses_to_run_when_presence_is_unknown(monkeypatch, tmp_path):
    """Wired to sensorium: an unknown presence is not a licence to run an agent turn."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    import ultron.sensorium as sensorium

    monkeypatch.setattr(sensorium, "presence", lambda: sensorium.Presence(active=None))
    from ultron.api import UltronService

    service = UltronService()
    if service.scheduler is not None:
        assert service.scheduler.tick() == []
