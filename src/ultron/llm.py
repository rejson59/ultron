"""Multi-provider LLM layer.

One interface (:class:`LLMClient`) over OpenAI-compatible endpoints (OpenAI,
OpenRouter, Groq, vLLM, Ollama, LM Studio), Google Gemini's native API and
Anthropic's Messages API. Providers are tried in order; on transport/HTTP
failure Ultron falls through to the next one.

The layer is deliberately dumb about prompts: it accepts a list of messages
and returns text. Everything above it (Forge, Healer, Agent) stays portable.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from .config import Settings

logger = logging.getLogger("ultron.llm")

Message = Dict[str, Any]


class LLMError(RuntimeError):
    """Raised when every configured provider failed."""


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    latency_ms: int
    raw: Optional[Dict[str, Any]] = None


def extract_json(text: str) -> Any:
    """Extract the first JSON object/array from model output.

    Models wrap JSON in fences, prepend prose or append notes. This parser
    tries direct decoding, then a raw decode from the first bracket, then a
    balanced-bracket scan. Raises ``ValueError`` if nothing decodes.
    """
    clean = (text or "").strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```(?:json)?\s*\n?", "", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\n?```\s*$", "", clean).strip()

    try:
        return json.loads(clean)
    except Exception:
        pass

    for opener, closer in (("{", "}"), ("[", "]")):
        start = clean.find(opener)
        if start != -1:
            try:
                obj, _ = json.JSONDecoder().raw_decode(clean[start:])
                return obj
            except Exception:
                pass
            depth = 0
            in_str = False
            escape = False
            for idx in range(start, len(clean)):
                ch = clean[idx]
                if in_str:
                    if escape:
                        escape = False
                    elif ch == "\\":
                        escape = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(clean[start : idx + 1])
                        except Exception:
                            break
    raise ValueError("No decodable JSON found in model output.")


class _Provider:
    name = "base"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = httpx.Client(timeout=settings.request_timeout_s)

    def vision(self, prompt: str, image_data_url: str, max_tokens: int = 900) -> str:
        """One image + one question. Overridden by providers that can see."""
        raise NotImplementedError(f"{self.name} does not accept images")

    def chat(self, messages: List[Message], temperature: float, max_tokens: int) -> str:  # pragma: no cover
        raise NotImplementedError

    def close(self) -> None:
        self._client.close()


class _OpenAICompatible(_Provider):
    def __init__(self, settings: Settings, name: str, base_url: str, api_key: str, model: str, extra_headers: Optional[Dict[str, str]] = None):
        super().__init__(settings)
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.extra_headers = extra_headers or {}

    def chat(self, messages: List[Message], temperature: float, max_tokens: int) -> str:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = self._client.post(
            f"{self.base_url}/chat/completions",
            headers=headers,
            json={"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
        )
        if resp.status_code >= 400:
            raise LLMError(f"{self.name} HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise LLMError(f"{self.name} returned an unexpected shape: {exc}") from exc

    def vision(self, prompt: str, image_data_url: str, max_tokens: int = 900) -> str:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = self._client.post(
            f"{self.base_url}/chat/completions",
            headers=headers,
            json={
                "model": self.model,
                "max_tokens": max_tokens,
                "temperature": 0.2,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": image_data_url}},
                        ],
                    }
                ],
            },
        )
        if resp.status_code >= 400:
            raise LLMError(f"{self.name} vision HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise LLMError(f"{self.name} vision returned an unexpected shape: {exc}") from exc

    def chat_stream(self, messages: List[Message], temperature: float, max_tokens: int):
        """Yield content deltas (SSE). Falls back to one chunk if unsupported."""
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with self._client.stream(
            "POST",
            f"{self.base_url}/chat/completions",
            headers=headers,
            json={
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": True,
            },
        ) as resp:
            if resp.status_code >= 400:
                body = resp.read().decode("utf-8", "replace")
                raise LLMError(f"{self.name} HTTP {resp.status_code}: {body[:300]}")
            saw_any = False
            for line in resp.iter_lines():
                if not line:
                    continue
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                try:
                    delta = chunk["choices"][0].get("delta", {}).get("content")
                except (KeyError, IndexError):
                    continue
                if delta:
                    saw_any = True
                    yield delta
            if not saw_any:
                raise LLMError(f"{self.name} stream produced no content")


class _Gemini(_Provider):
    name = "gemini"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.base_url = settings.gemini_base_url.rstrip("/")
        self.api_key = settings.gemini_api_key
        self.model = settings.gemini_model

    def chat(self, messages: List[Message], temperature: float, max_tokens: int) -> str:
        system_parts, contents = [], []
        for m in messages:
            if m["role"] == "system":
                system_parts.append(m["content"])
            else:
                contents.append({"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]})
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        resp = self._client.post(
            f"{self.base_url}/models/{self.model}:generateContent",
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMError(f"gemini HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"gemini returned an unexpected shape: {exc}") from exc

    def vision(self, prompt: str, image_data_url: str, max_tokens: int = 900) -> str:
        header, _, payload = image_data_url.partition(",")
        mime = header.split(";")[0].split(":")[1] if ":" in header else "image/jpeg"
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime, "data": payload}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens},
        }
        resp = self._client.post(
            f"{self.base_url}/models/{self.model}:generateContent",
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json=body,
        )
        if resp.status_code >= 400:
            raise LLMError(f"gemini vision HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"gemini vision returned an unexpected shape: {exc}") from exc


class _Anthropic(_Provider):
    name = "anthropic"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.base_url = settings.anthropic_base_url.rstrip("/")
        self.api_key = settings.anthropic_api_key
        self.model = settings.anthropic_model

    def chat(self, messages: List[Message], temperature: float, max_tokens: int) -> str:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": convo,
        }
        if system:
            payload["system"] = system
        resp = self._client.post(
            f"{self.base_url}/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMError(f"anthropic HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return "".join(block.get("text", "") for block in data["content"])
        except (KeyError, TypeError) as exc:
            raise LLMError(f"anthropic returned an unexpected shape: {exc}") from exc

    def vision(self, prompt: str, image_data_url: str, max_tokens: int = 900) -> str:
        header, _, payload = image_data_url.partition(",")
        mime = header.split(";")[0].split(":")[1] if ":" in header else "image/jpeg"
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime, "data": payload}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        resp = self._client.post(
            f"{self.base_url}/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            json=body,
        )
        if resp.status_code >= 400:
            raise LLMError(f"anthropic vision HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        try:
            return "".join(block.get("text", "") for block in data["content"])
        except (KeyError, TypeError) as exc:
            raise LLMError(f"anthropic vision returned an unexpected shape: {exc}") from exc


class LLMClient:
    """Ordered, fallback-capable chat client."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._providers = self._build_providers(settings)

    @staticmethod
    def _build_providers(settings: Settings) -> List[_Provider]:
        # Look for a local model before deciding anything. A user who installed
        # Ollama should not have to edit a file to be understood; if nothing is
        # running this costs two seconds on a connection that is refused
        # immediately, and changes nothing.
        try:
            from . import local_brain

            local_brain.apply_to_settings(settings)
        except Exception as exc:  # discovery must never prevent start-up
            logger.debug("local model discovery skipped: %s", exc)

        builders = {
            "openai": lambda: _OpenAICompatible(settings, "openai", settings.openai_base_url, settings.openai_api_key, settings.openai_model),
            "openrouter": lambda: _OpenAICompatible(
                settings, "openrouter", settings.openrouter_base_url, settings.openrouter_api_key, settings.openrouter_model,
                extra_headers={"HTTP-Referer": "https://github.com/ultron", "X-Title": "Ultron"},
            ),
            "gemini": lambda: _Gemini(settings),
            "anthropic": lambda: _Anthropic(settings),
            "ollama": lambda: _OpenAICompatible(settings, "ollama", settings.ollama_base_url, "", settings.ollama_model),
        }
        providers: List[_Provider] = []
        for name in settings.provider_order:
            if name not in builders:
                logger.warning("Unknown provider %r in ULTRON_PROVIDER_ORDER", name)
                continue
            if name == "ollama" and not settings.ollama_enabled:
                continue
            if name in ("openai", "openrouter", "gemini", "anthropic") and not getattr(settings, f"{name}_api_key"):
                continue
            try:
                providers.append(builders[name]())
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Provider %s failed to initialise: %s", name, exc)
        if not providers:
            logger.warning("No LLM provider is configured. Set a key in .env — Ultron will report errors per call.")
        return providers

    def chat(
        self,
        messages: List[Message],
        *,
        temperature: float = 0.2,
        max_tokens: int = 8192,
        json_mode: bool = False,
    ) -> LLMResult:
        """Send a chat completion, falling through providers on failure."""
        if json_mode:
            messages = [{"role": "system", "content": "Return ONLY valid JSON. No prose, no markdown fences."}, *messages]
        if not self._providers:
            raise LLMError(
                "No LLM provider configured. Add a key to .env (see .env.example) and restart."
            )

        errors: List[str] = []
        for provider in self._providers:
            for attempt in range(self.settings.max_retries + 1):
                started = time.monotonic()
                try:
                    text = provider.chat(messages, temperature, max_tokens)
                    latency = int((time.monotonic() - started) * 1000)
                    logger.info("llm ok provider=%s model=%s latency_ms=%d", provider.name, getattr(provider, "model", "?"), latency)
                    return LLMResult(text=text, provider=provider.name, model=getattr(provider, "model", "?"), latency_ms=latency)
                except (httpx.HTTPError, LLMError) as exc:
                    errors.append(f"{provider.name}: {exc}")
                    retryable = ("429" in str(exc) or " 5" in str(exc)) and not isinstance(exc, httpx.ConnectError)
                    if attempt < self.settings.max_retries and retryable:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    break
        raise LLMError("All providers failed:\n  " + "\n  ".join(errors))

    def chat_stream(self, messages: List[Message], *, temperature: float = 0.3, max_tokens: int = 4096):
        """Yield text deltas from the first provider that streams successfully.

        If the first provider fails before emitting anything, later providers
        are tried. Once a delta has been emitted we cannot switch providers
        without duplicating text, so a mid-stream failure ends the stream.
        """
        if not self._providers:
            raise LLMError("No LLM provider configured. Add a key to .env and restart.")
        errors: list[str] = []
        for provider in self._providers:
            streamer = getattr(provider, "chat_stream", None)
            if streamer is None:
                continue
            emitted = False
            try:
                for delta in streamer(messages, temperature, max_tokens):
                    emitted = True
                    yield delta
                if emitted:
                    return
            except (httpx.HTTPError, LLMError) as exc:
                errors.append(f"{provider.name}: {exc}")
                if emitted:
                    raise LLMError(f"stream broke after output started: {exc}") from exc
                continue
        raise LLMError("No provider could stream a reply:\n  " + "\n  ".join(errors))

    def vision(self, prompt: str, image_data_url: str, max_tokens: int = 900) -> str:
        """Ask the first provider that can actually see.

        Providers without image support raise NotImplementedError, which is not a
        network error, so it is not retried — the next provider is simply tried.
        Every caller wants this behaviour, and the absence of it made the see
        endpoint fail with AttributeError instead of a useful sentence.
        """
        if not self._providers:
            raise LLMError(
                "No LLM provider configured. Add a key to .env (see .env.example) and restart."
            )
        errors: List[str] = []
        for provider in self._providers:
            try:
                text = provider.vision(prompt, image_data_url, max_tokens)
                logger.info("llm vision ok provider=%s model=%s", provider.name, getattr(provider, "model", "?"))
                return text
            except NotImplementedError:
                errors.append(f"{provider.name}: no image support")
                continue
            except (httpx.HTTPError, LLMError) as exc:
                errors.append(f"{provider.name}: {exc}")
                continue
        raise LLMError("No provider could look at the image:\n  " + "\n  ".join(errors))

    def chat_json(self, messages: List[Message], **kwargs: Any) -> Dict[str, Any]:
        result = self.chat(messages, json_mode=True, **kwargs)
        return extract_json(result.text)

    def close(self) -> None:
        for provider in self._providers:
            provider.close()
