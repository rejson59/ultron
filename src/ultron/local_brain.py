"""The offline brain: find and use a local model, without being told to.

The gap this closes is the difference between an assistant that needs an API
key and an internet connection, and one that answers on a plane. Ultron already
knew how to *talk* to an OpenAI-compatible endpoint; what it lacked was any
notion of looking for one.

Three decisions shape this module:

* **Discover, do not configure.** A user who installs Ollama should not have to
  edit a file before Ultron notices. We probe the well-known local endpoints,
  ask what models exist, and pick the best one available.
* **Prefer a model that fits the job.** A 1.5B model answers "what is my IP"
  fine and writes bad code. The selection is explicit about what it is choosing
  and why, so a user reading the doctor output is not surprised.
* **Say what was found.** "No local model" and "no local runtime" are different
  problems with different fixes, and telling them apart is most of the work.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Ordered by likelihood, not preference: Ollama first because it is what people
# actually install. All speak the OpenAI-compatible /v1 API except the native
# Ollama probe, which is only used to discover models.
RUNTIMES: Tuple[Dict[str, Any], ...] = (
    {"name": "ollama", "base_url": "http://127.0.0.1:11434/v1", "native": "http://127.0.0.1:11434"},
    {"name": "lmstudio", "base_url": "http://127.0.0.1:1234/v1", "native": None},
    {"name": "llamacpp", "base_url": "http://127.0.0.1:8080/v1", "native": None},
    {"name": "vllm", "base_url": "http://127.0.0.1:8000/v1", "native": None},
    {"name": "localai", "base_url": "http://127.0.0.1:8080/v1", "native": None},
)

# Bigger is not always better, but these are the models that are worth talking
# to. A tag not in this table is still usable — it is scored by size, because
# an 8B model beats a 1B one at reasoning and loses at latency, and the user
# asked for a brain, not a stopwatch.
PREFERRED = (
    "qwen2.5-coder:14b",
    "qwen2.5:14b",
    "qwen3:8b",
    "llama3.1:8b",
    "qwen2.5:7b",
    "qwen2.5-coder:7b",
    "mistral:7b",
    "llama3.2:3b",
    "qwen2.5:3b",
    "phi3:mini",
    "llama3.2:1b",
    "qwen2.5:1.5b",
)

PROBE_TIMEOUT_S = 2.0


@dataclass
class LocalRuntime:
    name: str
    base_url: str
    models: List[str] = field(default_factory=list)
    reachable: bool = False
    error: str = ""

    @property
    def best_model(self) -> Optional[str]:
        return choose_model(self.models)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "base_url": self.base_url,
            "reachable": self.reachable,
            "models": self.models,
            "best": self.best_model,
            "error": self.error,
        }


def _size_hint(tag: str) -> float:
    """Rough parameter count from a model tag, for ranking unknown models."""
    lowered = tag.lower()
    for value in ("70b", "32b", "14b", "13b", "8b", "7b", "3b", "1.5b", "1b", "0.5b"):
        if value in lowered:
            return float(value.rstrip("b")) if "b" in value else 0.0
    return 0.0


def choose_model(models: List[str]) -> Optional[str]:
    """Pick the model worth defaulting to.

    Preference order first, so the choice is predictable and explainable; then
    the largest tag we can parse, so a model we have never seen still gets a
    sensible shot instead of being ignored.
    """
    if not models:
        return None
    normalised = {m.lower(): m for m in models}
    for preferred in PREFERRED:
        if preferred in normalised:
            return normalised[preferred]
        # Ollama reports "model:latest" for a bare pull, which must still match.
        name = preferred.split(":")[0]
        for lowered, original in normalised.items():
            if lowered.split(":")[0] == name and lowered.endswith(":latest"):
                return original
    ranked = sorted(models, key=lambda m: (_size_hint(m), m), reverse=True)
    return ranked[0]


def _probe(base_url: str) -> Tuple[bool, List[str], str]:
    """Ask a runtime for its model list. Returns (reachable, models, error)."""
    import httpx

    try:
        with httpx.Client(timeout=PROBE_TIMEOUT_S) as client:
            response = client.get(f"{base_url.rstrip('/')}/models")
            if response.status_code != 200:
                return True, [], f"HTTP {response.status_code} from /models"
            data = response.json()
    except Exception as exc:
        # Not reachable at all is the common case and not an error worth
        # shouting about: most machines simply do not run a local model.
        return False, [], f"{type(exc).__name__}: {str(exc)[:120]}"
    items = data.get("data") if isinstance(data, dict) else None
    if items is None and isinstance(data, dict):
        items = data.get("models")
    models: List[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                models.append(str(name))
        elif isinstance(item, str):
            models.append(item)
    return True, sorted(set(models)), ""


def discover(probe: bool = True) -> List[LocalRuntime]:
    """Every known local runtime, with what it offers.

    ``probe=False`` returns the catalogue without touching the network, which is
    what `ultron doctor` wants when it must not stall.
    """
    found: List[LocalRuntime] = []
    seen_urls: set = set()
    for spec in RUNTIMES:
        runtime = LocalRuntime(name=spec["name"], base_url=spec["base_url"])
        if probe and spec["base_url"] not in seen_urls:
            reachable, models, error = _probe(spec["base_url"])
            runtime.reachable = reachable
            runtime.models = models
            runtime.error = error
            if reachable:
                seen_urls.add(spec["base_url"])
        found.append(runtime)
    return found


def first_available(probe: bool = True) -> Optional[LocalRuntime]:
    """The first runtime that is up and has at least one model."""
    for runtime in discover(probe=probe):
        if runtime.reachable and runtime.models:
            return runtime
    return None


def status() -> Dict[str, Any]:
    """Honest report for `ultron doctor` and the GUI.

    Distinguishes the three situations a user can actually be in, because the
    fix is different for each: nothing installed, installed but empty, ready.
    """
    runtimes = discover(probe=True)
    usable = next((r for r in runtimes if r.reachable and r.models), None)
    reachable = [r for r in runtimes if r.reachable]
    if usable:
        verdict = "ready"
        advice = ""
    elif reachable:
        verdict = "empty"
        advice = (
            f"{reachable[0].name} is running but has no models. Pull one: "
            "ollama pull qwen2.5:7b"
        )
    else:
        verdict = "absent"
        advice = (
            "No local model runtime found. Install Ollama (https://ollama.com), then: "
            "ollama pull qwen2.5:7b — Ultron will pick it up without configuration."
        )
    return {
        "verdict": verdict,
        "advice": advice,
        "chosen": usable.to_dict() if usable else None,
        "runtimes": [r.to_dict() for r in runtimes],
        "checked_at": time.time(),
    }


def apply_to_settings(settings: Any) -> bool:
    """Point settings at a discovered runtime. Returns True when something changed.

    Called before the provider list is built, so `ULTRON_PROVIDER_ORDER` still
    decides whether the local model comes first or is only a fallback.
    """
    runtime = first_available(probe=True)
    if not runtime:
        return False
    model = runtime.best_model
    if not model:
        return False
    changed = False
    if getattr(settings, "ollama_base_url", "") != runtime.base_url:
        settings.ollama_base_url = runtime.base_url
        changed = True
    if getattr(settings, "ollama_model", "") != model:
        settings.ollama_model = model
        changed = True
    if not getattr(settings, "ollama_enabled", False):
        settings.ollama_enabled = True
        changed = True
    settings.ollama_runtime = runtime.name  # type: ignore[attr-defined]
    logger.info("local model: %s at %s (%s)", model, runtime.base_url, runtime.name)
    return changed
