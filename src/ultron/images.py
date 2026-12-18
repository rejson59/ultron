"""Images: generate a picture from a prompt, and say where it went.

The comparison with Brahma-Ai-Evo names one feature we genuinely did not have:
producing an image. Everything else on that list was either done or a matter of
taste; this one was a hole you could fall into by asking for a picture.

Two kinds of provider, because the right answer depends on what the machine
already has:

* **An API key** — OpenAI's ``/images/generations`` and Google's
  ``generateContent`` both return image bytes and are already configured by the
  time anyone asks. No new dependency, no multi-gigabyte download, and the key
  is one the user already paid for.
* **A local server** — anything speaking the OpenAI-compatible image API on
  ``127.0.0.1`` counts too, which is how Automatic1111, ComfyUI and LM Studio
  expose themselves. This is the answer for someone who does not want a picture
  leaving the machine.

What this module will not do is pretend. A build with no key and no local
server says so, in a sentence naming both ways to fix it, instead of returning
an empty file or a placeholder made of noise.
"""

from __future__ import annotations

import base64
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .paths import artifacts_dir

#: What a caller asked for, and what came back. ``ok`` is never true for a file
#: that was not written, because the one thing worse than a missing image is a
#: path to one that does not exist.
@dataclass
class ImageResult:
    ok: bool
    path: Optional[Path]
    prompt: str
    provider: str = ""
    model: str = ""
    size: str = ""
    seconds: float = 0.0
    summary: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "path": str(self.path) if self.path else None,
            "prompt": self.prompt,
            "provider": self.provider,
            "model": self.model,
            "size": self.size,
            "seconds": round(self.seconds, 1),
            "summary": self.summary,
            "error": self.error,
        }


def _slug(text: str, limit: int = 48) -> str:
    """A filename that describes the picture without needing the whole prompt."""
    clean = re.sub(r"[^a-z0-9]+", "-", text.lower().replace("ł", "l").replace("ą", "a"))
    clean = re.sub(r"-{2,}", "-", clean).strip("-")
    return (clean[:limit].rstrip("-")) or "image"


def _target(path: Optional[str], prompt: str, extension: str = ".png") -> Path:
    """Where the file goes, with the extension the bytes actually deserve.

    A caller who asks for ``out.jpg`` and receives PNG bytes gets a file whose
    name lies about its contents — it opens in a viewer and breaks in every tool
    that reads the header. The bytes win over the request, and the caller is
    told the real path.
    """
    if path:
        target = Path(path).expanduser()
        if target.suffix.lower() != extension:
            target = target.with_suffix(extension)
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = artifacts_dir() / f"{stamp}-{_slug(prompt)}{extension}"
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _sniff_extension(data: bytes) -> str:
    """What the bytes actually are, not what the provider claimed.

    A PNG saved as ``.jpg`` opens in most viewers and fails in every tool that
    reads the header, which is a confusing way to find out the server ignored
    the format you asked for.
    """
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".png"


