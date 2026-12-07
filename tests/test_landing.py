"""The download and the feedback form: two places a page can quietly lie.

A download section is either a file that exists and can be verified, or it is
false advertising. A feedback form is either a form somebody will read, or it is
a log nobody opens while the page says "thanks, we'll be in touch". These tests
hold both to the first version.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from ultron import landing


# ── the download manifest is a fact about disk ────────────────────────
def test_an_empty_release_directory_says_so_instead_of_offering_nothing(tmp_path):
    manifest = landing.release_manifest(tmp_path)
    assert manifest["missing"] is True
    assert manifest["releases"] == []
    assert "brak" in manifest["note"]


def test_a_real_build_is_offered_with_its_hash(tmp_path):
    (tmp_path / "Ultron-Setup.exe").write_bytes(b"MZ" + b"\0" * 5000)
    manifest = landing.release_manifest(tmp_path)
    assert manifest["missing"] is False
    release = manifest["releases"][0]
    assert release["name"] == "Ultron-Setup.exe"
    assert len(release["sha256"]) == 64


def test_a_stub_file_is_not_offered_as_a_build(tmp_path):
    """Someone commits an empty file named like an installer. Offering it costs
    a visitor a click and their trust; omitting it costs nothing."""
    (tmp_path / "Ultron-Setup.exe").write_bytes(b"x")
    manifest = landing.release_manifest(tmp_path)
    assert manifest["missing"] is True
    assert "Ultron-Setup.exe" in manifest["skipped"]


def test_only_installer_shaped_files_are_offered(tmp_path):
    (tmp_path / "notes.txt").write_bytes(b"x" * 5000)
    (tmp_path / "Ultron.zip").write_bytes(b"x" * 5000)
    manifest = landing.release_manifest(tmp_path)
    assert [r["name"] for r in manifest["releases"]] == ["Ultron.zip"]
    assert "notes.txt" in manifest["skipped"]


def test_the_hash_is_the_hash_of_the_file(tmp_path):
    import hashlib

    payload = b"real bytes" * 500
    (tmp_path / "Ultron.dmg").write_bytes(payload)
    release = landing.release_manifest(tmp_path)["releases"][0]
    assert release["sha256"] == hashlib.sha256(payload).hexdigest()


# ── the mobile section tells the truth about the APK ──────────────────
def test_no_apk_means_the_page_says_how_to_build_one():
    status = landing.mobile_status(None)
    assert status["available"] is False
    assert "android build" in status["how"]


def test_a_named_apk_that_does_not_exist_is_not_available(tmp_path):
    status = landing.mobile_status(tmp_path / "app.apk")
    assert status["available"] is False
    assert "app.apk" in status["why"]


def test_a_real_apk_reports_its_size_and_hash(tmp_path):
    apk = tmp_path / "ultron.apk"
    apk.write_bytes(b"PK" + b"\0" * 3000)
    status = landing.mobile_status(apk)
    assert status["available"] is True
    assert len(status["sha256"]) == 64


# ── feedback: stored, capped, scrubbed, rate-limited ──────────────────
def test_feedback_is_stored_and_readable(tmp_path):
    landing.submit("Okno jest za duże na 1366x768", home=tmp_path, elapsed=10)
    entries = landing.read_feedback(tmp_path)
    assert len(entries) == 1
    assert "1366x768" in entries[0]["message"]


def test_an_empty_feedback_form_is_refused(tmp_path):
    with pytest.raises(landing.FeedbackError):
        landing.submit("   ", home=tmp_path, elapsed=10)


def test_feedback_has_a_length_cap(tmp_path):
    with pytest.raises(landing.FeedbackError) as caught:
        landing.submit("x" * (landing.FEEDBACK_MAX_CHARS + 1), home=tmp_path, elapsed=10)
    assert "limit" in str(caught.value)


def test_a_form_filled_instantly_is_refused(tmp_path):
    """A person cannot read a form, decide, and type in under a second."""
    with pytest.raises(landing.FeedbackError) as caught:
        landing.submit("super", home=tmp_path, elapsed=0.2)
    assert "szybko" in str(caught.value)


def test_one_person_cannot_post_twice_in_a_minute(tmp_path):
    landing.submit("pierwsza", home=tmp_path, now=1000.0, elapsed=10)
    with pytest.raises(landing.FeedbackError) as caught:
        landing.submit("druga", home=tmp_path, now=1010.0, elapsed=10)
    assert "minut" in str(caught.value)


def test_an_email_in_feedback_is_scrubbed_before_it_hits_disk(tmp_path):
    """Not a promise of anonymity. The difference between a log that eventually
    leaks somebody's address in a screenshot and one that does not."""
    landing.submit("odpiszcie na jan.kowalski@example.com", home=tmp_path, elapsed=10)
    stored = (tmp_path / "feedback.jsonl").read_text(encoding="utf-8")
    assert "jan.kowalski@example.com" not in stored
    assert "[email]" in stored


