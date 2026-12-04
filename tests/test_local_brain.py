"""Discovery of a local model, tested without one being installed.

The point of these tests is the judgement, not the HTTP: which model to pick,
how to tell "nothing installed" from "installed but empty", and that discovery
never stops the app from starting.
"""

from __future__ import annotations

import types


from ultron import local_brain


def _fake_client(status: int, payload: dict):
    class FakeResponse:
        status_code = status

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            return FakeResponse()

    return FakeClient


def test_preference_beats_size_when_the_model_is_known():
    # 14b coder is preferred over an equally capable generic 14b.
    models = ["qwen2.5:14b", "qwen2.5-coder:14b", "llama3.2:1b"]
    assert local_brain.choose_model(models) == "qwen2.5-coder:14b"


def test_a_bare_pull_is_matched_despite_the_latest_suffix():
    """Ollama reports 'qwen2.5:7b:latest'-style tags for some pulls."""
    assert local_brain.choose_model(["qwen2.5:latest", "tiny:1b"]) == "qwen2.5:latest"


def test_an_unknown_model_still_gets_a_sensible_choice():
    assert local_brain.choose_model(["mystery-70b", "mystery-3b"]) == "mystery-70b"
    assert local_brain.choose_model([]) is None


def test_discovery_reports_ready_and_picks_the_model(monkeypatch):
    payload = {"data": [{"id": "llama3.2:1b"}, {"id": "qwen2.5:7b"}]}
    monkeypatch.setattr("httpx.Client", _fake_client(200, payload))

    status = local_brain.status()

    assert status["verdict"] == "ready"
    assert status["chosen"]["models"] == ["llama3.2:1b", "qwen2.5:7b"]
    assert status["chosen"]["best"] == "qwen2.5:7b"
    assert status["advice"] == ""


def test_installed_but_empty_says_pull_a_model(monkeypatch):
    monkeypatch.setattr("httpx.Client", _fake_client(200, {"data": []}))

    status = local_brain.status()

    assert status["verdict"] == "empty"
    assert "ollama pull" in status["advice"]


def test_nothing_installed_says_how_to_install(monkeypatch):
    class Refusing:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            raise ConnectionRefusedError("nobody is listening")

    monkeypatch.setattr("httpx.Client", Refusing)

    status = local_brain.status()

    assert status["verdict"] == "absent"
    assert "ollama.com" in status["advice"]
    assert all(r["reachable"] is False for r in status["runtimes"])


def test_apply_to_settings_points_at_what_it_found(monkeypatch):
    payload = {"data": [{"id": "qwen2.5:7b"}]}
    monkeypatch.setattr("httpx.Client", _fake_client(200, payload))

    settings = types.SimpleNamespace(
        ollama_base_url="http://127.0.0.1:11434/v1",
        ollama_model="qwen2.5-coder:14b",
        ollama_enabled=False,
    )

    assert local_brain.apply_to_settings(settings) is True
    assert settings.ollama_enabled is True
    assert settings.ollama_model == "qwen2.5:7b"
    assert settings.ollama_runtime == "ollama"


def test_apply_to_settings_is_a_no_op_without_a_runtime(monkeypatch):
    monkeypatch.setattr("httpx.Client", _fake_client(500, {}))
    settings = types.SimpleNamespace(ollama_base_url="x", ollama_model="y", ollama_enabled=False)

    assert local_brain.apply_to_settings(settings) is False
    assert settings.ollama_enabled is False


def test_the_llm_client_starts_even_when_discovery_explodes(monkeypatch):
    """A broken probe must not take the whole app down with it."""
    from ultron.config import Settings
    from ultron.llm import LLMClient

    monkeypatch.setattr(local_brain, "apply_to_settings", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))

    client = LLMClient(Settings())
    client.close()  # reaching here at all is the assertion