# ── providers ────────────────────────────────────────────────────────────
def _openai(
    settings: Any, prompt: str, size: str, model: str, timeout: float
) -> Tuple[bytes, str]:
    """OpenAI images. ``gpt-image-1`` returns b64; ``dall-e-3`` may return a URL."""
    key = getattr(settings, "openai_api_key", "") or ""
    if not key:
        raise ImageError("brak OPENAI_API_KEY")
    base = (getattr(settings, "openai_base_url", "") or "https://api.openai.com/v1").rstrip("/")
    payload = {"model": model, "prompt": prompt, "n": 1, "size": size}
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            f"{base}/images/generations",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise ImageError(f"OpenAI {resp.status_code}: {_short_error(resp)}")
    body = resp.json()
    items = body.get("data") or []
    if not items:
        raise ImageError("OpenAI odpowiedział bez obrazu")
    item = items[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"]), model
    if item.get("url"):
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            image = client.get(item["url"])
        if image.status_code >= 400:
            raise ImageError(f"nie udało się pobrać obrazu ({image.status_code})")
        return image.content, model
    raise ImageError("odpowiedź OpenAI nie zawiera ani b64_json, ani url")


def _gemini(
    settings: Any, prompt: str, size: str, model: str, timeout: float
) -> Tuple[bytes, str]:
    """Gemini's native image models put base64 in an inlineData part."""
    key = getattr(settings, "gemini_api_key", "") or ""
    if not key:
        raise ImageError("brak GEMINI_API_KEY")
    base = (getattr(settings, "gemini_base_url", "") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    url = f"{base}/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        # TEXT is requested alongside IMAGE: Gemini rejects a modality list that
        # omits it on several image models, and the text part is what explains a
        # refusal ("I can't create images of real people") instead of leaving an
        # empty response to interpret.
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers={"x-goog-api-key": key, "Content-Type": "application/json"}, json=payload)
    if resp.status_code >= 400:
        raise ImageError(f"Gemini {resp.status_code}: {_short_error(resp)}")
    body = resp.json()
    for candidate in body.get("candidates") or []:
        for part in (candidate.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), model
    # No image part: quote what came back. A refusal is a useful sentence, and
    # "no image in the response" hides it.
    texts = [
        part.get("text", "")
        for candidate in body.get("candidates") or []
        for part in (candidate.get("content") or {}).get("parts") or []
        if part.get("text")
    ]
    reason = " ".join(t.strip() for t in texts if t.strip())[:200]
    raise ImageError(f"odpowiedź Gemini nie zawiera obrazu{': ' + reason if reason else ''}")


def _local(
    settings: Any, prompt: str, size: str, model: str, timeout: float
) -> Tuple[bytes, str]:
    """A local OpenAI-compatible image server, if one is listening.

    Checked last on purpose: an explicit API key is a decision the user made,
    while a local server is ambient. Guessing wrong costs a download.
    """
    base = (os.environ.get("ULTRON_IMAGE_BASE_URL") or "").rstrip("/")
    if not base:
        raise ImageError("brak lokalnego serwera obrazów (ULTRON_IMAGE_BASE_URL)")
    width, _, height = size.partition("x")
    payload = {"prompt": prompt, "size": size, "model": model, "n": 1}
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(f"{base}/images/generations", json=payload)
    if resp.status_code >= 400:
        raise ImageError(f"lokalny serwer {resp.status_code}: {_short_error(resp)}")
    body = resp.json()
    items = body.get("data") or body.get("images") or []
    if not items:
        raise ImageError("lokalny serwer odpowiedział bez obrazu")
    item = items[0]
    if isinstance(item, str):
        return base64.b64decode(item), model
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"]), model
    if item.get("url"):
        return base64.b64decode(item["url"].split(",", 1)[-1]), model
    raise ImageError("nieznany format odpowiedzi lokalnego serwera")


class ImageError(RuntimeError):
    """Something the user can act on, not a traceback."""


def _short_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message", ""))[:200]
        return str(error or body)[:200]
    except Exception:
        return (resp.text or "")[:200]


# ── choosing ─────────────────────────────────────────────────────────────
def available_providers(settings: Any) -> List[str]:
    """Which providers could run right now, in the order they would be tried."""
    found = []
    if getattr(settings, "openai_api_key", ""):
        found.append("openai")
    if getattr(settings, "gemini_api_key", ""):
        found.append("gemini")
    if os.environ.get("ULTRON_IMAGE_BASE_URL"):
        found.append("local")
    return found


def generate(
    prompt: str,
    *,
    settings: Any = None,
    path: Optional[str] = None,
    size: str = "1024x1024",
    model: str = "",
    timeout: float = 120.0,
) -> ImageResult:
    """Generate one image and write it down.

    Tries each configured provider in turn. A provider that fails does not stop
    the next one — a Gemini outage should not make an OpenAI key useless — but
    if every one fails the result carries each reason, because "generation
    failed" without a reason is a support ticket.
    """
    prompt = (prompt or "").strip()
    if not prompt:
        return ImageResult(False, None, prompt, error="pusty opis obrazu")
    if settings is None:
        from .config import Settings

        settings = Settings.load()

    order = available_providers(settings)
    if not order:
        return ImageResult(
            False,
            None,
            prompt,
            error=(
                "nie mam czym generować obrazów: ustaw OPENAI_API_KEY albo GEMINI_API_KEY "
                "(klucz, którego już używasz do rozmowy, wystarczy), albo wskaż lokalny "
                "serwer przez ULTRON_IMAGE_BASE_URL"
            ),
        )

    chosen_model = model or os.environ.get("ULTRON_IMAGE_MODEL") or _default_model(order[0])
    attempts: List[str] = []
    started = time.monotonic()
    for name in order:
        provider_model = chosen_model if model or name == order[0] else _default_model(name)
        try:
            call = {"openai": _openai, "gemini": _gemini, "local": _local}[name]
            data, used_model = call(settings, prompt, size, provider_model, timeout)
            if not data:
                raise ImageError("provider zwrócił zero bajtów")
            extension = _sniff_extension(data)
            target = _target(path, prompt, extension)
            target.write_bytes(data)
            seconds = time.monotonic() - started
            return ImageResult(
                True,
                target,
                prompt,
                provider=name,
                model=used_model,
                size=size,
                seconds=seconds,
                summary=f"{size}, {len(data) // 1024} KB, {target}",
            )
        except Exception as exc:
            attempts.append(f"{name}: {exc}")

    return ImageResult(
        False,
        None,
        prompt,
        error="; ".join(attempts) or "żaden provider nie odpowiedział",
        seconds=time.monotonic() - started,
    )


def _default_model(provider: str) -> str:
    return {
        "openai": "gpt-image-1",
        "gemini": "gemini-2.5-flash-image",
        "local": "sdxl",
    }.get(provider, "gpt-image-1")


def describe_for_prompt(settings: Any) -> str:
    """One line saying whether images are possible, for the agent's system prompt.

    Silence would leave the model promising pictures it cannot make; a line
    saying which providers exist lets it answer honestly and name the fix.
    """
    found = available_providers(settings)
    if not found:
        return (
            "Image generation: unavailable. No OPENAI_API_KEY, no GEMINI_API_KEY and no "
            "local image server. If asked for a picture, say so and name the fix rather "
            "than describing what you would have drawn."
        )
    return "Image generation: available via " + ", ".join(found) + "."


#: What counts as a picture in the artifacts folder. The draw command writes
#: whatever the bytes deserve (see ``_target``), so the gallery accepts the
#: common formats rather than one extension.
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def gallery(limit: int = 60) -> List[Dict[str, Any]]:
    """What has been drawn so far, newest first — the panel's whole model.

    A listing is a claim about files that exist: every entry names a real file
    that was in the artifacts folder when the directory was read. Files that
    are not pictures do not belong in a picture gallery, and a folder that is
    not there yet is an empty gallery, not an error.
    """
    root = artifacts_dir()
    if not root.is_dir():
        return []
    entries: List[Dict[str, Any]] = []
    for candidate in root.iterdir():
        try:
            if not candidate.is_file() or candidate.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            stat = candidate.stat()
        except OSError:
            # Vanished between listing and reading, or unreadable: the gallery
            # reports what it can see, and what it cannot see is not a crash.
            continue
        entries.append(
            {
                "path": str(candidate),
                "name": candidate.name,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            }
        )
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries[: max(0, int(limit))]


def delete_generated(path: str) -> bool:
    """Remove one generated image — and only ever from inside the artifacts folder.

    The panel deletes what a click selected, but a click can only be trusted
    as far as the path behind it: a symlink or a crafted argument must not
    turn a picture gallery into a file remover. Refusal returns False and the
    caller says so out loud; silence would look like a delete that worked.
    """
    root = artifacts_dir().resolve()
    try:
        target = Path(path).resolve()
    except (OSError, ValueError):
        return False
    if target.parent != root or not target.is_file():
        return False
    try:
        target.unlink()
    except OSError:
        return False
    return True
