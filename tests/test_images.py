"""Image generation: a real file, or a sentence saying why not.

The feature exists because it was the one honest gap in the comparison with
Brahma. The tests below are mostly about the failure paths, because that is
where a generator stops being useful: a path returned for a file that does not
exist is worse than an error, and a placeholder made of noise is worse than
both.
"""

from __future__ import annotations

import base64

import httpx

from ultron import images

# A 1x1 PNG. Real bytes, so `_sniff_extension` has something to read.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _Settings:
    def __init__(self, openai="", gemini=""):
        self.openai_api_key = openai
        self.gemini_api_key = gemini
        self.openai_base_url = "https://api.openai.com/v1"
        self.gemini_base_url = "https://generativelanguage.googleapis.com/v1beta"


def _client(responses):
    """An httpx.Client stand-in that answers from a queue and records requests."""
    sent = []

    class _Stub:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kwargs):
            sent.append(("POST", url, kwargs))
            return responses.pop(0)

        def get(self, url, **kwargs):
            sent.append(("GET", url, kwargs))
            return responses.pop(0)

        def close(self):
            pass

    return _Stub, sent


def _json_response(payload, status=200):
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "https://x"))


# ── choosing a provider ──────────────────────────────────────────────────
def test_with_no_key_and_no_server_it_says_how_to_fix_it(monkeypatch):
    """The most common state: nothing configured. Name both ways out."""
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)
    result = images.generate("kot", settings=_Settings())

    assert result.ok is False
    assert result.path is None
    assert "OPENAI_API_KEY" in result.error
    assert "GEMINI_API_KEY" in result.error
    assert "ULTRON_IMAGE_BASE_URL" in result.error


def test_providers_are_listed_in_the_order_they_would_run(monkeypatch):
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)
    assert images.available_providers(_Settings()) == []
    assert images.available_providers(_Settings(openai="k")) == ["openai"]
    assert images.available_providers(_Settings(gemini="k")) == ["gemini"]
    assert images.available_providers(_Settings(openai="k", gemini="k")) == ["openai", "gemini"]
    monkeypatch.setenv("ULTRON_IMAGE_BASE_URL", "http://127.0.0.1:7860/v1")
    assert images.available_providers(_Settings(openai="k")) == ["openai", "local"]


def test_the_prompt_says_whether_drawing_is_possible(monkeypatch):
    """Silence in the prompt is how a model ends up promising pictures.

    The agent reads this line before answering, so "can you draw?" gets an
    answer about *this* machine rather than a description of what a picture
    generator in general might do.
    """
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)
    unavailable = images.describe_for_prompt(_Settings())
    assert "unavailable" in unavailable
    assert "say so" in unavailable

    available = images.describe_for_prompt(_Settings(openai="k"))
    assert "available via openai" in available


# ── the OpenAI path ──────────────────────────────────────────────────────
def test_openai_base64_response_is_written_to_disk(tmp_path, monkeypatch):
    stub, sent = _client([_json_response({"data": [{"b64_json": base64.b64encode(PNG).decode()}]})])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    target = tmp_path / "out.png"
    result = images.generate("kot astronom", settings=_Settings(openai="sk-test"), path=str(target))

    assert result.ok is True
    assert result.path == target
    assert result.provider == "openai"
    assert target.read_bytes() == PNG
    # The prompt reached the provider, unaltered.
    assert sent[0][2]["json"]["prompt"] == "kot astronom"


def test_openai_url_response_is_fetched(tmp_path, monkeypatch):
    """`dall-e-3` may answer with a URL instead of bytes; both are supported."""
    stub, sent = _client([
        _json_response({"data": [{"url": "https://cdn.example/x.png"}]}),
        httpx.Response(200, content=PNG, request=httpx.Request("GET", "https://cdn.example/x.png")),
    ])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("pies", settings=_Settings(openai="sk-test"), path=str(tmp_path / "d.png"))
    assert result.ok is True
    assert result.path.read_bytes() == PNG
    assert sent[1][0] == "GET"


def test_an_api_error_names_the_provider_and_the_reason(tmp_path, monkeypatch):
    stub, _ = _client([_json_response({"error": {"message": "content policy violation"}}, status=400)])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("niedozwolone", settings=_Settings(openai="sk-test"), path=str(tmp_path / "x.png"))

    assert result.ok is False
    assert "openai" in result.error
    assert "content policy violation" in result.error
    assert not (tmp_path / "x.png").exists(), "a failed generation must not leave a file"