def test_a_card_like_number_is_scrubbed_too(tmp_path):
    landing.submit("płatność 4111111111111111 nie przeszła", home=tmp_path, elapsed=10)
    assert "4111111111111111" not in (tmp_path / "feedback.jsonl").read_text(encoding="utf-8")


def test_a_corrupt_log_line_does_not_block_a_real_person(tmp_path):
    (tmp_path / "feedback.jsonl").write_text("{not json\n", encoding="utf-8")
    result = landing.submit("działa mimo śmieci", home=tmp_path, elapsed=10)
    assert result["ok"] is True


# ── over a real socket, because that is how a form is used ────────────
@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real API server on port 0, with its home pointed at tmp_path."""
    from ultron import paths

    monkeypatch.setattr(paths, "ultron_home", lambda: tmp_path)
    from ultron.api import UltronService, make_server

    service = UltronService()
    httpd = make_server("127.0.0.1", 0, service, None)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", service, tmp_path
    httpd.shutdown()
    httpd.server_close()


def post(url, payload, token=None):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("X-Ultron-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_the_release_endpoint_is_public_because_the_question_is_public(server):
    """A visitor asking 'is there a build?' has no token and needs none."""
    base, _, home = server
    (home / "releases").mkdir()
    (home / "releases" / "Ultron-Setup.exe").write_bytes(b"MZ" + b"\0" * 5000)
    status, payload = get(base + "/api/release")
    assert status == 200
    assert payload["missing"] is False
    assert payload["releases"][0]["name"] == "Ultron-Setup.exe"


def test_the_release_endpoint_admits_there_is_no_build(server):
    base, _, _ = server
    status, payload = get(base + "/api/release")
    assert status == 200
    assert payload["missing"] is True


def test_feedback_is_accepted_without_a_token(server):
    base, _, home = server
    status, payload = post(base + "/api/feedback", {"message": "brakuje ciemnego motywu", "elapsed": 12})
    assert status == 201
    assert payload["ok"] is True
    assert "ciemnego" in (home / "feedback.jsonl").read_text(encoding="utf-8")


def test_a_bot_speed_submission_is_refused_with_a_reason(server):
    base, _, _ = server
    status, payload = post(base + "/api/feedback", {"message": "kup teraz", "elapsed": 0.1})
    assert status == 422
    assert payload["error"]


def test_the_feedback_list_is_not_public(server):
    """Reading what other people wrote needs the token; leaving a note does not.

    A request from localhost is authorised without a token — that is the whole
    trust model of `ultron serve`, and it is why this test exercises the rule
    rather than the socket: the socket would report 200 for the wrong reason.
    """
    from ultron import api as api_module

    base, service, _ = server
    handler = type("Probe", (), {
        "_peer_is_local": lambda self: False,
        "headers": {},
        "path": "/api/feedback",
        "service": service,
    })()
    handler_class = next(
        value for name, value in vars(api_module).items()
        if name.endswith("Handler") and hasattr(value, "_authorised"))
    assert handler_class._authorised(handler) is False

    handler.headers = {"X-Ultron-Token": service.token}
    assert handler_class._authorised(handler) is True


def test_the_feedback_list_is_readable_with_the_token(server):
    base, service, _ = server
    post(base + "/api/feedback", {"message": "pierwsza opinia", "elapsed": 10})
    request = urllib.request.Request(base + "/api/feedback")
    request.add_header("X-Ultron-Token", service.token)
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.loads(response.read())
    assert payload["entries"][0]["message"].startswith("pierwsza")
