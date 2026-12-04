"""LLM layer: JSON extraction, fallback, and prompt assembly."""

from __future__ import annotations


import pytest

from ultron.llm import LLMClient, LLMError, extract_json
from ultron.config import Settings


class TestExtractJson:
    def test_plain_object(self):
        assert extract_json('{"a": 1}') == {"a": 1}

    def test_fenced_json(self):
        assert extract_json('```json\n{"a": 2}\n```') == {"a": 2}

    def test_json_with_prose_around(self):
        text = 'Sure! Here is the result:\n{"name": "skill", "code": "x"}\nHope it helps.'
        assert extract_json(text)["name"] == "skill"

    def test_array(self):
        assert extract_json('[{"a": 1}]') == [{"a": 1}]

    def test_nested_braces_in_strings(self):
        text = '{"code": "def f(): return {1: 2}"}'
        assert extract_json(text)["code"] == "def f(): return {1: 2}"

    def test_raises_on_garbage(self):
        with pytest.raises(ValueError):
            extract_json("no json here at all")


class TestClient:
    def test_no_provider_raises_clear_error(self, monkeypatch, tmp_path):
        for key in ("ULTRON_OPENAI_API_KEY", "ULTRON_OPENROUTER_API_KEY", "ULTRON_GEMINI_API_KEY", "ULTRON_ANTHROPIC_API_KEY"):
            monkeypatch.delenv(key, raising=False)
        # Never chdir to a hard-coded POSIX path: /tmp does not exist on Windows.
        monkeypatch.chdir(tmp_path)
        settings = Settings(openai_api_key="", openrouter_api_key="", gemini_api_key="", anthropic_api_key="")
        settings.provider_order = ["openai"]
        client = LLMClient(settings)
        with pytest.raises(LLMError, match="No LLM provider configured"):
            client.chat([{"role": "user", "content": "hi"}])
        client.close()

    def test_falls_back_to_second_provider(self, monkeypatch):
        settings = Settings(openai_api_key="a", openai_model="x", ollama_enabled=True, ollama_model="y")
        settings.provider_order = ["openai", "ollama"]
        client = LLMClient(settings)
        calls = []

        def boom(messages, temperature, max_tokens):
            calls.append("openai")
            raise LLMError("openai down")

        def ok(messages, temperature, max_tokens):
            calls.append("ollama")
            return "from local"

        monkeypatch.setattr(client._providers[0], "chat", boom)
        monkeypatch.setattr(client._providers[1], "chat", ok)
        result = client.chat([{"role": "user", "content": "hi"}])
        assert result.text == "from local"
        assert result.provider == "ollama"
        assert calls == ["openai", "ollama"]
        client.close()