def test_one_broken_provider_does_not_block_the_next(tmp_path, monkeypatch):
    """An OpenAI outage must not make a working Gemini key useless."""
    stub, sent = _client([
        _json_response({"error": {"message": "quota"}}, status=429),
        # Gemini's own shape: the image arrives as an inlineData part, not as
        # `data[0].b64_json`. Answering one provider's request with another's
        # response body tests the stub, not the fallback.
        _json_response(
            {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(PNG).decode()}}]}}]}
        ),
    ])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("kot", settings=_Settings(openai="a", gemini="b"), path=str(tmp_path / "y.png"))

    assert result.ok is True
    assert result.provider == "gemini"
    assert len(sent) == 2


def test_when_every_provider_fails_every_reason_is_kept(tmp_path, monkeypatch):
    """"Generation failed" without a reason is a support ticket."""
    stub, _ = _client([
        _json_response({"error": {"message": "bad key"}}, status=401),
        _json_response({"error": {"message": "quota"}}, status=429),
    ])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("kot", settings=_Settings(openai="a", gemini="b"), path=str(tmp_path / "z.png"))

    assert result.ok is False
    assert "bad key" in result.error and "quota" in result.error


# ── file handling ────────────────────────────────────────────────────────
def test_the_extension_follows_the_bytes_not_the_request(tmp_path, monkeypatch):
    """A PNG saved as .jpg opens in a viewer and fails in every tool after it."""
    stub, _ = _client([_json_response({"data": [{"b64_json": base64.b64encode(PNG).decode()}]})])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("kot", settings=_Settings(openai="k"), path=str(tmp_path / "wrong.jpg"))

    assert result.ok is True
    assert result.path.suffix == ".png"


def test_the_default_path_describes_the_picture(tmp_path, monkeypatch):
    """An artifacts folder full of `image-1.png` is a folder nobody can search."""
    from ultron import paths

    monkeypatch.setattr(paths, "artifacts_dir", lambda: tmp_path)
    stub, _ = _client([_json_response({"data": [{"b64_json": base64.b64encode(PNG).decode()}]})])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("Kot Astronom na Księżycu", settings=_Settings(openai="k"))

    assert result.ok is True
    assert "kot-astronom" in result.path.name


def test_an_empty_prompt_never_calls_a_provider(tmp_path, monkeypatch):
    stub, sent = _client([])
    monkeypatch.setattr(images.httpx, "Client", stub)

    result = images.generate("   ", settings=_Settings(openai="k"))
    assert result.ok is False
    assert sent == [], "an empty prompt should not be billed"


def test_zero_bytes_is_a_failure_not_a_file(tmp_path, monkeypatch):
    stub, _ = _client([_json_response({"data": [{"b64_json": ""}]})])
    monkeypatch.setattr(images.httpx, "Client", stub)
    monkeypatch.delenv("ULTRON_IMAGE_BASE_URL", raising=False)

    result = images.generate("kot", settings=_Settings(openai="k"), path=str(tmp_path / "empty.png"))
    assert result.ok is False
    assert not (tmp_path / "empty.png").exists()


# ── wiring into the agent ────────────────────────────────────────────────
def test_the_agent_declares_the_tool_and_calls_it(monkeypatch, tmp_path):
    """A capability nobody can reach is not a capability.

    The declaration is what makes the model able to ask; the dispatch branch is
    what makes the answer real. Both are checked, because a tool listed in
    `CORE_TOOLS` but not in `_build_tools` looks present and is not.
    """
    from tests.test_agent import BaseLLM
    from ultron.agent import Agent
    from ultron.config import Settings
    from ultron.memory import Memory
    from ultron.selfheal.healer import Healer
    from ultron.selfheal.patcher import PatchEngine
    from ultron.skills.registry import SkillRegistry

    assert "ultron_draw" in Agent.CORE_TOOLS

    skills = tmp_path / "skills"
    skills.mkdir()
    memory = Memory()
    llm = BaseLLM(["ok"])
    agent = Agent(
        Settings(openai_api_key="fake"),
        llm,
        SkillRegistry([skills]),
        memory,
        forge=None,
        healer=Healer(
            llm,
            engine=PatchEngine(root=tmp_path / "r", history_path=tmp_path / "h.json", backups_dir=tmp_path / "b"),
            memory=memory,
        ),
    )
    declared = {t["function"]["name"] for t in agent._build_tools()}
    assert "ultron_draw" in declared, "the model cannot call a tool it is not told about"

    # And calling it reaches the module rather than falling through to "unknown".
    called = {}

    def fake_generate(prompt, **kwargs):
        called["prompt"] = prompt
        return images.ImageResult(True, tmp_path / "x.png", prompt, provider="openai")

    monkeypatch.setattr(images, "generate", fake_generate)
    result = agent._dispatch("ultron_draw", {"prompt": "kot"}, lambda *a, **k: None)

    assert called["prompt"] == "kot"
    assert result["ok"] is True
    assert result["path"].endswith("x.png")
